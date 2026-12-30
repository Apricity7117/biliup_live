"""抗限流上传编排、线路降级、熔断与崩溃恢复单元测试。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from biliup_live.biliup_client import BiliupClient, CliResult
from biliup_live.config import load_config
from biliup_live.db import StateStore
from biliup_live.remuxer import FlvRemuxer
from biliup_live.scanner import CandidateVideo
from biliup_live.uploader import UploadCoordinator


def _make_config(tmp_path: Path, *, max_parts: int = 195, interval: int = 0):
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"

[upload]
default_cookie = "{(tmp_path / 'cookie.json').as_posix()}"
min_file_size_mb = 0.001
max_parts_per_video = {max_parts}
lines = ["bda2", "tx", "cntx"]
file_interval_seconds = {interval}
rate_limit_backoff_minutes = [5, 10, 20, 40]
rate_limit_abort_streak = 3

[[rooms]]
platform = "抖音"
alias = "主播A"
""",
        encoding="utf-8",
    )
    return load_config(cfg_path)


def _candidate(path: Path, dt: str = "2026-12-30 10-00-00") -> CandidateVideo:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 4096)
    return CandidateVideo(
        platform="抖音",
        alias="主播A",
        path=path,
        size_bytes=4096,
        recorded_at=datetime.strptime(dt, "%Y-%m-%d %H-%M-%S"),
        segment_index=-1,
    )


def test_line_fallback_switches_immediately_without_sleep(tmp_path: Path) -> None:
    """线路故障时应立即切换下一候选线路（无等待）并成功上传。"""
    cfg = _make_config(tmp_path)
    store = StateStore(cfg.app.db_path)
    tried_lines: list[str] = []
    sleeps: list[float] = []

    def fake_runner(cmd: list[str]) -> CliResult:
        line_val = cmd[cmd.index("--line") + 1]
        tried_lines.append(line_val)
        if line_val == "bda2":
            return CliResult(1, "", "error sending request for url (https://upos-sz-bda2.bilivideo.com)")
        payload = {
            "success": True,
            "data": {"bvid": "BV1LINEOK", "aid": 1, "videos_count": 1},
        }
        return CliResult(0, json.dumps(payload), "")

    coord = UploadCoordinator(
        cfg,
        store,
        BiliupClient("biliup", runner=fake_runner),
        FlvRemuxer("ffmpeg"),
        sleep_fn=sleeps.append,
    )
    vid = _candidate(tmp_path / "rec" / "p1.mp4")
    summary = coord.process_room_candidates(cfg.rooms[0], [vid])

    assert tried_lines == ["bda2", "tx"]
    assert sleeps == []
    assert summary.uploaded_count == 1
    assert not vid.path.exists()


def test_rate_limit_backoff_same_line_and_circuit_breaker(tmp_path: Path) -> None:
    """601 限流须在同一线路按 [5,10,20,40] 分钟退避，连续 3 个文件失败触发熔断且保留源文件。"""
    cfg = _make_config(tmp_path)
    store = StateStore(cfg.app.db_path)
    sleeps: list[float] = []
    tried_lines: list[str] = []

    def always_601(cmd: list[str]) -> CliResult:
        tried_lines.append(cmd[cmd.index("--line") + 1])
        return CliResult(
            6,
            json.dumps(
                {
                    "success": False,
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Bilibili API error (601): 您上传视频过快",
                        "retryable": True,
                    },
                }
            ),
            "",
        )

    coord = UploadCoordinator(
        cfg,
        store,
        BiliupClient("biliup", runner=always_601),
        FlvRemuxer("ffmpeg"),
        sleep_fn=sleeps.append,
    )
    vids = [_candidate(tmp_path / "rec" / f"p{i}.mp4") for i in range(1, 5)]
    summary = coord.process_room_candidates(cfg.rooms[0], vids)

    assert summary.aborted_by_rate_limit is True
    assert summary.failed_count == 3
    # 第 4 个文件因熔断未被尝试
    assert len(summary.actions) == 3
    # 全程停留在同一线路 bda2，未盲目换线
    assert set(tried_lines) == {"bda2"}
    # 每个文件退避 [300, 600, 1200, 2400] 秒，共 3 个文件
    assert sleeps == [300.0, 600.0, 1200.0, 2400.0] * 3
    # 所有失败与未尝试文件均保留在原处
    assert all(v.path.is_file() for v in vids)


def test_crash_recovery_skips_uploaded_and_retries_uploading(tmp_path: Path) -> None:
    """进程中途退出后重跑：已登记 uploaded 不重复投，中断的 uploading 可继续完成。"""
    cfg = _make_config(tmp_path)
    store = StateStore(cfg.app.db_path)

    v1 = tmp_path / "rec" / "抖音" / "主播A" / "videos" / "[2026-12-30 10-00-00][a][1].mp4"
    v2 = tmp_path / "rec" / "抖音" / "主播A" / "videos" / "[2026-12-30 11-00-00][a][2].mp4"
    v1.parent.mkdir(parents=True, exist_ok=True)
    v1.write_bytes(b"1" * 8192)
    v2.write_bytes(b"2" * 8192)
    import os

    old = 1_700_000_000.0
    os.utime(v1, (old, old))
    os.utime(v2, (old, old))

    # 模拟 v1 已上传但进程在删片前崩溃，v2 停留在 uploading 中间态
    store.upsert_alias_state("抖音", "主播A", "BV1CRASH", 1)
    store.upsert_file_task(v1, "抖音", "主播A", 8192, "uploaded", bvid="BV1CRASH")
    store.upsert_file_task(v2, "抖音", "主播A", 8192, "uploading")

    from biliup_live.scanner import RoomScanner

    scanner = RoomScanner(cfg, store, now_fn=lambda: old + 600)
    scan_res = scanner.scan_room(cfg.rooms[0])
    assert [c.path for c in scan_res.candidates] == [v2]
