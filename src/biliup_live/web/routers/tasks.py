"""文件上传任务队列与异步合集任务队列管理路由。"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request

from biliup_live.runtime import SyncAlreadyRunningError
from biliup_live.web.context import WebContext
from biliup_live.web.schemas import RetryFailedFilesRequest

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


def _ctx(request: Request) -> WebContext:
    return request.app.state.ctx


@router.get("/files")
def list_file_tasks(
    request: Request,
    status: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    alias: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[dict[str, object]]:
    """按条件查询文件上传任务队列。"""
    tasks = _ctx(request).store.list_file_tasks(
        status=status or None,
        platform=platform or None,
        alias=alias or None,
        limit=limit,
    )
    items: list[dict[str, object]] = []
    for t in tasks:
        row = asdict(t)
        row["file_name"] = Path(t.file_path).name
        items.append(row)
    return items


@router.post("/files/retry-failed")
def retry_failed_files(
    payload: RetryFailedFilesRequest,
    request: Request,
) -> dict[str, object]:
    """将失败的文件任务重置为待处理（支持单条、按房间或全量）。"""
    count = _ctx(request).store.reset_failed_tasks(
        platform=payload.platform or None,
        alias=payload.alias or None,
        task_id=payload.task_id,
    )
    return {"reset_count": count}


@router.get("/seasons")
def list_season_tasks(
    request: Request,
    status: str | None = Query(default=None),
) -> list[dict[str, object]]:
    """查询异步合集入队任务列表。"""
    tasks = _ctx(request).store.list_season_tasks(status=status or None)
    return [asdict(t) for t in tasks]


@router.post("/seasons/check")
def trigger_season_check(request: Request) -> dict[str, object]:
    """以单飞互斥方式立即检查所有待入合集稿件的审核状态。"""
    ctx = _ctx(request)
    try:
        summary = ctx.controller.trigger_season_check(force=True)
    except SyncAlreadyRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "checked": summary.checked,
        "added": summary.added,
        "sorted_top": summary.sorted_top,
        "still_pending": summary.still_pending,
        "failed": summary.failed,
        "messages": summary.messages,
    }


@router.post("/seasons/{bvid}/retry")
def retry_season_task(bvid: str, request: Request) -> dict[str, object]:
    """将失败的合集任务重置为 pending 待重检。"""
    updated = _ctx(request).store.reset_season_task(bvid.strip())
    if updated is None:
        raise HTTPException(status_code=404, detail=f"未找到合集任务: {bvid}")
    return asdict(updated)
