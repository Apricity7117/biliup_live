"""单轮同步与常驻守护循环总控编排器。"""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from logging.handlers import TimedRotatingFileHandler

from biliup_live.bililive_client import (
    BililiveActivitySnapshot,
    BililiveClient,
    BililiveUnavailableError,
)
from biliup_live.biliup_client import BiliupClient
from biliup_live.config import AppConfig
from biliup_live.db import StateStore
from biliup_live.remuxer import FlvRemuxer
from biliup_live.scanner import RoomScanner, RoomScanResult
from biliup_live.season_worker import SeasonWorker, SeasonWorkerSummary
from biliup_live.uploader import ArchiveCandidateItem, RoomUploadSummary, UploadCoordinator

logger = logging.getLogger(__name__)


@dataclass
class SyncSummary:
    """单轮完整同步的执行摘要。"""

    dry_run: bool
    bililive_unreachable: bool = False
    aborted_by_rate_limit: bool = False
    scan_results: list[RoomScanResult] = field(default_factory=list)
    upload_summaries: list[RoomUploadSummary] = field(default_factory=list)
    season_summary: SeasonWorkerSummary = field(default_factory=SeasonWorkerSummary)
    warnings: list[str] = field(default_factory=list)

    @property
    def total_candidates(self) -> int:
        return sum(len(item.candidates) for item in self.scan_results)

    @property
    def total_uploaded(self) -> int:
        return sum(item.uploaded_count for item in self.upload_summaries)

    @property
    def total_failed(self) -> int:
        return sum(item.failed_count for item in self.upload_summaries)


def configure_logging(config: AppConfig, *, verbose: bool = False) -> None:
    """初始化控制台与按天轮转文件日志。"""
    root_logger = logging.getLogger("biliup_live")
    root_logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    if root_logger.handlers:
        return

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)
    root_logger.addHandler(stream_handler)

    config.app.log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = TimedRotatingFileHandler(
        config.app.log_dir / "biliup_live.log",
        when="midnight",
        interval=1,
        backupCount=14,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    root_logger.addHandler(file_handler)


class Orchestrator:
    """串联探活、白名单扫描、抗限流上传与异步入合集的总控服务。"""

    def __init__(
        self,
        config: AppConfig,
        store: StateStore,
        *,
        bililive_client: BililiveClient | None = None,
        biliup_client: BiliupClient | None = None,
        remuxer: FlvRemuxer | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.bililive = bililive_client or (
            BililiveClient(
                config.bililive.base_url,
                timeout_seconds=config.bililive.timeout_seconds,
                path_prefix_from=config.bililive.path_prefix_from,
            )
            if config.bililive.base_url
            else None
        )
        self.biliup = biliup_client or BiliupClient(config.app.biliup_bin)
        self.remuxer = remuxer or FlvRemuxer(config.app.ffmpeg_bin)
        self._sleep = sleep_fn
        self._now = now_fn

    def run_once(
        self,
        *,
        dry_run: bool = False,
        alias_filter: str | None = None,
        include_failed: bool = False,
        force_season_check: bool = False,
    ) -> SyncSummary:
        """执行单轮扫描、上传与合集处理。"""
        summary = SyncSummary(dry_run=dry_run)

        # 1. 拉取 bililive-go 活跃录制与后处理快照
        snapshot: BililiveActivitySnapshot | None = None
        skip_upload_stage = False
        if self.bililive is not None:
            try:
                snapshot = self.bililive.fetch_activity_snapshot(self.config.app.recordings_root)
            except BililiveUnavailableError as exc:
                summary.bililive_unreachable = True
                if self.config.bililive.fail_closed_on_unreachable:
                    msg = (
                        "bililive-go 接口不可达且已启用安全拒传"
                        "（fail_closed_on_unreachable=true），"
                        f"本轮跳过录播扫描与上传: {exc}"
                    )
                    logger.error(msg)
                    summary.warnings.append(msg)
                    skip_upload_stage = True
                else:
                    msg = f"bililive-go 接口不可达，已降级仅依赖文件静默窗口: {exc}"
                    logger.warning(msg)
                    summary.warnings.append(msg)

        # 2. 扫描全部启用白名单房间，并按生效归档键聚合（同合集共享组跨别名合并排序）
        if not skip_upload_stage:
            scanner = RoomScanner(self.config, self.store, now_fn=self._now)
            coordinator = UploadCoordinator(
                self.config,
                self.store,
                self.biliup,
                self.remuxer,
                sleep_fn=self._sleep,
                now_fn=self._now,
            )
            rooms = self.config.enabled_rooms(alias_filter=alias_filter)
            grouped_items: dict[str, list[ArchiveCandidateItem]] = {}
            group_order: list[str] = []

            for room in rooms:
                scan_res = scanner.scan_room(
                    room,
                    snapshot=snapshot,
                    include_failed=include_failed,
                    persist_skips=not dry_run,
                )
                summary.scan_results.append(scan_res)
                if not scan_res.candidates:
                    continue

                effective = self.config.resolve_room(room)
                archive_key = effective.archive_key
                if archive_key not in grouped_items:
                    grouped_items[archive_key] = []
                    group_order.append(archive_key)
                for cand in scan_res.candidates:
                    grouped_items[archive_key].append(
                        ArchiveCandidateItem(room=room, effective=effective, candidate=cand)
                    )

            for archive_key in group_order:
                group_summaries = coordinator.process_archive_group(
                    archive_key,
                    grouped_items[archive_key],
                    dry_run=dry_run,
                )
                summary.upload_summaries.extend(group_summaries)
                if any(item.aborted_by_rate_limit for item in group_summaries):
                    summary.aborted_by_rate_limit = True
                    break

        # 3. 异步合集任务处理（不因某房间审核中阻塞上传）
        season_worker = SeasonWorker(self.config, self.store, self.biliup)
        summary.season_summary = season_worker.process_pending(
            dry_run=dry_run,
            force=force_season_check,
        )
        return summary

    def run_daemon(
        self,
        *,
        alias_filter: str | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        """启动常驻守护循环，响应 SIGINT/SIGTERM 优雅退出。"""
        event = stop_event or threading.Event()

        def _handle_signal(signum: int, _frame: object) -> None:
            logger.info("收到退出信号 %s，等待当前步骤结束后优雅停止", signum)
            event.set()

        prev_int = signal.getsignal(signal.SIGINT)
        prev_term = signal.getsignal(signal.SIGTERM)
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGINT, _handle_signal)
            signal.signal(signal.SIGTERM, _handle_signal)

        interval = self.config.app.scan_interval_seconds
        logger.info("biliup-live 守护进程已启动，扫描间隔 %d 秒", interval)
        try:
            while not event.is_set():
                try:
                    res = self.run_once(dry_run=False, alias_filter=alias_filter)
                    logger.info(
                        "本轮完成：候选 %d，成功 %d，失败 %d，入合集 %d",
                        res.total_candidates,
                        res.total_uploaded,
                        res.total_failed,
                        res.season_summary.added,
                    )
                except Exception:  # noqa: BLE001
                    logger.exception("守护循环单轮执行出现未捕获异常，将在下轮重试")
                event.wait(timeout=float(interval))
        finally:
            if threading.current_thread() is threading.main_thread():
                signal.signal(signal.SIGINT, prev_int)
                signal.signal(signal.SIGTERM, prev_term)
            logger.info("biliup-live 守护进程已停止")
