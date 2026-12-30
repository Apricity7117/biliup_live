"""单文件抗限流上传、分 P 满额切稿与安全删片编排。"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from biliup_live.biliup_client import BiliupClient, BiliupCommandError
from biliup_live.config import AppConfig, EffectiveRoomSettings, RoomConfig
from biliup_live.db import StateStore
from biliup_live.remuxer import FlvRemuxer, RemuxError
from biliup_live.scanner import CandidateVideo

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PlannedUploadAction:
    """单个候选文件的演练或实际执行结果摘要。"""

    platform: str
    alias: str
    file_path: Path
    action: str  # "create" / "append"
    needs_remux: bool
    target_bvid: str | None
    planned_title: str | None
    outcome: str  # "dry_run" / "uploaded" / "failed" / "aborted"
    detail: str = ""


@dataclass
class RoomUploadSummary:
    """单个白名单房间本轮上传汇总。"""

    platform: str
    alias: str
    uploaded_count: int = 0
    failed_count: int = 0
    remuxed_count: int = 0
    new_archives: list[str] = field(default_factory=list)
    aborted_by_rate_limit: bool = False
    actions: list[PlannedUploadAction] = field(default_factory=list)


class UploadCoordinator:
    """负责单房间按序转封装、建稿/切稿/追加、线路降级、限流退避与安全删片。"""

    def __init__(
        self,
        config: AppConfig,
        store: StateStore,
        biliup_client: BiliupClient,
        remuxer: FlvRemuxer,
        *,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.biliup = biliup_client
        self.remuxer = remuxer
        self._sleep = sleep_fn or time.sleep
        self.rate_limit_streak = 0

    def _candidate_lines(self) -> list[str | None]:
        if self.config.upload.lines == ["auto"]:
            return [None]
        return list(self.config.upload.lines)

    def process_room_candidates(
        self,
        room: RoomConfig,
        candidates: list[CandidateVideo],
        *,
        dry_run: bool = False,
    ) -> RoomUploadSummary:
        """依次处理房间内已排序的候选视频列表。"""
        effective = self.config.resolve_room(room)
        summary = RoomUploadSummary(platform=room.platform, alias=room.alias)
        if not candidates:
            return summary

        # 演练模式下用内存变量模拟切稿，不改写 SQLite
        sim_state = self.store.get_alias_state(room.platform, room.alias)
        sim_bvid = sim_state.active_bvid if sim_state else None
        sim_parts = sim_state.part_count if sim_state else 0

        total = len(candidates)
        for idx, candidate in enumerate(candidates):
            if self.rate_limit_streak >= self.config.upload.rate_limit_abort_streak:
                summary.aborted_by_rate_limit = True
                logger.error(
                    "连续 %d 个文件触发账号限流熔断，中止本轮上传",
                    self.rate_limit_streak,
                )
                break

            if dry_run:
                will_create = (not sim_bvid) or (sim_parts >= effective.max_parts_per_video)
                if will_create:
                    title = effective.render_title(candidate.recorded_date_yymmdd)
                    summary.actions.append(
                        PlannedUploadAction(
                            platform=room.platform,
                            alias=room.alias,
                            file_path=candidate.path,
                            action="create",
                            needs_remux=candidate.needs_remux,
                            target_bvid=None,
                            planned_title=title,
                            outcome="dry_run",
                            detail=f"预计新开稿件《{title}》",
                        )
                    )
                    sim_bvid = "<NEW_BVID>"
                    sim_parts = 1
                else:
                    summary.actions.append(
                        PlannedUploadAction(
                            platform=room.platform,
                            alias=room.alias,
                            file_path=candidate.path,
                            action="append",
                            needs_remux=candidate.needs_remux,
                            target_bvid=sim_bvid,
                            planned_title=None,
                            outcome="dry_run",
                            detail=f"预计追加到 {sim_bvid}（当前 {sim_parts} P）",
                        )
                    )
                    sim_parts += 1
                continue

            action = self._process_single_candidate(effective, candidate, summary)
            summary.actions.append(action)

            if self.rate_limit_streak >= self.config.upload.rate_limit_abort_streak:
                summary.aborted_by_rate_limit = True
                logger.error(
                    "连续 %d 个文件触发账号限流熔断，中止后续任务",
                    self.rate_limit_streak,
                )
                break

            if action.outcome == "uploaded" and idx + 1 < total:
                interval = self.config.upload.file_interval_seconds
                if interval > 0:
                    logger.info("等待 %d 秒后处理下一个视频文件", interval)
                    self._sleep(float(interval))

        return summary

    def _process_single_candidate(
        self,
        effective: EffectiveRoomSettings,
        candidate: CandidateVideo,
        summary: RoomUploadSummary,
    ) -> PlannedUploadAction:
        src_path = candidate.path
        upload_path = src_path

        # 1. 若为 FLV，先执行无损转封装
        if candidate.needs_remux:
            self.store.upsert_file_task(
                src_path,
                effective.platform,
                effective.alias,
                candidate.size_bytes,
                "remuxing",
            )
            try:
                upload_path = self.remuxer.remux(src_path, delete_source=True)
                summary.remuxed_count += 1
                logger.info("FLV 无损转封装完成: %s -> %s", src_path.name, upload_path.name)
            except RemuxError as exc:
                self.store.upsert_file_task(
                    src_path,
                    effective.platform,
                    effective.alias,
                    candidate.size_bytes,
                    "failed",
                    last_error=str(exc),
                    increment_retry=True,
                )
                summary.failed_count += 1
                logger.error("FLV 转封装失败，保留源文件: %s", exc)
                return PlannedUploadAction(
                    platform=effective.platform,
                    alias=effective.alias,
                    file_path=src_path,
                    action="remux",
                    needs_remux=True,
                    target_bvid=None,
                    planned_title=None,
                    outcome="failed",
                    detail=str(exc),
                )

        upload_size = upload_path.stat().st_size if upload_path.is_file() else candidate.size_bytes

        # 2. 判定是新建稿件还是向活跃稿件追加分 P
        alias_state = self.store.get_alias_state(effective.platform, effective.alias)
        active_bvid = alias_state.active_bvid if alias_state else None
        current_parts = alias_state.part_count if alias_state else 0
        need_new = (not active_bvid) or (current_parts >= effective.max_parts_per_video)

        action_name = "create" if need_new else "append"
        planned_title = (
            effective.render_title(candidate.recorded_date_yymmdd) if need_new else None
        )

        # 标记上传中（以最终待上传路径为任务主键，若来自 FLV 则同时更新源路径记录）
        self.store.upsert_file_task(
            upload_path,
            effective.platform,
            effective.alias,
            upload_size,
            "uploading",
            remuxed_path=str(upload_path) if upload_path != src_path else None,
        )
        if upload_path != src_path:
            self.store.upsert_file_task(
                src_path,
                effective.platform,
                effective.alias,
                candidate.size_bytes,
                "uploading",
                remuxed_path=str(upload_path),
            )

        # 3. 执行多线路降级与 601 限流梯度退避上传
        ok, target_bvid, new_total_parts, fail_kind, fail_detail = self._upload_with_resilience(
            effective=effective,
            upload_path=upload_path,
            candidate=candidate,
            need_new=need_new,
            active_bvid=active_bvid,
            planned_title=planned_title,
            current_parts=current_parts,
        )

        if not ok:
            summary.failed_count += 1
            if fail_kind == "rate_limit":
                self.rate_limit_streak += 1
            else:
                self.rate_limit_streak = 0

            self.store.upsert_file_task(
                upload_path,
                effective.platform,
                effective.alias,
                upload_size,
                "failed",
                last_error=fail_detail,
                increment_retry=True,
            )
            if upload_path != src_path:
                self.store.upsert_file_task(
                    src_path,
                    effective.platform,
                    effective.alias,
                    candidate.size_bytes,
                    "failed",
                    remuxed_path=str(upload_path),
                    last_error=fail_detail,
                    increment_retry=True,
                )
            return PlannedUploadAction(
                platform=effective.platform,
                alias=effective.alias,
                file_path=upload_path,
                action=action_name,
                needs_remux=candidate.needs_remux,
                target_bvid=active_bvid,
                planned_title=planned_title,
                outcome="failed",
                detail=fail_detail,
            )

        # 4. 上传成功：刷新房间状态、登记异步合集任务、标记已上传并安全删片
        assert target_bvid is not None
        self.rate_limit_streak = 0
        summary.uploaded_count += 1

        self.store.upsert_alias_state(
            effective.platform,
            effective.alias,
            target_bvid,
            new_total_parts,
            mark_synced=True,
        )

        if need_new:
            summary.new_archives.append(target_bvid)
            if effective.has_season_target:
                self.store.enqueue_season_task(
                    bvid=target_bvid,
                    platform=effective.platform,
                    alias=effective.alias,
                    season_id=effective.season_id,
                    section_id=effective.section_id,
                    season_name=effective.season_name,
                    section_title=effective.section_title,
                    sort_mode=effective.sort_mode,
                )
                logger.info(
                    "新稿 %s 已加入异步入合集队列（目标小节=%s，排序=%s）",
                    target_bvid,
                    effective.section_id or effective.season_name or effective.season_id,
                    effective.sort_mode,
                )

        self.store.upsert_file_task(
            upload_path,
            effective.platform,
            effective.alias,
            upload_size,
            "uploaded",
            bvid=target_bvid,
            remuxed_path=str(upload_path) if upload_path != src_path else None,
            last_error=None,
        )
        if upload_path != src_path:
            self.store.upsert_file_task(
                src_path,
                effective.platform,
                effective.alias,
                candidate.size_bytes,
                "uploaded",
                bvid=target_bvid,
                remuxed_path=str(upload_path),
                last_error=None,
            )

        # 仅删除所传视频本体，绝不触碰 danmaku/ 或目录内其他文件
        if self.config.upload.delete_after_upload and upload_path.is_file():
            upload_path.unlink(missing_ok=True)
            logger.info("上传确认成功，已删除本地视频本体: %s", upload_path.name)

        return PlannedUploadAction(
            platform=effective.platform,
            alias=effective.alias,
            file_path=upload_path,
            action=action_name,
            needs_remux=candidate.needs_remux,
            target_bvid=target_bvid,
            planned_title=planned_title,
            outcome="uploaded",
            detail=f"{target_bvid}（当前 {new_total_parts} P）",
        )

    def _upload_with_resilience(
        self,
        *,
        effective: EffectiveRoomSettings,
        upload_path: Path,
        candidate: CandidateVideo,
        need_new: bool,
        active_bvid: str | None,
        planned_title: str | None,
        current_parts: int,
    ) -> tuple[bool, str | None, int, str, str]:
        """执行线路降级与账号 601 限流同线路退避重试。"""
        lines = self._candidate_lines()
        backoff_minutes = self.config.upload.rate_limit_backoff_minutes
        waits_used = 0
        last_kind = "other"
        last_error = ""

        for idx, line in enumerate(lines):
            label = line or "auto"
            while True:
                try:
                    if need_new:
                        assert planned_title is not None
                        res = self.biliup.upload_video(
                            effective.cookie,
                            upload_path,
                            title=planned_title,
                            tid=effective.tid,
                            copyright_type=effective.copyright,
                            tags=effective.tags,
                            source=effective.render_source(),
                            desc=effective.render_desc(candidate.recorded_date_yymmdd),
                            cover=effective.cover,
                            is_only_self=effective.is_only_self,
                            line=line,
                            limit=self.config.upload.limit,
                            submit=effective.submit,
                        )
                        return True, res.bvid, max(1, res.videos_count), "ok", ""

                    assert active_bvid is not None
                    ap = self.biliup.append_video(
                        effective.cookie,
                        active_bvid,
                        upload_path,
                        line=line,
                        limit=self.config.upload.limit,
                        submit=effective.submit,
                    )
                    total_parts = ap.total_parts if ap.total_parts > 0 else current_parts + 1
                    return True, active_bvid, total_parts, "ok", ""

                except BiliupCommandError as exc:
                    last_kind = exc.kind
                    last_error = f"[{exc.kind}] {exc}"
                    logger.warning(
                        "上传失败（线路=%s，分类=%s）%s: %s",
                        label,
                        exc.kind,
                        upload_path.name,
                        exc,
                    )

                    if exc.kind == "rate_limit":
                        if waits_used >= len(backoff_minutes):
                            logger.error(
                                "账号限流退避已耗尽 %d 次，本文件记为限流失败: %s",
                                len(backoff_minutes),
                                upload_path.name,
                            )
                            return False, None, current_parts, "rate_limit", last_error
                        minutes = backoff_minutes[waits_used]
                        waits_used += 1
                        logger.warning(
                            "触发账号限流，将在 %d 分钟后于同线路 %s 重试（第 %d/%d 次）",
                            minutes,
                            label,
                            waits_used,
                            len(backoff_minutes),
                        )
                        self._sleep(float(minutes * 60))
                        continue

                    if exc.kind == "line":
                        if idx + 1 < len(lines):
                            logger.warning(
                                "线路 %s 故障，立即切换下一候选线路 %s",
                                label,
                                lines[idx + 1],
                            )
                        break

                    # auth_expired / duplicate / not_found / other 不重试
                    return False, None, current_parts, exc.kind, last_error

        return False, None, current_parts, last_kind, last_error or "候选上传线路均失败"
