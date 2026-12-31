"""单文件与多别名共享合集抗限流上传、线上分 P 核对、满额切稿与安全删片编排。"""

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
class ArchiveCandidateItem:
    """绑定房间生效配置的单个待投稿候选文件。"""

    room: RoomConfig
    effective: EffectiveRoomSettings
    candidate: CandidateVideo


@dataclass(frozen=True)
class PlannedUploadAction:
    """单个候选文件的演练或实际执行结果摘要。"""

    platform: str
    alias: str
    file_path: Path
    action: str  # "create" / "append" / "remux" / "verify"
    needs_remux: bool
    target_bvid: str | None
    planned_title: str | None
    outcome: str  # "dry_run" / "uploaded" / "failed" / "aborted"
    detail: str = ""
    archive_key: str = ""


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
    """负责单房间或多别名共享归档组按序转封装、线上分 P 核对、建稿/切稿与安全删片。"""

    def __init__(
        self,
        config: AppConfig,
        store: StateStore,
        biliup_client: BiliupClient,
        remuxer: FlvRemuxer,
        *,
        sleep_fn: Callable[[float], None] | None = None,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.biliup = biliup_client
        self.remuxer = remuxer
        self._sleep = sleep_fn or time.sleep
        self._now = now_fn or time.time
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
        """兼容一期入口：依次处理单个房间内已排序的候选视频列表。"""
        effective = self.config.resolve_room(room)
        if not candidates:
            return RoomUploadSummary(platform=room.platform, alias=room.alias)
        items = [
            ArchiveCandidateItem(room=room, effective=effective, candidate=c) for c in candidates
        ]
        summaries = self.process_archive_group(effective.archive_key, items, dry_run=dry_run)
        return summaries[0]

    def process_archive_group(
        self,
        archive_key: str,
        items: list[ArchiveCandidateItem],
        *,
        dry_run: bool = False,
    ) -> list[RoomUploadSummary]:
        """按录制时间正序处理同一归档键下（单房间或多别名共享合集）的全部候选视频。"""
        if not items:
            return []

        ordered = sorted(
            items,
            key=lambda it: (
                it.candidate.recorded_at.timestamp(),
                it.candidate.segment_index,
                it.candidate.path.name,
            ),
        )
        summaries_by_room: dict[tuple[str, str], RoomUploadSummary] = {}
        for it in ordered:
            key = (it.room.platform, it.room.alias)
            if key not in summaries_by_room:
                summaries_by_room[key] = RoomUploadSummary(
                    platform=it.room.platform,
                    alias=it.room.alias,
                )

        # 演练模式下使用内存变量模拟共享组内分 P 追更与满额切稿，不改写 SQLite
        sim_target = self.store.get_archive_target(archive_key)
        sim_bvid = sim_target.active_bvid if sim_target else None
        sim_parts = sim_target.part_count if sim_target else 0

        total = len(ordered)
        for idx, item in enumerate(ordered):
            effective = item.effective
            candidate = item.candidate
            summary = summaries_by_room[(item.room.platform, item.room.alias)]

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
                            platform=effective.platform,
                            alias=effective.alias,
                            file_path=candidate.path,
                            action="create",
                            needs_remux=candidate.needs_remux,
                            target_bvid=None,
                            planned_title=title,
                            outcome="dry_run",
                            detail=f"预计新开稿件《{title}》（归档组 {archive_key}）",
                            archive_key=archive_key,
                        )
                    )
                    sim_bvid = "<NEW_BVID>"
                    sim_parts = 1
                else:
                    summary.actions.append(
                        PlannedUploadAction(
                            platform=effective.platform,
                            alias=effective.alias,
                            file_path=candidate.path,
                            action="append",
                            needs_remux=candidate.needs_remux,
                            target_bvid=sim_bvid,
                            planned_title=None,
                            outcome="dry_run",
                            detail=(
                                f"预计追加到 {sim_bvid}"
                                f"（当前 {sim_parts} P，归档组 {archive_key}）"
                            ),
                            archive_key=archive_key,
                        )
                    )
                    sim_parts += 1
                continue

            action = self._process_single_candidate(
                archive_key=archive_key,
                effective=effective,
                candidate=candidate,
                summary=summary,
            )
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

        return list(summaries_by_room.values())

    def _save_archive_progress(
        self,
        archive_key: str,
        effective: EffectiveRoomSettings,
        active_bvid: str,
        part_count: int,
    ) -> None:
        scope = effective.archive_scope_type
        self.store.upsert_archive_target(
            archive_key,
            active_bvid,
            part_count,
            scope_type=scope,
            platform=effective.platform if scope == "room" else None,
            alias=effective.alias if scope == "room" else None,
            season_id=effective.season_id,
            section_id=effective.section_id,
            season_name=effective.season_name,
            section_title=effective.section_title,
            mark_synced=True,
        )
        if scope != "room":
            # 镜像写入一期 alias_state 以便老查询命令可见，且不污染独立房间 archive_targets 键
            self.store.sync_legacy_alias_mirror(
                effective.platform,
                effective.alias,
                active_bvid,
                part_count,
                mark_synced=True,
            )

    def _process_single_candidate(
        self,
        *,
        archive_key: str,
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
                    archive_key=archive_key,
                )

        upload_size = upload_path.stat().st_size if upload_path.is_file() else candidate.size_bytes

        # 2. 判定新建稿件还是向活跃稿件追加分 P，追加前核对线上实时分 P 数
        target = self.store.get_archive_target(archive_key)
        active_bvid = target.active_bvid if target else None
        current_parts = target.part_count if target else 0
        need_new = (not active_bvid) or (current_parts >= effective.max_parts_per_video)

        if (
            not need_new
            and active_bvid
            and self.config.upload.verify_remote_parts_before_append
        ):
            try:
                remote_status = self.biliup.get_video_status(effective.cookie, active_bvid)
                remote_parts = max(0, remote_status.videos_count)
                if remote_parts != current_parts:
                    logger.info(
                        "线上分 P 核对校准 %s（归档组 %s）: %d P -> %d P",
                        active_bvid,
                        archive_key,
                        current_parts,
                        remote_parts,
                    )
                    current_parts = remote_parts
                    self._save_archive_progress(archive_key, effective, active_bvid, current_parts)
                if current_parts >= effective.max_parts_per_video:
                    logger.info(
                        "线上核对活跃稿件 %s 已有 %d P（阈值 %d），自动切开新稿",
                        active_bvid,
                        current_parts,
                        effective.max_parts_per_video,
                    )
                    need_new = True
            except BiliupCommandError as exc:
                policy = self.config.upload.remote_part_check_fail_policy
                if policy == "abort":
                    fail_detail = f"追加前线上分 P 核对失败（安全保留文件不误切）: {exc}"
                    logger.warning(fail_detail)
                    summary.failed_count += 1
                    if exc.kind == "rate_limit":
                        self.rate_limit_streak += 1
                    else:
                        self.rate_limit_streak = 0
                    self.store.upsert_file_task(
                        upload_path,
                        effective.platform,
                        effective.alias,
                        upload_size,
                        "failed",
                        remuxed_path=str(upload_path) if upload_path != src_path else None,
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
                        action="verify",
                        needs_remux=candidate.needs_remux,
                        target_bvid=active_bvid,
                        planned_title=None,
                        outcome="failed",
                        detail=fail_detail,
                        archive_key=archive_key,
                    )
                logger.warning(
                    "追加前线上分 P 核对失败（策略=use_local，沿用本地 %d P 继续追加）: %s",
                    current_parts,
                    exc,
                )

        action_name = "create" if need_new else "append"
        planned_title = (
            effective.render_title(candidate.recorded_date_yymmdd) if need_new else None
        )

        # 标记上传中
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
                archive_key=archive_key,
            )

        # 4. 上传成功：刷新归档锚点状态、登记异步合集任务、标记已上传并安全删片
        assert target_bvid is not None
        self.rate_limit_streak = 0
        summary.uploaded_count += 1

        self._save_archive_progress(archive_key, effective, target_bvid, new_total_parts)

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
                    "新稿 %s 已加入异步入合集队列（归档组=%s，目标小节=%s，排序=%s）",
                    target_bvid,
                    archive_key,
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
            archive_key=archive_key,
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

        has_interaction_flags = (
            effective.up_selection_reply or effective.up_close_reply or effective.up_close_danmu
        )
        if need_new and has_interaction_flags and effective.submit != "app":
            logger.warning(
                "房间 %s/%s 开启了互动控制项，但当前提交通道非 app，已自动跳过互动标志参数",
                effective.platform,
                effective.alias,
            )

        for idx, line in enumerate(lines):
            label = line or "auto"
            while True:
                try:
                    if need_new:
                        assert planned_title is not None
                        dtime_ts = (
                            int(self._now() + effective.dtime_seconds)
                            if effective.dtime_seconds is not None
                            else None
                        )
                        res = self.biliup.upload_video(
                            effective.cookie,
                            upload_path,
                            title=planned_title,
                            tid=effective.tid,
                            tid_v2=effective.tid_v2,
                            copyright_type=effective.copyright,
                            tags=effective.tags,
                            source=effective.render_source(),
                            desc=effective.render_desc(candidate.recorded_date_yymmdd),
                            dynamic=effective.render_dynamic(candidate.recorded_date_yymmdd),
                            dtime=dtime_ts,
                            cover=effective.cover,
                            is_only_self=effective.is_only_self,
                            no_reprint=effective.no_reprint,
                            dolby=effective.dolby,
                            lossless_music=effective.lossless_music,
                            charging_pay=effective.charging_pay,
                            up_selection_reply=effective.up_selection_reply,
                            up_close_reply=effective.up_close_reply,
                            up_close_danmu=effective.up_close_danmu,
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
