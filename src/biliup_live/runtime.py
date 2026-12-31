"""单飞调度控制器：统一管理后台守护循环、暂停/恢复、热配置读取与互斥同步触发。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from biliup_live.bililive_client import BililiveClient
from biliup_live.biliup_client import BiliupClient
from biliup_live.config import AppConfig
from biliup_live.config_store import ConfigStore
from biliup_live.db import StateStore
from biliup_live.orchestrator import Orchestrator, SyncSummary
from biliup_live.remuxer import FlvRemuxer
from biliup_live.season_worker import SeasonWorker, SeasonWorkerSummary

logger = logging.getLogger(__name__)


class SyncAlreadyRunningError(RuntimeError):
    """已有同步或合集检查任务正在执行，拒绝并发重复启动。"""


@dataclass(frozen=True)
class RuntimeSnapshot:
    """运行控制器对外暴露的实时状态快照。"""

    daemon_running: bool
    paused: bool
    is_busy: bool
    current_stage: str
    active_job_kind: str | None
    last_run_started_at: str | None
    last_run_finished_at: str | None
    last_run_summary: dict[str, Any] | None
    last_error: str | None
    next_run_at: str | None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt is not None else None


def summarize_sync_result(summary: SyncSummary) -> dict[str, Any]:
    """将 SyncSummary 转为简洁可序列化的状态摘要。"""
    return {
        "dry_run": summary.dry_run,
        "bililive_unreachable": summary.bililive_unreachable,
        "aborted_by_rate_limit": summary.aborted_by_rate_limit,
        "total_candidates": summary.total_candidates,
        "total_uploaded": summary.total_uploaded,
        "total_failed": summary.total_failed,
        "season_checked": summary.season_summary.checked,
        "season_added": summary.season_summary.added,
        "season_sorted_top": summary.season_summary.sorted_top,
        "warnings": list(summary.warnings),
    }


class RuntimeController:
    """进程内单飞调度控制器（守护循环 + 手动触发 + 暂停恢复 + 配置热加载）。"""

    def __init__(
        self,
        config_store: ConfigStore,
        store: StateStore,
        *,
        bililive_factory: Callable[[AppConfig], BililiveClient | None] | None = None,
        biliup_factory: Callable[[AppConfig], BiliupClient] | None = None,
        remuxer_factory: Callable[[AppConfig], FlvRemuxer] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.config_store = config_store
        self.store = store
        self._bililive_factory = bililive_factory
        self._biliup_factory = biliup_factory
        self._remuxer_factory = remuxer_factory
        self._sleep_fn = sleep_fn
        self._now_fn = now_fn

        self._exec_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._daemon_thread: threading.Thread | None = None

        self._paused = False
        self._is_busy = False
        self._current_stage = "idle"
        self._active_job_kind: str | None = None
        self._last_run_started_at: datetime | None = None
        self._last_run_finished_at: datetime | None = None
        self._last_run_summary: dict[str, Any] | None = None
        self._last_error: str | None = None
        self._next_run_at: datetime | None = None

    def _build_orchestrator(self, cfg: AppConfig) -> Orchestrator:
        bl = (
            self._bililive_factory(cfg)
            if self._bililive_factory is not None
            else (
                BililiveClient(
                    cfg.bililive.base_url,
                    timeout_seconds=cfg.bililive.timeout_seconds,
                    path_prefix_from=cfg.bililive.path_prefix_from,
                )
                if cfg.bililive.base_url
                else None
            )
        )
        bu = (
            self._biliup_factory(cfg)
            if self._biliup_factory is not None
            else BiliupClient(cfg.app.biliup_bin)
        )
        rmx = (
            self._remuxer_factory(cfg)
            if self._remuxer_factory is not None
            else FlvRemuxer(cfg.app.ffmpeg_bin)
        )
        return Orchestrator(
            cfg,
            self.store,
            bililive_client=bl,
            biliup_client=bu,
            remuxer=rmx,
            sleep_fn=self._sleep_fn,
            now_fn=self._now_fn,
        )

    def get_snapshot(self) -> RuntimeSnapshot:
        """返回线程安全的当前运行状态快照。"""
        with self._state_lock:
            daemon_alive = self._daemon_thread is not None and self._daemon_thread.is_alive()
            return RuntimeSnapshot(
                daemon_running=daemon_alive,
                paused=self._paused,
                is_busy=self._is_busy,
                current_stage=self._current_stage,
                active_job_kind=self._active_job_kind,
                last_run_started_at=_iso(self._last_run_started_at),
                last_run_finished_at=_iso(self._last_run_finished_at),
                last_run_summary=dict(self._last_run_summary) if self._last_run_summary else None,
                last_error=self._last_error,
                next_run_at=_iso(self._next_run_at),
            )

    def pause(self) -> RuntimeSnapshot:
        """暂停后台定时轮询（不影响已开始的当前步骤，且仍允许手动触发同步）。"""
        with self._state_lock:
            self._paused = True
            self._next_run_at = None
        return self.get_snapshot()

    def resume(self) -> RuntimeSnapshot:
        """恢复后台定时轮询并唤醒调度线程。"""
        with self._state_lock:
            self._paused = False
        self._wake_event.set()
        return self.get_snapshot()

    def start_daemon(self) -> None:
        """启动后台守护调度线程（幂等）。"""
        with self._state_lock:
            if self._daemon_thread is not None and self._daemon_thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            thread = threading.Thread(
                target=self._daemon_loop,
                name="biliup-live-scheduler",
                daemon=True,
            )
            self._daemon_thread = thread
            thread.start()

    def stop_daemon(self, *, timeout: float = 5.0) -> None:
        """通知后台守护线程优雅退出并等待结束。"""
        self._stop_event.set()
        self._wake_event.set()
        thread = self._daemon_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _daemon_loop(self) -> None:
        logger.info("RuntimeController 后台调度循环已启动")
        while not self._stop_event.is_set():
            with self._state_lock:
                is_paused = self._paused

            if not is_paused:
                try:
                    self.trigger_sync(job_kind="scheduled_sync")
                except SyncAlreadyRunningError:
                    logger.info("检测到手动同步正在进行，跳过本次定时调度触发")
                except Exception:  # noqa: BLE001
                    logger.exception("后台定时同步出现未捕获异常")

            cfg = self.config_store.get_effective_config()
            interval = max(5, int(cfg.app.scan_interval_seconds))
            with self._state_lock:
                self._next_run_at = (
                    None if self._paused else _utc_now() + timedelta(seconds=interval)
                )

            self._wake_event.clear()
            self._wake_event.wait(timeout=float(interval))
        with self._state_lock:
            self._next_run_at = None
        logger.info("RuntimeController 后台调度循环已停止")

    def run_dry_run(
        self,
        *,
        alias_filter: str | None = None,
        include_failed: bool = False,
    ) -> SyncSummary:
        """基于最新热配置执行只读演练预览（不改写磁盘或数据库）。"""
        cfg = self.config_store.get_effective_config()
        orch = self._build_orchestrator(cfg)
        return orch.run_once(
            dry_run=True,
            alias_filter=alias_filter,
            include_failed=include_failed,
        )

    def trigger_sync(
        self,
        *,
        alias_filter: str | None = None,
        include_failed: bool = False,
        force_season_check: bool = False,
        job_kind: str = "manual_sync",
    ) -> SyncSummary:
        """以单飞互斥锁执行单轮真实同步，已有任务运行时立即抛出 SyncAlreadyRunningError。"""
        if not self._exec_lock.acquire(blocking=False):
            raise SyncAlreadyRunningError("当前已有同步或合集检查任务正在执行，请稍后再试")

        started = _utc_now()
        with self._state_lock:
            self._is_busy = True
            self._current_stage = "syncing"
            self._active_job_kind = job_kind
            self._last_run_started_at = started
            self._last_error = None

        try:
            cfg = self.config_store.get_effective_config()
            orch = self._build_orchestrator(cfg)
            summary = orch.run_once(
                dry_run=False,
                alias_filter=alias_filter,
                include_failed=include_failed,
                force_season_check=force_season_check,
            )
            with self._state_lock:
                self._last_run_summary = summarize_sync_result(summary)
                self._last_error = "; ".join(summary.warnings) if summary.warnings else None
            return summary
        except Exception as exc:  # noqa: BLE001
            with self._state_lock:
                self._last_error = str(exc)
            raise
        finally:
            with self._state_lock:
                self._is_busy = False
                self._current_stage = "idle"
                self._active_job_kind = None
                self._last_run_finished_at = _utc_now()
            self._exec_lock.release()

    def trigger_sync_async(
        self,
        *,
        alias_filter: str | None = None,
        include_failed: bool = False,
        force_season_check: bool = False,
    ) -> None:
        """在后台线程以单飞互斥方式触发一次同步，若已在运行立即抛出 SyncAlreadyRunningError。"""
        if not self._exec_lock.acquire(blocking=False):
            raise SyncAlreadyRunningError("当前已有同步或合集检查任务正在执行，请稍后再试")

        started = _utc_now()
        with self._state_lock:
            self._is_busy = True
            self._current_stage = "syncing"
            self._active_job_kind = "manual_sync"
            self._last_run_started_at = started
            self._last_error = None

        def _worker() -> None:
            try:
                cfg = self.config_store.get_effective_config()
                orch = self._build_orchestrator(cfg)
                summary = orch.run_once(
                    dry_run=False,
                    alias_filter=alias_filter,
                    include_failed=include_failed,
                    force_season_check=force_season_check,
                )
                with self._state_lock:
                    self._last_run_summary = summarize_sync_result(summary)
                    self._last_error = "; ".join(summary.warnings) if summary.warnings else None
            except Exception as exc:  # noqa: BLE001
                logger.exception("手动后台同步执行失败")
                with self._state_lock:
                    self._last_error = str(exc)
            finally:
                with self._state_lock:
                    self._is_busy = False
                    self._current_stage = "idle"
                    self._active_job_kind = None
                    self._last_run_finished_at = _utc_now()
                self._exec_lock.release()

        thread = threading.Thread(target=_worker, name="biliup-live-manual-sync", daemon=True)
        thread.start()

    def trigger_season_check(self, *, force: bool = True) -> SeasonWorkerSummary:
        """以单飞互斥锁立即检查待入合集队列。"""
        if not self._exec_lock.acquire(blocking=False):
            raise SyncAlreadyRunningError("当前已有同步或合集检查任务正在执行，请稍后再试")

        with self._state_lock:
            self._is_busy = True
            self._current_stage = "checking_seasons"
            self._active_job_kind = "season_check"

        try:
            cfg = self.config_store.get_effective_config()
            bu = (
                self._biliup_factory(cfg)
                if self._biliup_factory is not None
                else BiliupClient(cfg.app.biliup_bin)
            )
            worker = SeasonWorker(cfg, self.store, bu)
            return worker.process_pending(dry_run=False, force=force)
        finally:
            with self._state_lock:
                self._is_busy = False
                self._current_stage = "idle"
                self._active_job_kind = None
            self._exec_lock.release()
