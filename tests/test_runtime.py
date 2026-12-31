"""RuntimeController 单飞互斥锁、暂停/恢复与热配置读取测试。"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from biliup_live.biliup_client import BiliupClient, CliResult
from biliup_live.config import RoomConfig
from biliup_live.config_store import load_runtime_config
from biliup_live.runtime import RuntimeController, SyncAlreadyRunningError


def _write_cfg(tmp_path: Path) -> Path:
    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{(tmp_path / 'rec').as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
scan_interval_seconds = 60
file_stable_seconds = 60

[upload]
default_cookie = "{(tmp_path / 'cookie.json').as_posix()}"
lines = ["bda2"]

[[rooms]]
platform = "抖音"
alias = "主播A"
""",
        encoding="utf-8",
    )
    return cfg_path


def test_runtime_controller_singleflight_and_pause_resume(tmp_path: Path) -> None:
    """验证单飞互斥锁拒绝并发同步、暂停/恢复状态与热配置读取。"""
    cfg_path = _write_cfg(tmp_path)
    _, store, cfg_store = load_runtime_config(cfg_path)

    entered = threading.Event()
    release = threading.Event()

    # 往合集队列塞一条任务，利用 biliup.get_video_status 阻塞来测试并发互斥
    store.enqueue_season_task(
        bvid="BV1LOCK001",
        platform="抖音",
        alias="主播A",
        season_id=100,
        section_id=200,
        season_name=None,
    )

    def blocking_runner(_cmd: list[str]) -> CliResult:
        entered.set()
        release.wait(timeout=5.0)
        return CliResult(
            0,
            '{"success": true, "data": {"bvid": "BV1LOCK001", "aid": 1, "title": "t", '
            '"state": -1, "state_desc": "审核中", "videos_count": 1}}',
            "",
        )

    controller = RuntimeController(
        cfg_store,
        store,
        biliup_factory=lambda _cfg: BiliupClient("biliup", runner=blocking_runner),
    )

    controller.trigger_sync_async(force_season_check=True)
    assert entered.wait(timeout=3.0)
    snap_busy = controller.get_snapshot()
    assert snap_busy.is_busy is True
    assert snap_busy.active_job_kind == "manual_sync"

    # 并发再次触发必须被单飞锁立即拦截
    with pytest.raises(SyncAlreadyRunningError):
        controller.trigger_sync()

    release.set()
    # 等待后台线程释放锁
    for _ in range(50):
        if not controller.get_snapshot().is_busy:
            break
        threading.Event().wait(0.05)

    snap_done = controller.get_snapshot()
    assert snap_done.is_busy is False
    assert snap_done.last_run_summary is not None

    # 暂停与恢复
    assert controller.pause().paused is True
    assert controller.resume().paused is False

    # 热配置更新：新增房间后 dry_run 立即感知
    cfg_store.upsert_room(RoomConfig(platform="B站", alias="热新增主播"))
    dry = controller.run_dry_run()
    assert len(dry.scan_results) == 2
