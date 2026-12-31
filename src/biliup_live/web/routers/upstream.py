"""上游内置 biliup CLI 代理与 bililive-go 只读探活代理路由。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from biliup_live.bililive_client import BililiveClient, BililiveUnavailableError
from biliup_live.biliup_client import BiliupCommandError
from biliup_live.web.context import UnsafePathError, WebContext
from biliup_live.web.schemas import BililiveTestRequest, RecommendTagsRequest

router = APIRouter(prefix="/api/v1", tags=["upstream"])


def _ctx(request: Request) -> WebContext:
    return request.app.state.ctx


# ------------------------------------------------------------------
# 内置 biliup CLI 联动代理
# ------------------------------------------------------------------


@router.get("/biliup/categories")
def get_categories(
    request: Request,
    cookie: str | None = Query(default=None),
) -> dict[str, object]:
    """拉取 B 站二级投稿分区树（含 10 分钟内存缓存）。"""
    ctx = _ctx(request)
    try:
        cookie_path = ctx.resolve_cookie_path(cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cookie_path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {cookie_path.name}")

    try:
        flat_items = ctx.get_cached_categories(cookie_path)
    except BiliupCommandError as exc:
        raise HTTPException(status_code=502, detail=f"拉取 B 站分区失败: {exc}") from exc

    grouped: dict[int, dict[str, object]] = {}
    for item in flat_items:
        pid = item.parent_id or item.id
        pname = item.parent_name or item.name
        if pid not in grouped:
            grouped[pid] = {"id": pid, "name": pname, "children": []}
        children = grouped[pid]["children"]
        assert isinstance(children, list)
        children.append(
            {
                "id": item.id,
                "name": item.name,
                "desc": item.desc,
                "parent_id": pid,
                "parent_name": pname,
            }
        )

    tree = list(grouped.values())
    return {
        "total": len(flat_items),
        "tree": tree,
        "items": [
            {
                "id": it.id,
                "name": it.name,
                "desc": it.desc,
                "parent_id": it.parent_id,
                "parent_name": it.parent_name,
            }
            for it in flat_items
        ],
    }


@router.post("/biliup/recommend-tags")
def recommend_tags(payload: RecommendTagsRequest, request: Request) -> dict[str, object]:
    """按稿件标题与分区拉取 B 站推荐标签。"""
    ctx = _ctx(request)
    try:
        cookie_path = ctx.resolve_cookie_path(payload.cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cookie_path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {cookie_path.name}")

    try:
        tags = ctx.get_biliup_client().recommend_tags(
            cookie_path,
            title=payload.title,
            tid=payload.tid,
        )
    except BiliupCommandError as exc:
        raise HTTPException(status_code=502, detail=f"获取推荐标签失败: {exc}") from exc
    return {"tags": tags}


@router.get("/biliup/seasons")
def list_biliup_seasons(
    request: Request,
    cookie: str | None = Query(default=None),
) -> list[dict[str, object]]:
    """拉取指定账号名下全部合集及小节摘要。"""
    ctx = _ctx(request)
    try:
        cookie_path = ctx.resolve_cookie_path(cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cookie_path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {cookie_path.name}")

    try:
        seasons = ctx.get_biliup_client().list_seasons(cookie_path)
    except BiliupCommandError as exc:
        raise HTTPException(status_code=502, detail=f"拉取合集列表失败: {exc}") from exc

    return [
        {
            "id": s.id,
            "title": s.title,
            "sections": [
                {"id": sec.id, "title": sec.title, "season_id": sec.season_id or s.id}
                for sec in s.sections
            ],
        }
        for s in seasons
    ]


@router.get("/biliup/seasons/{season_id}/sections")
def get_biliup_season_sections(
    season_id: int,
    request: Request,
    cookie: str | None = Query(default=None),
) -> list[dict[str, object]]:
    """拉取合集下全部小节及已收录稿件列表，供一键接管存量稿件。"""
    ctx = _ctx(request)
    try:
        cookie_path = ctx.resolve_cookie_path(cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cookie_path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {cookie_path.name}")

    try:
        details = ctx.get_biliup_client().get_season_sections(cookie_path, season_id)
    except BiliupCommandError as exc:
        raise HTTPException(status_code=502, detail=f"拉取合集小节详情失败: {exc}") from exc

    return [
        {
            "id": d.id,
            "title": d.title,
            "season_id": d.season_id or season_id,
            "episodes": [
                {"id": ep.id, "aid": ep.aid, "bvid": ep.bvid, "title": ep.title}
                for ep in d.episodes
            ],
        }
        for d in details
    ]


@router.get("/biliup/videos")
def list_biliup_videos(
    request: Request,
    cookie: str | None = Query(default=None),
    status_filter: Literal["all", "pubed", "is_pubing", "not_pubed"] = Query(
        default="all", alias="status"
    ),
    from_page: int = Query(default=1, ge=1),
    max_pages: int = Query(default=2, ge=1, le=5),
) -> dict[str, object]:
    """拉取指定账号近期稿件列表（用于无合集或私密房间认领活跃稿件）。"""
    ctx = _ctx(request)
    try:
        cookie_path = ctx.resolve_cookie_path(cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cookie_path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {cookie_path.name}")

    try:
        page = ctx.get_biliup_client().list_videos(
            cookie_path,
            status_filter=status_filter,
            from_page=from_page,
            max_pages=max_pages,
        )
    except BiliupCommandError as exc:
        raise HTTPException(status_code=502, detail=f"拉取近期稿件失败: {exc}") from exc

    return {
        "total": page.total,
        "total_pages": page.total_pages,
        "archives": [
            {
                "aid": a.aid,
                "bvid": a.bvid,
                "title": a.title,
                "cover": a.cover,
                "state": a.state,
                "state_desc": a.state_desc,
                "ctime": a.ctime,
                "ptime": a.ptime,
            }
            for a in page.archives
        ],
    }


@router.get("/biliup/video-status")
def get_biliup_video_status(
    request: Request,
    bvid: str = Query(min_length=4),
    cookie: str | None = Query(default=None),
) -> dict[str, object]:
    """查询单条稿件实时分 P 数与审核状态。"""
    ctx = _ctx(request)
    try:
        cookie_path = ctx.resolve_cookie_path(cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cookie_path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {cookie_path.name}")

    try:
        st = ctx.get_biliup_client().get_video_status(cookie_path, bvid.strip())
    except BiliupCommandError as exc:
        raise HTTPException(status_code=502, detail=f"查询稿件状态失败: {exc}") from exc

    return {
        "bvid": st.bvid,
        "aid": st.aid,
        "title": st.title,
        "state": st.state,
        "state_desc": st.state_desc,
        "videos_count": st.videos_count,
        "is_approved": st.is_approved,
        "reject_reason": st.reject_reason,
    }


# ------------------------------------------------------------------
# bililive-go 只读探活与房间发现代理
# ------------------------------------------------------------------


@router.get("/bililive/status")
def get_bililive_status(request: Request) -> dict[str, object]:
    """查询当前配置的 bililive-go 连通性、版本、录制数与后处理队列摘要。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    client = ctx.get_bililive_client(cfg)
    if client is None:
        return {
            "configured": False,
            "reachable": False,
            "base_url": "",
            "message": "未配置 bililive-go 接口地址",
        }
    try:
        info = client.get_info()
        stats = client.get_pipeline_stats()
        lives = client.get_lives()
        recording_count = sum(1 for r in lives if r.is_busy_recording)
        return {
            "configured": True,
            "reachable": True,
            "base_url": cfg.bililive.base_url,
            "app_name": info.app_name,
            "app_version": info.app_version,
            "git_hash": info.git_hash,
            "total_rooms": len(lives),
            "recording_rooms": recording_count,
            "pipeline_running": stats.running_count,
            "pipeline_pending": stats.pending_count,
            "pipeline_failed": stats.failed_count,
        }
    except BililiveUnavailableError as exc:
        return {
            "configured": True,
            "reachable": False,
            "base_url": cfg.bililive.base_url,
            "message": str(exc),
        }


@router.get("/bililive/lives")
def list_bililive_lives(request: Request) -> list[dict[str, object]]:
    """拉取 bililive-go 全部直播间并标注白名单纳管状态。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    client = ctx.get_bililive_client(cfg)
    if client is None:
        raise HTTPException(status_code=400, detail="未配置 bililive-go 接口地址")
    try:
        lives = client.get_lives()
    except BililiveUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    managed = {r.room_key for r in cfg.rooms}
    return [
        {
            "live_id": room.live_id,
            "platform": room.platform_cn_name,
            "host_name": room.host_name,
            "nick_name": room.nick_name,
            "effective_alias": room.effective_alias,
            "listening": room.listening,
            "recording": room.recording,
            "is_busy_recording": room.is_busy_recording,
            "already_managed": (room.platform_cn_name, room.effective_alias) in managed,
        }
        for room in lives
        if room.platform_cn_name and room.effective_alias
    ]


@router.post("/bililive/test")
def test_bililive_connection(payload: BililiveTestRequest) -> dict[str, object]:
    """测试前端表单中填写的 bililive-go 地址连通性。"""
    url = payload.base_url.strip().rstrip("/")
    if not (url.startswith("http://") or url.startswith("https://")):
        raise HTTPException(status_code=422, detail="接口地址必须以 http:// 或 https:// 开头")
    client = BililiveClient(url, timeout_seconds=payload.timeout_seconds)
    try:
        info = client.get_info()
        stats = client.get_pipeline_stats()
        return {
            "reachable": True,
            "app_name": info.app_name,
            "app_version": info.app_version,
            "pipeline_running": stats.running_count,
            "pipeline_pending": stats.pending_count,
        }
    except BililiveUnavailableError as exc:
        return {"reachable": False, "message": str(exc)}
