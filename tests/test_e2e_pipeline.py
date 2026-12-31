"""端到端编排流水线测试：建稿、追加、满额切稿、弹幕零触碰、私密与异步合集、存量接管与演练。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from biliup_live.biliup_client import BiliupClient, CliResult
from biliup_live.config import load_config
from biliup_live.db import StateStore
from biliup_live.orchestrator import Orchestrator
from biliup_live.remuxer import CommandOutput, FlvRemuxer


def _write_video(path: Path, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"v" * 8192)
    os.utime(path, (mtime, mtime))


def test_e2e_rollover_remux_private_and_season_queue(tmp_path: Path) -> None:
    """验证 3P 满额切稿、FLV 转封装、仅自己可见透传、弹幕完好与异步入合集闭环。"""
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
file_stable_seconds = 60

[upload]
default_cookie = "{(tmp_path / 'main.json').as_posix()}"
default_cover = "{(tmp_path / 'cover.jpg').as_posix()}"
max_parts_per_video = 3
min_file_size_mb = 0.001
file_interval_seconds = 0
lines = ["bda2"]

[[rooms]]
platform = "抖音"
alias = "主播A"
display_name = "主播A"
tags = ["主播A", "直播回放"]
season_id = 100001
section_id = 200001
sort_mode = "tail"

[[rooms]]
platform = "抖音"
alias = "私密主播"
display_name = "私密主播"
title_template = "{{display_name}}的直播回放"
is_only_self = true
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    store = StateStore(cfg.app.db_path)

    now = 1_800_000_000.0
    old = now - 600.0

    # 为「主播A」准备 4 个视频（含 1 个 FLV），以及 2 个弹幕文件
    v_dir = tmp_path / "rec" / "抖音" / "主播A" / "videos"
    dm_dir = tmp_path / "rec" / "抖音" / "主播A" / "danmaku"
    f1 = v_dir / "[2026-11-07 10-00-00][主播A][场1].mp4"
    f2 = v_dir / "[2026-11-07 12-00-00][主播A][场2].flv"
    f3 = v_dir / "[2026-11-08 10-00-00][主播A][场3].mp4"
    f4 = v_dir / "[2026-11-09 10-00-00][主播A][场4].mp4"
    for f in (f1, f2, f3, f4):
        _write_video(f, old)
    dm1 = dm_dir / "[2026-11-07 10-00-00][主播A][场1].xml"
    dm2 = dm_dir / "[2026-11-07 12-00-00][主播A][场2].ass"
    _write_video(dm1, old)
    _write_video(dm2, old)

    # 为私密房间准备 1 个视频
    qi_v = (
        tmp_path
        / "rec"
        / "抖音"
        / "私密主播"
        / "videos"
        / "[2026-11-10 20-00-00][私密主播][夜播].mp4"
    )
    _write_video(qi_v, old)

    # Fake FFmpeg：直接生成非空临时 MP4
    def fake_ffmpeg(cmd: list[str]) -> CommandOutput:
        Path(cmd[-1]).write_bytes(b"remuxed-mp4-data" * 512)
        return CommandOutput(0, "", "")

    # Fake Biliup：模拟建稿、追加、查状态与入合集
    bvid_seq = iter(["BV1FIRST001", "BV1SECOND02", "BV1PRIVATE3"])
    archive_parts: dict[str, int] = {}
    upload_cmds: list[list[str]] = []
    season_added: list[str] = []

    def fake_biliup(cmd: list[str]) -> CliResult:
        upload_cmds.append(cmd)
        if "video" in cmd and "upload" in cmd:
            bvid = next(bvid_seq)
            archive_parts[bvid] = 1
            payload = {"success": True, "data": {"bvid": bvid, "aid": 100, "videos_count": 1}}
            return CliResult(0, json.dumps(payload), "")
        if "video" in cmd and "append" in cmd:
            bvid = cmd[cmd.index("append") + 1]
            archive_parts[bvid] = archive_parts.get(bvid, 0) + 1
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "vid": bvid,
                            "appended": 1,
                            "total_parts": archive_parts[bvid],
                        },
                    }
                ),
                "",
            )
        if "video" in cmd and "status" in cmd:
            bvid = cmd[-1]
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": bvid,
                            "aid": 100,
                            "title": "mock",
                            "state": 0,
                            "state_desc": "开放浏览",
                            "videos_count": archive_parts.get(bvid, 1),
                        },
                    }
                ),
                "",
            )
        if "season" in cmd and "add" in cmd:
            bvid = cmd[cmd.index("--vid") + 1]
            season_added.append(bvid)
            return CliResult(0, json.dumps({"success": True, "data": {"section_id": 200001}}), "")
        raise AssertionError(f"未预期命令: {cmd}")

    orch = Orchestrator(
        cfg,
        store,
        biliup_client=BiliupClient("biliup", runner=fake_biliup),
        remuxer=FlvRemuxer("ffmpeg", runner=fake_ffmpeg),
        sleep_fn=lambda _: None,
        now_fn=lambda: now,
    )

    # 先执行一次 dry-run：不改磁盘、不写库、不调用外部命令
    dry = orch.run_once(dry_run=True)
    assert dry.total_candidates == 5
    assert upload_cmds == []
    assert f1.is_file() and f2.is_file()
    assert store.list_alias_states() == []

    # 正式执行一轮同步
    real = orch.run_once(dry_run=False, force_season_check=True)
    assert real.total_uploaded == 5
    assert real.total_failed == 0

    # 校验「主播A」首稿标题 261107（3P）与满额切新稿标题 261109（1P）
    create_cmds = [c for c in upload_cmds if "video" in c and "upload" in c]
    titles = [c[c.index("--title") + 1] for c in create_cmds]
    assert titles == [
        "主播A的直播回放_261107",
        "主播A的直播回放_261109",
        "私密主播的直播回放",
    ]
    # 校验私密房间透传 --is-only-self 1
    qi_cmd = create_cmds[2]
    assert "--is-only-self" in qi_cmd and qi_cmd[qi_cmd.index("--is-only-self") + 1] == "1"

    # 校验活跃稿件状态与分 P 数
    st_yf = store.get_alias_state("抖音", "主播A")
    assert st_yf.active_bvid == "BV1SECOND02"
    assert st_yf.part_count == 1

    # 校验两期公开新稿均已自动入合集，私密稿件未入合集
    assert season_added == ["BV1FIRST001", "BV1SECOND02"]
    assert store.get_season_task("BV1PRIVATE3") is None

    # 校验视频均已清理且弹幕目录 100% 完好
    assert not any(v_dir.iterdir())
    assert dm1.is_file() and dm2.is_file()


def test_e2e_takeover_existing_archive(tmp_path: Path) -> None:
    """存量接管已有活跃稿件后，新视频直接追加而不重复建稿。"""
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
file_stable_seconds = 60

[upload]
default_cookie = "{(tmp_path / 'main.json').as_posix()}"
max_parts_per_video = 195
min_file_size_mb = 0.001
file_interval_seconds = 0
lines = ["bda2"]

[[rooms]]
platform = "抖音"
alias = "主播A"
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    store = StateStore(cfg.app.db_path)

    # 模拟通过 state init 导入线上已有稿件 BV1TEST00001（75 P）
    store.upsert_alias_state("抖音", "主播A", "BV1TEST00001", 75, mark_synced=True)

    now = 1_800_000_000.0
    v1 = (
        tmp_path
        / "rec"
        / "抖音"
        / "主播A"
        / "videos"
        / "[2026-12-30 10-00-00][主播A][续].mp4"
    )
    _write_video(v1, now - 600.0)

    cmds: list[list[str]] = []

    def fake_biliup(cmd: list[str]) -> CliResult:
        cmds.append(cmd)
        if "video" in cmd and "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": "BV1TEST00001",
                            "aid": 100,
                            "title": "存量稿件",
                            "state": 0,
                            "state_desc": "开放浏览",
                            "videos_count": 75,
                        },
                    }
                ),
                "",
            )
        return CliResult(
            0,
            json.dumps(
                {"success": True, "data": {"vid": "BV1TEST00001", "appended": 1, "total_parts": 76}}
            ),
            "",
        )

    orch = Orchestrator(
        cfg,
        store,
        biliup_client=BiliupClient("biliup", runner=fake_biliup),
        remuxer=FlvRemuxer("ffmpeg"),
        sleep_fn=lambda _: None,
        now_fn=lambda: now,
    )
    res = orch.run_once()
    assert res.total_uploaded == 1
    assert len(cmds) == 2
    assert "status" in cmds[0] and "BV1TEST00001" in cmds[0]
    assert "append" in cmds[1] and "BV1TEST00001" in cmds[1]
    assert store.get_alias_state("抖音", "主播A").part_count == 76


def test_e2e_shared_season_multi_alias_and_isolated_switch(tmp_path: Path) -> None:
    """两别名共享同合集时跨别名按时间序共用活跃稿件与满额切稿，切回独立模式各自建稿并入同合集。"""
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
file_stable_seconds = 60

[upload]
default_cookie = "{(tmp_path / 'main.json').as_posix()}"
max_parts_per_video = 2
min_file_size_mb = 0.001
file_interval_seconds = 0
lines = ["bda2"]

[[rooms]]
platform = "抖音"
alias = "主号"
display_name = "合集主播"
season_id = 100001
section_id = 200001
archive_mode = "shared_season"

[[rooms]]
platform = "B站"
alias = "副号"
display_name = "合集主播"
season_id = 100001
section_id = 200001
archive_mode = "shared_season"
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    store = StateStore(cfg.app.db_path)

    now = 1_800_000_000.0
    old = now - 600.0
    # 交错时间：副号 09:00 -> 主号 10:00 -> 副号 11:00
    f1 = tmp_path / "rec" / "B站" / "副号" / "videos" / "[2026-12-01 09-00-00][副号][1].mp4"
    f2 = tmp_path / "rec" / "抖音" / "主号" / "videos" / "[2026-12-01 10-00-00][主号][2].mp4"
    f3 = tmp_path / "rec" / "B站" / "副号" / "videos" / "[2026-12-01 11-00-00][副号][3].mp4"
    for f in (f1, f2, f3):
        _write_video(f, old)

    bvid_seq = iter(["BV1SHARED01", "BV1SHARED02", "BV1ISO_A003", "BV1ISO_B004"])
    parts: dict[str, int] = {}
    upload_order: list[tuple[str, str, str]] = []
    season_added: list[str] = []

    def fake_biliup(cmd: list[str]) -> CliResult:
        if "video" in cmd and "upload" in cmd:
            bvid = next(bvid_seq)
            parts[bvid] = 1
            upload_order.append(("create", bvid, Path(cmd[-1]).name))
            return CliResult(
                0,
                json.dumps({"success": True, "data": {"bvid": bvid, "aid": 1, "videos_count": 1}}),
                "",
            )
        if "video" in cmd and "append" in cmd:
            bvid = cmd[cmd.index("append") + 1]
            parts[bvid] += 1
            upload_order.append(("append", bvid, Path(cmd[-1]).name))
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {"vid": bvid, "appended": 1, "total_parts": parts[bvid]},
                    }
                ),
                "",
            )
        if "video" in cmd and "status" in cmd:
            bvid = cmd[-1]
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": bvid,
                            "aid": 1,
                            "title": "mock",
                            "state": 0,
                            "state_desc": "开放浏览",
                            "videos_count": parts.get(bvid, 1),
                        },
                    }
                ),
                "",
            )
        if "season" in cmd and "add" in cmd:
            bvid = cmd[cmd.index("--vid") + 1]
            season_added.append(bvid)
            return CliResult(0, json.dumps({"success": True, "data": {"section_id": 200001}}), "")
        raise AssertionError(cmd)

    orch = Orchestrator(
        cfg,
        store,
        biliup_client=BiliupClient("biliup", runner=fake_biliup),
        remuxer=FlvRemuxer("ffmpeg"),
        sleep_fn=lambda _: None,
        now_fn=lambda: now,
    )
    res1 = orch.run_once(force_season_check=True)
    assert res1.total_uploaded == 3
    # 验证跨别名按录制时间严格正序：副号09:00建稿 -> 主号10:00追加 -> 副号11:00满2P切新稿
    assert upload_order == [
        ("create", "BV1SHARED01", f1.name),
        ("append", "BV1SHARED01", f2.name),
        ("create", "BV1SHARED02", f3.name),
    ]
    assert season_added == ["BV1SHARED01", "BV1SHARED02"]
    shared_target = store.get_archive_target("section:200001")
    assert shared_target is not None
    assert shared_target.active_bvid == "BV1SHARED02"
    assert shared_target.part_count == 1

    # 切换两房间为 isolated 独立稿件模式，但仍绑定同一合集小节 200001
    for room in cfg.rooms:
        room.archive_mode = "isolated"
    f4 = tmp_path / "rec" / "抖音" / "主号" / "videos" / "[2026-12-02 10-00-00][主号][4].mp4"
    f5 = tmp_path / "rec" / "B站" / "副号" / "videos" / "[2026-12-02 11-00-00][副号][5].mp4"
    _write_video(f4, old)
    _write_video(f5, old)

    res2 = orch.run_once(force_season_check=True)
    assert res2.total_uploaded == 2
    assert store.get_archive_target("room:抖音/主号").active_bvid == "BV1ISO_A003"
    assert store.get_archive_target("room:B站/副号").active_bvid == "BV1ISO_B004"
    assert season_added == ["BV1SHARED01", "BV1SHARED02", "BV1ISO_A003", "BV1ISO_B004"]


def test_e2e_remote_part_check_rollover_and_safe_abort(tmp_path: Path) -> None:
    """追加前线上分 P 核对满额时自动转新稿；线上查询失败按 abort 策略保留文件不误切。"""
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
file_stable_seconds = 60

[upload]
default_cookie = "{(tmp_path / 'main.json').as_posix()}"
max_parts_per_video = 10
min_file_size_mb = 0.001
file_interval_seconds = 0
lines = ["bda2"]
verify_remote_parts_before_append = true
remote_part_check_fail_policy = "abort"

[[rooms]]
platform = "抖音"
alias = "主播A"
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    store = StateStore(cfg.app.db_path)
    # 本地误记为 8 P，但线上其实已满 10 P
    store.upsert_archive_target("room:抖音/主播A", "BV1OLD0001", 8, mark_synced=True)

    now = 1_800_000_000.0
    v1 = tmp_path / "rec" / "抖音" / "主播A" / "videos" / "[2026-12-03 10-00-00][主播A][1].mp4"
    _write_video(v1, now - 600.0)

    def runner_remote_full(cmd: list[str]) -> CliResult:
        if "video" in cmd and "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": "BV1OLD0001",
                            "aid": 1,
                            "title": "旧稿",
                            "state": 0,
                            "state_desc": "开放浏览",
                            "videos_count": 10,
                        },
                    }
                ),
                "",
            )
        if "video" in cmd and "upload" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {"success": True, "data": {"bvid": "BV1ROLLOVER", "aid": 2, "videos_count": 1}}
                ),
                "",
            )
        raise AssertionError(f"已满额不应调用 append: {cmd}")

    orch = Orchestrator(
        cfg,
        store,
        biliup_client=BiliupClient("biliup", runner=runner_remote_full),
        remuxer=FlvRemuxer("ffmpeg"),
        sleep_fn=lambda _: None,
        now_fn=lambda: now,
    )
    r1 = orch.run_once()
    assert r1.total_uploaded == 1
    assert store.get_archive_target("room:抖音/主播A").active_bvid == "BV1ROLLOVER"
    assert store.get_archive_target("room:抖音/主播A").part_count == 1

    # 下一个视频：线上 status 查询瞬时失败 -> abort 策略应保留原文件、不新建也不追加
    v2 = tmp_path / "rec" / "抖音" / "主播A" / "videos" / "[2026-12-03 12-00-00][主播A][2].mp4"
    _write_video(v2, now - 600.0)

    def runner_status_fail(cmd: list[str]) -> CliResult:
        if "video" in cmd and "status" in cmd:
            return CliResult(
                6,
                json.dumps(
                    {"success": False, "error": {"code": "NETWORK_ERROR", "message": "timeout"}}
                ),
                "",
            )
        raise AssertionError(f"核对失败时不应继续上传: {cmd}")

    orch2 = Orchestrator(
        cfg,
        store,
        biliup_client=BiliupClient("biliup", runner=runner_status_fail),
        remuxer=FlvRemuxer("ffmpeg"),
        sleep_fn=lambda _: None,
        now_fn=lambda: now,
    )
    r2 = orch2.run_once()
    assert r2.total_failed == 1
    assert v2.is_file()
    assert store.get_archive_target("room:抖音/主播A").active_bvid == "BV1ROLLOVER"
