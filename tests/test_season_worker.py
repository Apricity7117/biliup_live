"""异步合集工作器单元测试。"""

from __future__ import annotations

import json
from pathlib import Path

from biliup_live.biliup_client import BiliupClient, CliResult
from biliup_live.config import load_config
from biliup_live.db import StateStore
from biliup_live.season_worker import SeasonWorker


def _make_config(tmp_path: Path):
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"

[upload]
default_cookie = "{(tmp_path / 'cookie.json').as_posix()}"

[[rooms]]
platform = "抖音"
alias = "主播B"
display_name = "主播B"
season_name = "主播B直播回放"
sort_mode = "top"

[[rooms]]
platform = "抖音"
alias = "主播A"
season_id = 100001
section_id = 200001
sort_mode = "tail"
""",
        encoding="utf-8",
    )
    return load_config(cfg_path)


def test_season_worker_waits_while_reviewing_then_adds_and_sorts_top(tmp_path: Path) -> None:
    """审核中保持 pending；过审后按合集名定位正片小节、入合集并置顶排序。"""
    cfg = _make_config(tmp_path)
    store = StateStore(cfg.app.db_path)

    store.enqueue_season_task(
        bvid="BV1TOP001",
        platform="抖音",
        alias="主播B",
        season_id=None,
        section_id=None,
        season_name="主播B直播回放",
        section_title="正片",
        sort_mode="top",
    )

    state_holder = {"state": -30, "state_desc": "审核中"}
    commands: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> CliResult:
        commands.append(cmd)
        if "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": "BV1TOP001",
                            "aid": 88888,
                            "title": "主播B的直播回放_261230",
                            "state": state_holder["state"],
                            "state_desc": state_holder["state_desc"],
                            "videos_count": 1,
                        },
                    }
                ),
                "",
            )
        if "list" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": [
                            {
                                "season": {"id": 100002, "title": "主播B直播回放"},
                                "sections": {
                                    "sections": [
                                        {"id": 200002, "title": "正片", "seasonId": 100002}
                                    ]
                                },
                            }
                        ],
                    }
                ),
                "",
            )
        if "add" in cmd:
            return CliResult(0, json.dumps({"success": True, "data": {"section_id": 200002}}), "")
        if "sections" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "season": {"id": 100002, "title": "主播B直播回放"},
                            "sections": [
                                {
                                    "section": {
                                        "id": 200002,
                                        "title": "正片",
                                        "seasonId": 100002,
                                    },
                                    "episodes": [
                                        {
                                            "id": 1001,
                                            "aid": 77777,
                                            "bvid": "BV1OLD",
                                            "title": "旧稿",
                                        },
                                        {
                                            "id": 1002,
                                            "aid": 88888,
                                            "bvid": "BV1TOP001",
                                            "title": "主播B的直播回放_261230",
                                        },
                                    ],
                                }
                            ],
                        },
                    }
                ),
                "",
            )
        if "sort" in cmd:
            return CliResult(0, json.dumps({"success": True, "data": {"sorted": True}}), "")
        raise AssertionError(f"未预期命令: {cmd}")

    worker = SeasonWorker(cfg, store, BiliupClient("biliup", runner=fake_runner))

    # 第一轮：仍在审核中，不调用 season add
    s1 = worker.process_pending(force=True)
    assert s1.still_pending == 1
    assert s1.added == 0
    assert store.get_season_task("BV1TOP001").status == "pending"

    # 第二轮：过审开放浏览 -> 自动解析小节、入合集并置顶
    state_holder["state"] = 0
    state_holder["state_desc"] = "开放浏览"
    s2 = worker.process_pending(force=True)
    assert s2.added == 1
    assert s2.sorted_top == 1

    done_task = store.get_season_task("BV1TOP001")
    assert done_task.status == "done"
    assert done_task.season_id == 100002
    assert done_task.section_id == 200002
    assert any("sort" in c and "1002" in c for c in commands)


def test_season_worker_tail_mode_skips_sort(tmp_path: Path) -> None:
    """追尾模式仅执行 season add，不调用 season sort。"""
    cfg = _make_config(tmp_path)
    store = StateStore(cfg.app.db_path)
    store.enqueue_season_task(
        bvid="BV1TAIL01",
        platform="抖音",
        alias="主播A",
        season_id=100001,
        section_id=200001,
        season_name=None,
        section_title="正片",
        sort_mode="tail",
    )

    commands: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> CliResult:
        commands.append(cmd)
        if "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": "BV1TAIL01",
                            "aid": 123,
                            "title": "主播A",
                            "state": 0,
                            "state_desc": "开放浏览",
                            "videos_count": 1,
                        },
                    }
                ),
                "",
            )
        return CliResult(0, json.dumps({"success": True, "data": {"section_id": 200001}}), "")

    worker = SeasonWorker(cfg, store, BiliupClient("biliup", runner=fake_runner))
    summary = worker.process_pending(force=True)
    assert summary.added == 1
    assert summary.sorted_top == 0
    assert all("sort" not in c for c in commands)
    assert store.get_season_task("BV1TAIL01").status == "done"
