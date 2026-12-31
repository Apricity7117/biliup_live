"""白名单房间 CRUD 与从 bililive-go 批量导入路由。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from biliup_live.config import EffectiveRoomSettings, RoomConfig
from biliup_live.web.context import WebContext
from biliup_live.web.schemas import (
    ArchiveTargetView,
    BililiveImportRequest,
    RoomDetailView,
    RoomEffectiveSummary,
)

router = APIRouter(prefix="/api/v1/rooms", tags=["rooms"])


def _ctx(request: Request) -> WebContext:
    return request.app.state.ctx


def _to_effective_summary(eff: EffectiveRoomSettings) -> RoomEffectiveSummary:
    return RoomEffectiveSummary(
        display_name=eff.display_name,
        title_template=eff.title_template,
        cookie=str(eff.cookie),
        cover=str(eff.cover) if eff.cover is not None else None,
        tid=eff.tid,
        tid_v2=eff.tid_v2,
        copyright=eff.copyright,
        tags=list(eff.tags),
        source=eff.source,
        desc=eff.desc,
        dynamic=eff.dynamic,
        dtime_seconds=eff.dtime_seconds,
        no_reprint=eff.no_reprint,
        dolby=eff.dolby,
        lossless_music=eff.lossless_music,
        charging_pay=eff.charging_pay,
        up_selection_reply=eff.up_selection_reply,
        up_close_reply=eff.up_close_reply,
        up_close_danmu=eff.up_close_danmu,
        is_only_self=eff.is_only_self,
        max_parts_per_video=eff.max_parts_per_video,
        submit=eff.submit,
        archive_mode=eff.archive_mode,
        archive_scope_type=eff.archive_scope_type,
        archive_key=eff.archive_key,
        has_season_target=eff.has_season_target,
        season_id=eff.season_id,
        section_id=eff.section_id,
        season_name=eff.season_name,
        section_title=eff.section_title,
        sort_mode=eff.sort_mode,
    )


def build_room_details(ctx: WebContext) -> list[RoomDetailView]:
    """构建含生效配置与对应活跃稿件状态的完整房间列表。"""
    cfg = ctx.get_config()
    targets = {t.archive_key: t for t in ctx.store.list_archive_targets()}

    members_by_key: dict[str, list[str]] = {}
    for room in cfg.rooms:
        eff = cfg.resolve_room(room)
        members_by_key.setdefault(eff.archive_key, []).append(f"{room.platform}/{room.alias}")

    result: list[RoomDetailView] = []
    for room in cfg.rooms:
        eff = cfg.resolve_room(room)
        target = targets.get(eff.archive_key)
        archive_view = ArchiveTargetView(
            archive_key=eff.archive_key,
            scope_type=eff.archive_scope_type,
            platform=eff.platform if eff.archive_scope_type == "room" else None,
            alias=eff.alias if eff.archive_scope_type == "room" else None,
            season_id=target.season_id if target and target.season_id else eff.season_id,
            section_id=target.section_id if target and target.section_id else eff.section_id,
            season_name=target.season_name if target and target.season_name else eff.season_name,
            section_title=(
                target.section_title if target and target.section_title else eff.section_title
            ),
            active_bvid=target.active_bvid if target else None,
            part_count=target.part_count if target else 0,
            max_parts_per_video=eff.max_parts_per_video,
            last_synced_at=target.last_synced_at if target else None,
            updated_at=target.updated_at if target else None,
            member_rooms=members_by_key.get(eff.archive_key, []),
            cookie=str(eff.cookie),
        )
        result.append(
            RoomDetailView(
                config=room,
                effective=_to_effective_summary(eff),
                archive=archive_view,
            )
        )
    return result


@router.get("", response_model=list[RoomDetailView])
def list_rooms(request: Request) -> list[RoomDetailView]:
    """列出全部白名单房间及其生效参数和活跃稿件进度。"""
    return build_room_details(_ctx(request))


@router.post("", response_model=RoomDetailView)
def create_room(room: RoomConfig, request: Request) -> RoomDetailView:
    """新增白名单房间。"""
    ctx = _ctx(request)
    if ctx.get_config().find_room(room.platform, room.alias) is not None:
        raise HTTPException(
            status_code=409,
            detail=f"白名单房间已存在: {room.platform}/{room.alias}",
        )
    try:
        ctx.config_store.upsert_room(room, strict_private_season=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    details = build_room_details(ctx)
    matched = next(d for d in details if d.config.room_key == room.room_key)
    return matched


@router.put("/{platform}/{alias}", response_model=RoomDetailView)
def update_room(
    platform: str,
    alias: str,
    room: RoomConfig,
    request: Request,
) -> RoomDetailView:
    """更新指定白名单房间配置（支持重命名时保持原子切换）。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    if cfg.find_room(platform, alias) is None:
        raise HTTPException(status_code=404, detail=f"白名单房间不存在: {platform}/{alias}")

    if room.room_key != (platform.strip(), alias.strip()):
        # 处理平台或别名变更：替换集合后整体校验并保存
        if cfg.find_room(room.platform, room.alias) is not None:
            raise HTTPException(
                status_code=409,
                detail=f"目标白名单房间已存在: {room.platform}/{room.alias}",
            )
        next_rooms = [
            room if r.room_key == (platform.strip(), alias.strip()) else r for r in cfg.rooms
        ]
        try:
            ctx.config_store.replace_rooms(next_rooms, strict_private_season=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        try:
            ctx.config_store.upsert_room(room, strict_private_season=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    details = build_room_details(ctx)
    matched = next(d for d in details if d.config.room_key == room.room_key)
    return matched


@router.delete("/{platform}/{alias}")
def delete_room(platform: str, alias: str, request: Request) -> dict[str, object]:
    """从白名单中删除指定房间（不删除历史任务记录）。"""
    deleted = _ctx(request).config_store.delete_room(platform, alias)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"白名单房间不存在: {platform}/{alias}")
    return {"deleted": True, "platform": platform, "alias": alias}


@router.post("/import-bililive")
def import_from_bililive(
    payload: BililiveImportRequest,
    request: Request,
) -> dict[str, object]:
    """批量将 bililive-go 直播间导入白名单（已存在项自动跳过）。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    existing_keys = {r.room_key for r in cfg.rooms}

    added: list[str] = []
    skipped: list[str] = []
    next_rooms = [r.model_copy(deep=True) for r in cfg.rooms]

    for item in payload.items:
        room = RoomConfig(
            platform=item.platform,
            alias=item.alias,
            display_name=item.display_name or item.alias,
            enabled=True,
        )
        if room.room_key in existing_keys:
            skipped.append(f"{room.platform}/{room.alias}")
            continue
        existing_keys.add(room.room_key)
        next_rooms.append(room)
        added.append(f"{room.platform}/{room.alias}")

    if added:
        try:
            ctx.config_store.replace_rooms(next_rooms, strict_private_season=False)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"added": added, "skipped": skipped, "total_rooms": len(next_rooms)}
