"""异步合集归档工作器：轮询新稿过审状态、自动入合集并支持可选置顶排序。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from biliup_live.biliup_client import BiliupClient, BiliupCommandError
from biliup_live.config import AppConfig
from biliup_live.db import SeasonTask, StateStore

logger = logging.getLogger(__name__)

# B 站稿件明确退回/锁定的常见状态码（审核中通常为 -1/-6/-30 等）
_REJECTED_STATES: frozenset[int] = frozenset({-2, -4, -16})


@dataclass
class SeasonWorkerSummary:
    """单轮异步合集处理汇总。"""

    checked: int = 0
    added: int = 0
    sorted_top: int = 0
    still_pending: int = 0
    failed: int = 0
    messages: list[str] = field(default_factory=list)


def _should_skip_by_interval(task: SeasonTask, interval_seconds: int, now: datetime) -> bool:
    """判断该合集任务是否刚检查过、尚未到达下次轮询间隔。"""
    if not task.last_checked_at:
        return False
    try:
        checked_at = datetime.fromisoformat(task.last_checked_at)
    except ValueError:
        return False
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=UTC)
    return (now - checked_at).total_seconds() < interval_seconds


class SeasonWorker:
    """独立处理 `season_tasks` 待入合集队列，不阻塞正常分 P 上传。"""

    def __init__(
        self,
        config: AppConfig,
        store: StateStore,
        biliup_client: BiliupClient,
    ) -> None:
        self.config = config
        self.store = store
        self.biliup = biliup_client

    def process_pending(
        self,
        *,
        dry_run: bool = False,
        force: bool = False,
        now: datetime | None = None,
    ) -> SeasonWorkerSummary:
        """扫描并处理所有 pending 状态的待入合集任务。"""
        summary = SeasonWorkerSummary()
        pending_tasks = self.store.list_season_tasks(status="pending")
        if not pending_tasks:
            return summary

        current_time = now or datetime.now(UTC)
        interval = self.config.season.check_interval_seconds

        for task in pending_tasks:
            room = self.config.find_room(task.platform, task.alias)
            if room is None:
                msg = f"合集任务 {task.bvid} 对应房间 {task.platform}/{task.alias} 不在配置中，跳过"
                logger.warning(msg)
                summary.messages.append(msg)
                continue

            effective = self.config.resolve_room(room)
            if effective.is_only_self:
                msg = f"稿件 {task.bvid} 所属房间已设为仅自己可见，跳过入合集"
                logger.info(msg)
                summary.messages.append(msg)
                continue

            if not force and not dry_run and _should_skip_by_interval(task, interval, current_time):
                summary.still_pending += 1
                continue

            if dry_run:
                summary.messages.append(
                    f"[演练] 待检查稿件 {task.bvid}（{task.platform}/{task.alias}）"
                    f" -> 目标小节={task.section_id or task.season_name or task.season_id}，"
                    f"排序={task.sort_mode}"
                )
                continue

            summary.checked += 1
            self._handle_single_task(task, effective.cookie, summary)

        return summary

    def _resolve_target_section(
        self,
        task: SeasonTask,
        cookie,
    ) -> tuple[int | None, int]:
        """解析目标合集 ID 与小节 ID（支持按合集名自动定位默认「正片」小节）。"""
        if task.section_id is not None and (task.season_id is not None or task.sort_mode != "top"):
            return task.season_id, task.section_id

        seasons = self.biliup.list_seasons(cookie)

        # 若已知 section_id，仅需补齐所属 season_id（用于 sort 置顶）
        if task.section_id is not None:
            for season in seasons:
                for sec in season.sections:
                    if sec.id == task.section_id:
                        return season.id, sec.id
            return task.season_id, task.section_id

        # 否则按 season_id 或 season_name 查找合集，再按 section_title（默认「正片」）定位小节
        matched_season = None
        for season in seasons:
            if task.season_id is not None and season.id == task.season_id:
                matched_season = season
                break
            if task.season_name and season.title.strip() == task.season_name.strip():
                matched_season = season
                break

        if matched_season is None:
            target_desc = task.season_id or task.season_name
            raise BiliupCommandError(
                f"账号合集列表中未找到目标合集: {target_desc}",
                kind="not_found",
                exit_code=5,
            )

        for sec in matched_season.sections:
            if sec.title.strip() == task.section_title.strip():
                return matched_season.id, sec.id

        if len(matched_season.sections) == 1:
            return matched_season.id, matched_season.sections[0].id

        raise BiliupCommandError(
            f"合集《{matched_season.title}》中未找到小节《{task.section_title}》",
            kind="not_found",
            exit_code=5,
        )

    def _handle_single_task(
        self,
        task: SeasonTask,
        cookie,
        summary: SeasonWorkerSummary,
    ) -> None:
        try:
            status = self.biliup.get_video_status(cookie, task.bvid)
        except BiliupCommandError as exc:
            self.store.update_season_task(
                task.bvid,
                status="pending",
                last_error=f"查询稿件状态失败: {exc}",
                increment_retry=True,
            )
            summary.still_pending += 1
            logger.warning("查询稿件 %s 审核状态失败，下轮重试: %s", task.bvid, exc)
            return

        if not status.is_approved:
            if status.state in _REJECTED_STATES:
                reason = status.reject_reason or status.state_desc or f"state={status.state}"
                self.store.update_season_task(
                    task.bvid,
                    status="failed",
                    last_error=f"稿件未过审或被退回: {reason}",
                )
                summary.failed += 1
                msg = f"稿件 {task.bvid} 未过审（{reason}），已停止自动入合集"
                logger.warning(msg)
                summary.messages.append(msg)
            else:
                self.store.update_season_task(
                    task.bvid,
                    status="pending",
                    last_error=f"审核中（{status.state_desc or status.state}）",
                )
                summary.still_pending += 1
                logger.info(
                    "稿件 %s 仍在审核中（%s），继续等待入合集",
                    task.bvid,
                    status.state_desc or status.state,
                )
            return

        # 稿件已过审：解析小节并入合集
        try:
            season_id, section_id = self._resolve_target_section(task, cookie)
            self.biliup.add_to_season(cookie, section_id, task.bvid)
            summary.added += 1

            # 若配置为置顶排序，则查询小节内对应 episode_id 并执行置顶
            if task.sort_mode == "top":
                if season_id is None:
                    raise BiliupCommandError(
                        f"置顶排序缺少所属合集 ID（section_id={section_id}）",
                        kind="other",
                        exit_code=1,
                    )
                details = self.biliup.get_season_sections(cookie, season_id)
                episode_id = None
                for detail in details:
                    if detail.id != section_id:
                        continue
                    for ep in detail.episodes:
                        if (ep.bvid and ep.bvid == task.bvid) or (
                            status.aid > 0 and ep.aid == status.aid
                        ):
                            episode_id = ep.id
                            break
                if episode_id is None:
                    raise BiliupCommandError(
                        f"已加入小节 {section_id}，但未查到稿件 {task.bvid} 对应的 episode_id",
                        kind="not_found",
                        exit_code=5,
                    )
                self.biliup.sort_season_top(
                    cookie,
                    section_id,
                    episode_id,
                    season_id=season_id,
                )
                summary.sorted_top += 1

            self.store.update_season_task(
                task.bvid,
                status="done",
                season_id=season_id,
                section_id=section_id,
                last_error=None,
            )
            # 若原共享归档组以 season_name 或 season_id 暂存键，解析出 section_id 后自动迁键
            room = self.config.find_room(task.platform, task.alias)
            if room is not None and section_id:
                eff = self.config.resolve_room(room)
                if (
                    eff.archive_mode == "shared_season"
                    and eff.archive_key != f"section:{section_id}"
                ):
                    self.store.migrate_archive_key(
                        eff.archive_key,
                        f"section:{section_id}",
                        scope_type="section",
                        season_id=season_id,
                        section_id=section_id,
                        season_name=task.season_name,
                        section_title=task.section_title,
                    )
            msg = f"稿件 {task.bvid} 已加入小节 {section_id}（排序={task.sort_mode}）"
            logger.info(msg)
            summary.messages.append(msg)
        except BiliupCommandError as exc:
            self.store.update_season_task(
                task.bvid,
                status="pending",
                last_error=str(exc),
                increment_retry=True,
            )
            summary.still_pending += 1
            logger.warning("稿件 %s 入合集或排序失败，保留待重试: %s", task.bvid, exc)
