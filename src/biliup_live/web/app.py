"""FastAPI 应用组装：鉴权中间件、REST 路由注册、守护生命周期与静态 SPA 托管。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from biliup_live import __version__
from biliup_live.web.auth import is_request_authenticated
from biliup_live.web.context import WebContext
from biliup_live.web.routers import archives, rooms, settings, system, tasks, upstream

# 无需口令即可访问的公开 API 路径白名单
_PUBLIC_API_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/health",
        "/api/v1/auth/status",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
    }
)


def create_app(ctx: WebContext) -> FastAPI:
    """组装完整的 biliup-live Web 运维台 FastAPI 实例。"""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if ctx.manage_daemon_lifecycle:
            ctx.controller.start_daemon()
        try:
            yield
        finally:
            if ctx.manage_daemon_lifecycle:
                ctx.controller.stop_daemon()
            ctx.login_service.close()

    app = FastAPI(
        title="biliup-live Web 运维台",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.ctx = ctx

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next) -> Response:
        path = request.url.path
        if path.startswith("/api/v1/") and path not in _PUBLIC_API_PATHS:
            token = ctx.web_token
            if token and not is_request_authenticated(request, token):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "未认证：请先输入访问口令登录"},
                )
        return await call_next(request)

    app.include_router(system.router)
    app.include_router(settings.router)
    app.include_router(rooms.router)
    app.include_router(archives.router)
    app.include_router(upstream.router)
    app.include_router(tasks.router)

    # 托管构建后的前端单页静态资源并支持 SPA 前端路由回退
    static_dir = ctx.resolve_static_dir()
    if static_dir is not None and (static_dir / "index.html").is_file():
        resolved_static = static_dir.resolve()
        index_html = resolved_static / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> Response:
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"detail": "API 路径不存在"})
            if full_path:
                candidate = (resolved_static / full_path).resolve()
                try:
                    candidate.relative_to(resolved_static)
                    if candidate.is_file():
                        return FileResponse(candidate)
                except ValueError:
                    pass
            return FileResponse(index_html)

    return app
