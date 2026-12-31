"""活跃稿件归档组查询、一键接管、线上分 P 校准与重置路由。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from biliup_live.biliup_client import BiliupCommandError
from biliup_live.web.context import UnsafePathError, WebContext
from biliup_live.web.schemas import (
    ArchiveCalibrateRequest,
    ArchiveResetRequest,
    ArchiveTakeoverRequest,
    ArchiveTargetView,
)

router = APIRouter(prefix="/api/v1/archives", tags=["archives"])


def _ctx(request: Request) -> WebContext:
    return request.app.state.ctx


def _build_archive_views(ctx: WebContext) -> list[ArchiveTargetView]:
    cfg = ctx.get_config()
    stored = {t.archive_key: t for t in ctx.store.list_archive_targets()}
    views: dict[str, ArchiveTargetView] = {}

    for room in cfg.rooms:
        eff = cfg.resolve_room(room)
        key = eff.archive_key
        if key not in views:
            t = stored.get(key)
            views[key] = ArchiveTargetView(
                archive_key=key,
                scope_type=eff.archive_scope_type,
                platform=eff.platform if eff.archive_scope_type == "room" else None,
                alias=eff.alias if eff.archive_scope_type == "room" else None,
                season_id=t.season_id if t and t.season_id else eff.season_id,
                section_id=t.section_id if t and t.section_id else eff.section_id,
                season_name=t.season_name if t and t.season_name else eff.season_name,
                section_title=t.section_title if t and t.section_title else eff.section_title,
                active_bvid=t.active_bvid if t else None,
                part_count=t.part_count if t else 0,
                max_parts_per_video=eff.max_parts_per_video,
                last_synced_at=t.last_synced_at if t else None,
                updated_at=t.updated_at if t else None,
                member_rooms=[f"{room.platform}/{room.alias}"],
                cookie=str(eff.cookie),
            )
        else:
            views[key].member_rooms.append(f"{room.platform}/{room.alias}")
            views[key].max_parts_per_video = min(
                views[key].max_parts_per_video, eff.max_parts_per_video
            )

    # 补充仅存在于数据库中但当前未绑定到任何活跃房间的存量归档记录
    for key, t in stored.items():
        if key not in views:
            views[key] = ArchiveTargetView(
                archive_key=key,
                scope_type=t.scope_type,
                platform=t.platform,
                alias=t.alias,
                season_id=t.season_id,
                section_id=t.section_id,
                season_name=t.season_name,
                section_title=t.section_title,
                active_bvid=t.active_bvid,
                part_count=t.part_count,
                max_parts_per_video=cfg.upload.max_parts_per_video,
                last_synced_at=t.last_synced_at,
                updated_at=t.updated_at,
                member_rooms=[],
                cookie=str(cfg.upload.default_cookie),
            )

    return sorted(views.values(), key=lambda v: (v.scope_type == "room", v.archive_key))


@router.get("", response_model=list[ArchiveTargetView])
def list_archives(request: Request) -> list[ArchiveTargetView]:
    """列出全部活跃稿件归档组及其成员房间与分 P 进度。"""
    return _build_archive_views(_ctx(request))


@router.post("/takeover", response_model=ArchiveTargetView)
def takeover_archive(payload: ArchiveTakeoverRequest, request: Request) -> ArchiveTargetView:
    """接管线上已有稿件（未显式指定分 P 数时自动查询线上实时分 P 数）。"""
    ctx = _ctx(request)
    views = {v.archive_key: v for v in _build_archive_views(ctx)}
    existing_view = views.get(payload.archive_key)

    cookie_raw = payload.cookie or (existing_view.cookie if existing_view else None)
    try:
        cookie_path = ctx.resolve_cookie_path(cookie_raw)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    bvid = payload.bvid.strip()
    if payload.part_count is None:
        try:
            status = ctx.get_biliup_client().get_video_status(cookie_path, bvid)
            part_count = max(0, status.videos_count)
        except BiliupCommandError as exc:
            raise HTTPException(status_code=502, detail=f"查询线上稿件 {bvid} 失败: {exc}") from exc
    else:
        part_count = payload.part_count

    scope_type = payload.scope_type or (
        existing_view.scope_type
        if existing_view
        else ("section" if payload.archive_key.startswith("section:") else "room")
    )
    saved = ctx.store.upsert_archive_target(
        payload.archive_key,
        bvid,
        part_count,
        scope_type=scope_type,
        platform=payload.platform or (existing_view.platform if existing_view else None),
        alias=payload.alias or (existing_view.alias if existing_view else None),
        season_id=payload.season_id or (existing_view.season_id if existing_view else None),
        section_id=payload.section_id or (existing_view.section_id if existing_view else None),
        season_name=payload.season_name or (existing_view.season_name if existing_view else None),
        section_title=(
            payload.section_title or (existing_view.section_title if existing_view else None)
        ),
        mark_synced=True,
    )
    updated_views = {v.archive_key: v for v in _build_archive_views(ctx)}
    return updated_views[saved.archive_key]


@router.post("/calibrate")
def calibrate_archives(
    payload: ArchiveCalibrateRequest,
    request: Request,
) -> dict[str, object]:
    """调用 biliup video status 核对线上实时分 P 数并回写 SQLite。"""
    ctx = _ctx(request)
    views = _build_archive_views(ctx)
    client = ctx.get_biliup_client()

    targets = [
        v
        for v in views
        if v.active_bvid and (payload.archive_key is None or v.archive_key == payload.archive_key)
    ]
    updated: list[dict[str, object]] = []
    errors: list[dict[str, str]] = []

    for item in targets:
        assert item.active_bvid is not None
        try:
            cookie_path = ctx.resolve_cookie_path(item.cookie)
            status = client.get_video_status(cookie_path, item.active_bvid)
            ctx.store.upsert_archive_target(
                item.archive_key,
                item.active_bvid,
                max(0, status.videos_count),
                scope_type=item.scope_type,
                platform=item.platform,
                alias=item.alias,
                season_id=item.season_id,
                section_id=item.section_id,
                season_name=item.season_name,
                section_title=item.section_title,
                mark_synced=True,
            )
            updated.append(
                {
                    "archive_key": item.archive_key,
                    "bvid": item.active_bvid,
                    "old_parts": item.part_count,
                    "new_parts": status.videos_count,
                    "state_desc": status.state_desc,
                }
            )
        except (BiliupCommandError, UnsafePathError) as exc:
            errors.append({"archive_key": item.archive_key, "error": str(exc)})

    return {"updated": updated, "errors": errors}


@router.post("/reset")
def reset_archive(payload: ArchiveResetRequest, request: Request) -> dict[str, object]:
    """清空指定归档键的活跃稿件锚点（下个视频将新开稿件）。"""
    ctx = _ctx(request)
    ok = ctx.store.reset_archive_target(payload.archive_key)
    if not ok:
        # 尚未落库的归档键直接视为已重置状态
        return {"reset": True, "archive_key": payload.archive_key, "existed": False}
    return {"reset": True, "archive_key": payload.archive_key, "existed": True}
