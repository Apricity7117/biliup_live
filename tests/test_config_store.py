"""SQLite 配置真源、一期数据无损迁移、共享合集校验与备份导入导出测试。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from biliup_live.config import RoomConfig, load_config
from biliup_live.config_store import AppRuntimeSettings, ConfigStore, load_runtime_config
from biliup_live.db import StateStore


def _write_v1_toml(tmp_path: Path) -> Path:
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'data' / 'biliup_live.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
scan_interval_seconds = 300
file_stable_seconds = 180

[bililive]
base_url = "http://127.0.0.1:8080"

[upload]
default_cookie = "{(tmp_path / 'cookies' / 'main.json').as_posix()}"
default_tid = 65
default_tags = ["直播回放"]
max_parts_per_video = 195
lines = ["bda2", "tx"]

[season]
check_interval_seconds = 300
default_section_title = "正片"
default_sort_mode = "tail"

[[rooms]]
platform = "抖音"
alias = "主播A"
season_id = 100001
section_id = 200001

[[rooms]]
platform = "抖音"
alias = "私密主播"
is_only_self = true
""",
        encoding="utf-8",
    )
    return cfg_path


def test_first_boot_imports_toml_and_sqlite_becomes_source_of_truth(tmp_path: Path) -> None:
    """空库带一期 app.toml 启动自动导入；后续 SQLite 变更热生效且不被重启覆盖。"""
    cfg_path = _write_v1_toml(tmp_path)

    effective, store, cfg_store = load_runtime_config(cfg_path)
    assert len(effective.rooms) == 2
    assert effective.app.scan_interval_seconds == 300
    assert effective.resolve_room(effective.rooms[0]).archive_key == "section:200001"
    assert effective.resolve_room(effective.rooms[0]).archive_mode == "shared_season"
    assert effective.resolve_room(effective.rooms[1]).archive_key == "room:抖音/私密主播"
    assert effective.resolve_room(effective.rooms[1]).archive_mode == "isolated"

    # 通过 ConfigStore 修改配置（模拟 Web UI 保存）
    updated_upload = effective.upload.model_copy(
        update={
            "default_tid": 171,
            "default_tid_v2": 2001,
            "default_dynamic": "开播回放更新",
            "default_dtime_seconds": 18000,
            "default_dolby": True,
        }
    )
    cfg_store.update_global_settings(
        app_runtime=AppRuntimeSettings(scan_interval_seconds=120, file_stable_seconds=90),
        upload=updated_upload,
    )
    cfg_store.upsert_room(
        RoomConfig(
            platform="B站",
            alias="主播A小号",
            season_id=100001,
            section_id=200001,
            archive_mode="shared_season",
        )
    )

    # 模拟服务重启，再次基于原始只读 TOML 加载：应优先保留 SQLite 中最新业务配置
    reloaded, _, _ = load_runtime_config(cfg_path)
    assert reloaded.app.scan_interval_seconds == 120
    assert reloaded.app.file_stable_seconds == 90
    assert reloaded.upload.default_tid == 171
    assert reloaded.upload.default_tid_v2 == 2001
    assert reloaded.upload.default_dtime_seconds == 18000
    assert reloaded.upload.default_dolby is True
    assert len(reloaded.rooms) == 3
    assert reloaded.find_room("B站", "主播A小号") is not None


def test_legacy_v1_sqlite_alias_state_migrates_losslessly(tmp_path: Path) -> None:
    """模拟一期存量 SQLite 数据库（仅三张旧表），升级打开后应无损迁移至 archive_targets。"""
    db_path = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE alias_state (
            platform TEXT NOT NULL,
            alias TEXT NOT NULL,
            active_bvid TEXT,
            part_count INTEGER NOT NULL DEFAULT 0,
            last_synced_at TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (platform, alias)
        );
        INSERT INTO alias_state VALUES (
            '抖音', '主播A', 'BV1LEGACY001', 88, '2026-12-29T10:00:00+00:00',
            '2026-12-29T10:00:00+00:00'
        );
        INSERT INTO alias_state VALUES (
            '虎牙', '主播B', 'BV1LEGACY002', 12, NULL, '2026-12-29T11:00:00+00:00'
        );
        """
    )
    conn.commit()
    conn.close()

    # 打开二期 StateStore 自动触发幂等迁移
    store = StateStore(db_path)
    t1 = store.get_archive_target("room:抖音/主播A")
    t2 = store.get_archive_target("room:虎牙/主播B")
    assert t1 is not None
    assert t1.active_bvid == "BV1LEGACY001"
    assert t1.part_count == 88
    assert t1.last_synced_at == "2026-12-29T10:00:00+00:00"
    assert t2 is not None
    assert t2.active_bvid == "BV1LEGACY002"
    assert t2.part_count == 12

    # 再次初始化仍幂等且双向更新同步
    store2 = StateStore(db_path)
    store2.upsert_archive_target("room:抖音/主播A", "BV1LEGACY001", 89, mark_synced=True)
    assert store2.get_alias_state("抖音", "主播A").part_count == 89


def test_shared_season_cookie_conflict_and_private_season_rejected(tmp_path: Path) -> None:
    """同共享合集下启用房间凭证不一致、或私密房间绑定合集时须拦截报错。"""
    cfg_path = _write_v1_toml(tmp_path)
    _, _, cfg_store = load_runtime_config(cfg_path)

    # 不同账号凭证加入同一共享小节 -> 拦截
    with pytest.raises(ValueError, match="不同的账号凭证"):
        cfg_store.upsert_room(
            RoomConfig(
                platform="虎牙",
                alias="主播A虎牙号",
                cookie=tmp_path / "cookies" / "other.json",
                season_id=100001,
                section_id=200001,
                archive_mode="shared_season",
            )
        )

    # 若切换为 isolated 独立稿件模式，允许使用不同凭证
    cfg_store.upsert_room(
        RoomConfig(
            platform="虎牙",
            alias="主播A虎牙号",
            cookie=tmp_path / "cookies" / "other.json",
            season_id=100001,
            section_id=200001,
            archive_mode="isolated",
        )
    )
    eff = cfg_store.get_effective_config()
    room_hy = eff.find_room("虎牙", "主播A虎牙号")
    assert room_hy is not None
    assert eff.resolve_room(room_hy).archive_key == "room:虎牙/主播A虎牙号"

    # 私密房间绑定合集 -> 严格模式拦截
    with pytest.raises(ValueError, match="仅自己可见"):
        cfg_store.upsert_room(
            RoomConfig(
                platform="抖音",
                alias="私密带合集",
                is_only_self=True,
                section_id=200001,
            )
        )


def test_backup_export_import_roundtrip_json_and_toml(tmp_path: Path) -> None:
    """导出与导入 JSON / TOML 往返一致，且不泄露凭证密钥。"""
    cookie_file = tmp_path / "cookies" / "main.json"
    cookie_file.parent.mkdir(parents=True, exist_ok=True)
    cookie_file.write_text(json.dumps({"SESSDATA": "TOP_SECRET_VALUE"}), encoding="utf-8")

    cfg_path = _write_v1_toml(tmp_path)
    _, _, cfg_store = load_runtime_config(cfg_path)
    cfg_store.upsert_room(
        RoomConfig(
            platform="B站",
            alias="联动号",
            tags=["联动", "回放"],
            tid_v2=2005,
            dtime_seconds=21600,
            no_reprint=True,
            dolby=True,
            lossless_music=True,
            charging_pay=True,
            up_selection_reply=True,
            up_close_reply=False,
            up_close_danmu=True,
            season_id=100001,
            section_id=200001,
            archive_mode="shared_season",
        )
    )

    json_backup = cfg_store.export_backup("json")
    toml_backup = cfg_store.export_backup("toml")
    assert "TOP_SECRET_VALUE" not in json_backup
    assert "TOP_SECRET_VALUE" not in toml_backup

    # 用空白新库分别导入 JSON 与 TOML 验证完全一致
    bootstrap = load_config(cfg_path)
    store_json = StateStore(tmp_path / "import_json.db")
    cs_json = ConfigStore(bootstrap, store_json, source_path=cfg_path)
    restored_json = cs_json.import_backup(json_backup, "json")

    store_toml = StateStore(tmp_path / "import_toml.db")
    cs_toml = ConfigStore(bootstrap, store_toml, source_path=cfg_path)
    restored_toml = cs_toml.import_backup(toml_backup, "toml")

    assert len(restored_json.rooms) == 3
    assert len(restored_toml.rooms) == 3
    r_json = restored_json.find_room("B站", "联动号")
    r_toml = restored_toml.find_room("B站", "联动号")
    assert r_json is not None and r_toml is not None
    assert r_json.model_dump() == r_toml.model_dump()
    assert r_toml.tid_v2 == 2005
    assert r_toml.dtime_seconds == 21600
    assert r_toml.no_reprint is True
    assert r_toml.up_close_danmu is True
