"""SQLite 状态库单元测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from biliup_live.db import StateStore, normalize_stem_key


def test_wal_mode_and_alias_state_crud(tmp_path: Path) -> None:
    """验证 WAL 模式开启及房间活跃稿件状态的幂等读写。"""
    db_path = tmp_path / "state" / "biliup_live.db"
    store = StateStore(db_path)

    with sqlite3.connect(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert mode.lower() == "wal"

    assert store.get_alias_state("抖音", "主播A") is None

    s1 = store.upsert_alias_state("抖音", "主播A", "BV1TEST00001", 75, mark_synced=True)
    assert s1.active_bvid == "BV1TEST00001"
    assert s1.part_count == 75
    assert s1.last_synced_at is not None

    # 更新分 P 数而不清空 last_synced_at
    s2 = store.upsert_alias_state("抖音", "主播A", "BV1TEST00001", 76, mark_synced=False)
    assert s2.part_count == 76
    assert s2.last_synced_at == s1.last_synced_at

    # 跨平台同名别名互不冲突
    store.upsert_alias_state("虎牙", "同名主播", "BV1huya", 10)
    store.upsert_alias_state("抖音", "同名主播", "BV1douyin", 20)
    assert store.get_alias_state("虎牙", "同名主播").part_count == 10
    assert store.get_alias_state("抖音", "同名主播").part_count == 20
    assert len(store.list_alias_states()) == 3

    with pytest.raises(ValueError):
        store.upsert_alias_state("抖音", "主播A", "BV1", -1)


def test_file_task_transitions_and_stem_dedup(tmp_path: Path) -> None:
    """验证文件状态转移、重试计数、失败重置与同主名防重传查询。"""
    store = StateStore(tmp_path / "state.db")
    mp4_path = "/srv/bililive/抖音/主播A/videos/[2026-12-30 10-00-00][主播A][测试].mp4"
    flv_path = "/srv/bililive/抖音/主播A/videos/[2026-12-30 10-00-00][主播A][测试].flv"

    t1 = store.upsert_file_task(mp4_path, "抖音", "主播A", 1024, "discovered")
    assert t1.retry_count == 0
    assert not store.has_uploaded_stem("抖音", "主播A", t1.stem_key)

    t2 = store.upsert_file_task(
        mp4_path,
        "抖音",
        "主播A",
        1024,
        "failed",
        last_error="code: 601",
        increment_retry=True,
    )
    assert t2.retry_count == 1
    assert t2.last_error == "code: 601"

    reset_count = store.reset_failed_tasks(platform="抖音", alias="主播A")
    assert reset_count == 1
    assert store.get_file_task(mp4_path).status == "discovered"

    store.upsert_file_task(
        mp4_path,
        "抖音",
        "主播A",
        1024,
        "uploaded",
        bvid="BV1TEST00001",
    )
    # 同主名的残留 FLV 通过 stem_key 识别到已上传
    flv_stem = normalize_stem_key("抖音", "主播A", flv_path)
    assert store.has_uploaded_stem("抖音", "主播A", flv_stem) is True


def test_season_task_idempotency(tmp_path: Path) -> None:
    """验证异步入合集任务登记幂等且完成后不被重复覆写。"""
    store = StateStore(tmp_path / "state.db")
    st = store.enqueue_season_task(
        bvid="BV1NEW123456",
        platform="抖音",
        alias="主播B",
        season_id=100002,
        section_id=200002,
        season_name=None,
        section_title="正片",
        sort_mode="top",
    )
    assert st.status == "pending"
    assert len(store.list_season_tasks(status="pending")) == 1

    store.update_season_task("BV1NEW123456", status="done")
    # 再次登记同一个已完成稿件不会重新变为 pending
    again = store.enqueue_season_task(
        bvid="BV1NEW123456",
        platform="抖音",
        alias="主播B",
        season_id=100002,
        section_id=200002,
        season_name=None,
        sort_mode="tail",
    )
    assert again.status == "done"
    assert again.sort_mode == "top"
