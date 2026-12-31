"""健康检查、口令鉴权、运行调度控制、演练同步、环境自检与日志查询路由。"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response

from biliup_live import __version__
from biliup_live.cli import run_doctor_checks
from biliup_live.runtime import SyncAlreadyRunningError, summarize_sync_result
from biliup_live.web.auth import (
    SESSION_COOKIE_NAME,
    compute_session_digest,
    is_request_authenticated,
    verify_token_value,
)
from biliup_live.web.context import WebContext
from biliup_live.web.schemas import (
    AuthLoginRequest,
    AuthStatusResponse,
    DryRunRequest,
    DryRunResponse,
    SyncActionItem,
    SyncTriggerRequest,
)

router = APIRouter(prefix="/api/v1", tags=["system"])


def _ctx(request: Request) -> WebContext:
    return request.app.state.ctx


@router.get("/health")
def health(request: Request) -> dict[str, object]:
    """免鉴权健康检查探针，供容器与运维监控使用。"""
    ctx = _ctx(request)
    snap = ctx.controller.get_snapshot()
    return {
        "status": "ok",
        "version": __version__,
        "daemon_running": snap.daemon_running,
        "paused": snap.paused,
        "is_busy": snap.is_busy,
        "current_stage": snap.current_stage,
    }


@router.get("/auth/status", response_model=AuthStatusResponse)
def auth_status(request: Request) -> AuthStatusResponse:
    """查询 Web 运维台是否启用了访问口令及当前会话认证状态。"""
    token = _ctx(request).web_token
    return AuthStatusResponse(
        token_enabled=bool(token),
        authenticated=is_request_authenticated(request, token),
    )


@router.post("/auth/login", response_model=AuthStatusResponse)
def auth_login(
    payload: AuthLoginRequest,
    request: Request,
    response: Response,
) -> AuthStatusResponse:
    """校验访问口令并下发 HttpOnly 会话 Cookie。"""
    token = _ctx(request).web_token
    if not token:
        return AuthStatusResponse(token_enabled=False, authenticated=True)
    if not verify_token_value(token, payload.token):
        raise HTTPException(status_code=401, detail="访问口令不正确")

    digest = compute_session_digest(token)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=digest,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=7 * 24 * 3600,
    )
    return AuthStatusResponse(token_enabled=True, authenticated=True)


@router.post("/auth/logout", response_model=AuthStatusResponse)
def auth_logout(request: Request, response: Response) -> AuthStatusResponse:
    """清除当前会话 Cookie。"""
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    token = _ctx(request).web_token
    return AuthStatusResponse(token_enabled=bool(token), authenticated=not bool(token))


@router.get("/runtime/status")
def runtime_status(request: Request) -> dict[str, object]:
    """返回单飞运行控制器快照与全局核心计数器。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    snap = ctx.controller.get_snapshot()

    failed_files = len(ctx.store.list_file_tasks(status="failed", limit=500))
    oversize_files = len(ctx.store.list_file_tasks(status="skipped_oversize", limit=500))
    pending_seasons = len(ctx.store.list_season_tasks(status="pending"))
    failed_seasons = len(ctx.store.list_season_tasks(status="failed"))

    return {
        **asdict(snap),
        "version": __version__,
        "scan_interval_seconds": cfg.app.scan_interval_seconds,
        "rooms_total": len(cfg.rooms),
        "rooms_enabled": len(cfg.enabled_rooms()),
        "failed_files_count": failed_files,
        "oversize_files_count": oversize_files,
        "pending_seasons_count": pending_seasons,
        "failed_seasons_count": failed_seasons,
    }


@router.post("/runtime/pause")
def runtime_pause(request: Request) -> dict[str, object]:
    """暂停后台守护轮询。"""
    return asdict(_ctx(request).controller.pause())


@router.post("/runtime/resume")
def runtime_resume(request: Request) -> dict[str, object]:
    """恢复后台守护轮询。"""
    return asdict(_ctx(request).controller.resume())


@router.post("/runtime/dry-run", response_model=DryRunResponse)
def runtime_dry_run(payload: DryRunRequest, request: Request) -> DryRunResponse:
    """执行只读演练预览，不转封装、不上传、不删片、不写库。"""
    summary = _ctx(request).controller.run_dry_run(
        alias_filter=payload.alias_filter or None,
        include_failed=payload.include_failed,
    )
    actions: list[SyncActionItem] = []
    for room_up in summary.upload_summaries:
        for act in room_up.actions:
            actions.append(
                SyncActionItem(
                    platform=act.platform,
                    alias=act.alias,
                    archive_key=act.archive_key,
                    file_name=act.file_path.name,
                    file_path=str(act.file_path),
                    action=act.action,
                    needs_remux=act.needs_remux,
                    target_bvid=act.target_bvid,
                    planned_title=act.planned_title,
                    outcome=act.outcome,
                    detail=act.detail,
                )
            )

    skipped_counts: dict[str, int] = {}
    for scan in summary.scan_results:
        for sk in scan.skipped:
            skipped_counts[sk.reason] = skipped_counts.get(sk.reason, 0) + 1

    return DryRunResponse(
        bililive_unreachable=summary.bililive_unreachable,
        total_candidates=summary.total_candidates,
        warnings=list(summary.warnings),
        actions=actions,
        season_messages=list(summary.season_summary.messages),
        skipped_summary=skipped_counts,
        raw_summary=summarize_sync_result(summary),
    )


@router.post("/runtime/sync")
def runtime_sync(payload: SyncTriggerRequest, request: Request) -> dict[str, object]:
    """以单飞互斥方式触发单轮同步（并发请求返回 409）。"""
    ctx = _ctx(request)
    try:
        if payload.async_mode:
            ctx.controller.trigger_sync_async(
                alias_filter=payload.alias_filter or None,
                include_failed=payload.include_failed,
                force_season_check=payload.force_season_check,
            )
            return {
                "started": True,
                "async": True,
                "snapshot": asdict(ctx.controller.get_snapshot()),
            }
        summary = ctx.controller.trigger_sync(
            alias_filter=payload.alias_filter or None,
            include_failed=payload.include_failed,
            force_season_check=payload.force_season_check,
        )
        return {
            "started": True,
            "async": False,
            "summary": summarize_sync_result(summary),
            "snapshot": asdict(ctx.controller.get_snapshot()),
        }
    except SyncAlreadyRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/system/doctor")
def system_doctor(request: Request) -> dict[str, object]:
    """执行全量环境、凭证、FFmpeg、biliup 与 bililive-go 版本兼容自检。"""
    ctx = _ctx(request)
    cfg = ctx.get_config()
    checks = run_doctor_checks(
        cfg,
        biliup_client=ctx.get_biliup_client(cfg),
        remuxer=ctx.get_remuxer(cfg),
        bililive_client=ctx.get_bililive_client(cfg),
    )
    has_fail = any(c.status == "FAIL" for c in checks)
    has_warn = any(c.status == "WARN" for c in checks)
    return {
        "overall": "FAIL" if has_fail else ("WARN" if has_warn else "OK"),
        "checks": [asdict(c) for c in checks],
    }


def _find_latest_log_file(log_dir: Path) -> Path | None:
    primary = log_dir / "biliup_live.log"
    if primary.is_file():
        return primary
    if not log_dir.is_dir():
        return None
    candidates = [p for p in log_dir.iterdir() if p.is_file() and p.name.startswith("biliup_live")]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


@router.get("/system/logs")
def system_logs(
    request: Request,
    level: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    limit: int = Query(default=200, ge=10, le=2000),
) -> dict[str, object]:
    """按级别与关键字过滤读取最新轮转日志行。"""
    cfg = _ctx(request).get_config()
    log_file = _find_latest_log_file(cfg.app.log_dir)
    if log_file is None:
        return {"file": None, "total_returned": 0, "lines": []}

    lvl_filter = f"[{level.strip().upper()}]" if level and level.strip() else None
    kw_filter = keyword.strip().lower() if keyword and keyword.strip() else None

    tail_lines: deque[str] = deque(maxlen=limit)
    with log_file.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.rstrip("\r\n")
            if lvl_filter and lvl_filter not in line:
                continue
            if kw_filter and kw_filter not in line.lower():
                continue
            tail_lines.append(line)

    lines_list = list(tail_lines)
    return {
        "file": log_file.name,
        "total_returned": len(lines_list),
        "lines": lines_list,
    }
