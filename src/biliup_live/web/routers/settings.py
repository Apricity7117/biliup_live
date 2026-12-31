"""全局配置、导入导出备份、账号凭证与封面图管理路由。"""

from __future__ import annotations

import contextlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse

from biliup_live.biliup_client import BiliupCommandError
from biliup_live.config_store import AppRuntimeSettings
from biliup_live.web.context import (
    MAX_COOKIE_UPLOAD_BYTES,
    MAX_COVER_UPLOAD_BYTES,
    SAFE_COOKIE_FILENAME_RE,
    SAFE_COVER_FILENAME_RE,
    UnsafePathError,
    WebContext,
    ensure_safe_child_path,
)
from biliup_live.web.schemas import (
    CookieAccountInfo,
    CookieActionRequest,
    CoverItem,
    GlobalSettingsResponse,
    GlobalSettingsUpdateRequest,
    ImportBackupRequest,
    ReadonlyAppPaths,
)

router = APIRouter(prefix="/api/v1", tags=["settings"])


def _ctx(request: Request) -> WebContext:
    return request.app.state.ctx


def _build_settings_response(ctx: WebContext) -> GlobalSettingsResponse:
    cfg = ctx.get_config()
    return GlobalSettingsResponse(
        app_runtime=AppRuntimeSettings(
            scan_interval_seconds=cfg.app.scan_interval_seconds,
            file_stable_seconds=cfg.app.file_stable_seconds,
        ),
        bililive=cfg.bililive,
        upload=cfg.upload,
        season=cfg.season,
        readonly_paths=ReadonlyAppPaths(
            recordings_root=str(cfg.app.recordings_root),
            db_path=str(cfg.app.db_path),
            log_dir=str(cfg.app.log_dir),
            compatibility_path=str(cfg.app.compatibility_path),
            biliup_bin=cfg.app.biliup_bin,
            ffmpeg_bin=cfg.app.ffmpeg_bin,
            cookies_dir=str(cfg.effective_cookies_dir),
            covers_dir=str(cfg.web.covers_dir),
        ),
    )


def _mtime_iso(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat(timespec="seconds")


@router.get("/settings", response_model=GlobalSettingsResponse)
def get_settings(request: Request) -> GlobalSettingsResponse:
    """获取当前热生效全局业务配置与只读路径摘要。"""
    return _build_settings_response(_ctx(request))


@router.put("/settings", response_model=GlobalSettingsResponse)
def update_settings(
    payload: GlobalSettingsUpdateRequest,
    request: Request,
) -> GlobalSettingsResponse:
    """校验并保存全局动态配置，立即热生效。"""
    ctx = _ctx(request)
    try:
        ctx.config_store.update_global_settings(
            app_runtime=payload.app_runtime,
            bililive=payload.bililive,
            upload=payload.upload,
            season=payload.season,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _build_settings_response(ctx)


@router.get("/settings/export")
def export_settings(
    request: Request,
    fmt: Literal["json", "toml"] = Query(default="json", alias="format"),
) -> PlainTextResponse:
    """导出脱敏业务配置备份（JSON 或 TOML）。"""
    content = _ctx(request).config_store.export_backup(fmt)
    media = "application/json" if fmt == "json" else "application/toml"
    filename = f"biliup-live-backup.{fmt}"
    return PlainTextResponse(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/settings/import", response_model=GlobalSettingsResponse)
def import_settings(payload: ImportBackupRequest, request: Request) -> GlobalSettingsResponse:
    """校验并导入业务配置备份。"""
    ctx = _ctx(request)
    try:
        ctx.config_store.import_backup(payload.content, payload.format)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"导入配置校验失败: {exc}") from exc
    return _build_settings_response(ctx)


@router.get("/cookies", response_model=list[CookieAccountInfo])
def list_cookies(
    request: Request,
    check: Literal["none", "offline", "online"] = Query(default="none"),
) -> list[CookieAccountInfo]:
    """枚举凭证目录及已引用凭证文件的脱敏信息（绝不泄露 Cookie 密钥）。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    cookies_dir = cfg.effective_cookies_dir.expanduser().resolve()
    default_resolved = cfg.upload.default_cookie.expanduser().resolve()

    usage_map: dict[Path, list[str]] = {}
    for room in cfg.rooms:
        eff = cfg.resolve_room(room)
        r_path = eff.cookie.expanduser().resolve()
        usage_map.setdefault(r_path, []).append(f"{room.platform}/{room.alias}")

    discovered: dict[Path, Path] = {}
    if cookies_dir.is_dir():
        for entry in sorted(cookies_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_file() and SAFE_COOKIE_FILENAME_RE.match(entry.name):
                discovered[entry.resolve()] = entry.resolve()

    # 若默认凭证或房间凭证在目录外但确实存在，也展示供状态核查
    for ref_path in [default_resolved, *usage_map.keys()]:
        if ref_path.is_file() and ref_path not in discovered:
            discovered[ref_path] = ref_path

    biliup = ctx.get_biliup_client(cfg) if check != "none" else None
    result: list[CookieAccountInfo] = []
    for path in sorted(discovered.values(), key=lambda p: (p != default_resolved, p.name.lower())):
        stat = path.stat()
        info = CookieAccountInfo(
            filename=path.name,
            path=str(path),
            size_bytes=stat.st_size,
            modified_at=_mtime_iso(path),
            is_default=(path == default_resolved),
            used_by_rooms=usage_map.get(path, []),
        )
        if biliup is not None:
            info.auth_checked = True
            try:
                auth = biliup.get_auth_status(path, offline=(check == "offline"))
                info.logged_in = auth.logged_in
                info.status = auth.status
                info.uid = auth.uid
                info.nickname = auth.nickname
                info.level = auth.level
                info.online_verified = auth.online_verified
                info.expires_at = auth.expires_at
                info.verify_note = auth.verify_note
            except BiliupCommandError as exc:
                info.status = "invalid"
                info.logged_in = False
                info.error = str(exc)
        result.append(info)
    return result


@router.post("/cookies/upload", response_model=CookieAccountInfo)
async def upload_cookie(
    request: Request,
    file: UploadFile = File(...),
) -> CookieAccountInfo:
    """安全上传 B 站账号凭证 JSON 文件（防路径穿越、严格结构校验、0600 权限）。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    cookies_dir = cfg.effective_cookies_dir.expanduser().resolve()
    cookies_dir.mkdir(parents=True, exist_ok=True)

    raw_name = (file.filename or "").strip()
    try:
        target_path = ensure_safe_child_path(cookies_dir, raw_name, SAFE_COOKIE_FILENAME_RE)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    content = await file.read(MAX_COOKIE_UPLOAD_BYTES + 1)
    if len(content) > MAX_COOKIE_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="凭证文件体积超过 256 KB 上限")

    try:
        parsed = json.loads(content.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=422, detail=f"凭证文件必须是合法 UTF-8 JSON: {exc}"
        ) from exc

    if not isinstance(parsed, dict):
        raise HTTPException(status_code=422, detail="凭证 JSON 根节点必须为对象")

    target_path.write_bytes(content)
    with contextlib.suppress(OSError):
        os.chmod(target_path, 0o600)

    stat = target_path.stat()
    info = CookieAccountInfo(
        filename=target_path.name,
        path=str(target_path),
        size_bytes=stat.st_size,
        modified_at=_mtime_iso(target_path),
        is_default=(target_path == cfg.upload.default_cookie.expanduser().resolve()),
    )
    # 上传后自动做一次离线校验返回脱敏摘要（不影响上传成功）
    try:
        auth = ctx.get_biliup_client(cfg).get_auth_status(target_path, offline=True)
        info.auth_checked = True
        info.logged_in = auth.logged_in
        info.status = auth.status
        info.uid = auth.uid
        info.nickname = auth.nickname
        info.level = auth.level
        info.online_verified = auth.online_verified
        info.expires_at = auth.expires_at
        info.verify_note = auth.verify_note
    except BiliupCommandError as exc:
        info.verify_note = f"离线校验提示: {exc}"
    return info


@router.post("/cookies/status", response_model=CookieAccountInfo)
def check_cookie_status(payload: CookieActionRequest, request: Request) -> CookieAccountInfo:
    """检查单个凭证的在线或离线登录状态（严格脱敏）。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    try:
        path = ctx.resolve_cookie_path(payload.cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {path.name}")

    stat = path.stat()
    info = CookieAccountInfo(
        filename=path.name,
        path=str(path),
        size_bytes=stat.st_size,
        modified_at=_mtime_iso(path),
        is_default=(path == cfg.upload.default_cookie.expanduser().resolve()),
        auth_checked=True,
    )
    try:
        auth = ctx.get_biliup_client(cfg).get_auth_status(path, offline=payload.offline)
        info.logged_in = auth.logged_in
        info.status = auth.status
        info.uid = auth.uid
        info.nickname = auth.nickname
        info.level = auth.level
        info.online_verified = auth.online_verified
        info.expires_at = auth.expires_at
        info.verify_note = auth.verify_note
    except BiliupCommandError as exc:
        info.logged_in = False
        info.status = "invalid"
        info.error = str(exc)
    return info


@router.post("/cookies/refresh")
def refresh_cookie(payload: CookieActionRequest, request: Request) -> dict[str, object]:
    """调用内置 biliup auth refresh 原地刷新凭证登录态。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    try:
        path = ctx.resolve_cookie_path(payload.cookie)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"凭证文件不存在: {path.name}")

    try:
        refreshed = ctx.get_biliup_client(cfg).refresh_auth(path)
    except BiliupCommandError as exc:
        raise HTTPException(status_code=502, detail=f"刷新凭证失败: {exc}") from exc
    return {"ok": True, "filename": path.name, "path": str(path), "result": refreshed}


@router.get("/covers", response_model=list[CoverItem])
def list_covers(request: Request) -> list[CoverItem]:
    """列出本地已上传封面图。"""
    cfg = _ctx(request).get_config()
    covers_dir = cfg.web.covers_dir.expanduser().resolve()
    if not covers_dir.is_dir():
        return []
    items: list[CoverItem] = []
    for entry in sorted(covers_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if entry.is_file() and SAFE_COVER_FILENAME_RE.match(entry.name):
            items.append(
                CoverItem(
                    filename=entry.name,
                    path=str(entry.resolve()),
                    preview_url=f"/api/v1/covers/file/{entry.name}",
                    size_bytes=entry.stat().st_size,
                    modified_at=_mtime_iso(entry),
                )
            )
    return items


@router.post("/covers/upload", response_model=CoverItem)
async def upload_cover(
    request: Request,
    file: UploadFile = File(...),
) -> CoverItem:
    """上传投稿封面图片（仅允许 jpg/jpeg/png/webp 且 ≤ 10 MB）。"""
    cfg = _ctx(request).get_config()
    covers_dir = cfg.web.covers_dir.expanduser().resolve()
    covers_dir.mkdir(parents=True, exist_ok=True)

    raw_name = (file.filename or "").strip()
    try:
        target_path = ensure_safe_child_path(covers_dir, raw_name, SAFE_COVER_FILENAME_RE)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    content = await file.read(MAX_COVER_UPLOAD_BYTES + 1)
    if len(content) > MAX_COVER_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="封面图片超过 10 MB 限制")
    if not content:
        raise HTTPException(status_code=422, detail="封面文件内容为空")

    target_path.write_bytes(content)
    return CoverItem(
        filename=target_path.name,
        path=str(target_path),
        preview_url=f"/api/v1/covers/file/{target_path.name}",
        size_bytes=target_path.stat().st_size,
        modified_at=_mtime_iso(target_path),
    )


@router.get("/covers/file/{filename}")
def get_cover_file(filename: str, request: Request) -> FileResponse:
    """安全返回封面图片用于前端预览。"""
    cfg = _ctx(request).get_config()
    covers_dir = cfg.web.covers_dir.expanduser().resolve()
    try:
        target_path = ensure_safe_child_path(covers_dir, filename, SAFE_COVER_FILENAME_RE)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target_path.is_file():
        raise HTTPException(status_code=404, detail="封面文件不存在")
    return FileResponse(target_path)
