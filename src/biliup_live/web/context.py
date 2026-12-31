"""Web 服务依赖上下文、路径安全校验与短时缓存管理。"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from biliup_live.bilibili_login import BilibiliLoginService
from biliup_live.bililive_client import BililiveClient
from biliup_live.biliup_client import BiliupClient, VideoCategory
from biliup_live.config import AppConfig
from biliup_live.config_store import ConfigStore
from biliup_live.db import StateStore
from biliup_live.remuxer import FlvRemuxer
from biliup_live.runtime import RuntimeController

# 严格文件名白名单，彻底阻断路径穿越与特殊控制字符
SAFE_COOKIE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.json$")
SAFE_COVER_FILENAME_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(jpg|jpeg|png|webp)$",
    re.I,
)

# 上传体积上限
MAX_COOKIE_UPLOAD_BYTES = 256 * 1024
MAX_COVER_UPLOAD_BYTES = 10 * 1024 * 1024

# 分区树内存缓存 TTL（秒）
CATEGORIES_CACHE_TTL_SECONDS = 600.0


class UnsafePathError(ValueError):
    """文件路径超出允许目录或包含非法字符。"""


def ensure_safe_child_path(base_dir: Path, filename: str, pattern: re.Pattern[str]) -> Path:
    """校验文件名白名单并确保解析后的绝对路径严格位于目标目录内。"""
    cleaned = filename.strip()
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or not pattern.match(cleaned):
        raise UnsafePathError(f"非法文件名，仅允许安全字母数字及规定后缀: {filename!r}")
    root = base_dir.expanduser().resolve()
    target = (root / cleaned).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise UnsafePathError(f"目标路径越界: {filename!r}") from exc
    return target


class WebContext:
    """聚合 Web 路由层所需的配置仓储、状态库、运行控制器与上游客户端工厂。"""

    def __init__(
        self,
        config_store: ConfigStore,
        store: StateStore,
        controller: RuntimeController,
        *,
        web_token: str | None = None,
        biliup_factory: Callable[[AppConfig], BiliupClient] | None = None,
        bililive_factory: Callable[[AppConfig], BililiveClient | None] | None = None,
        remuxer_factory: Callable[[AppConfig], FlvRemuxer] | None = None,
        login_service: BilibiliLoginService | None = None,
        static_dir: Path | None = None,
        manage_daemon_lifecycle: bool = False,
    ) -> None:
        self.config_store = config_store
        self.store = store
        self.controller = controller
        self._explicit_token = web_token
        self._biliup_factory = biliup_factory
        self._bililive_factory = bililive_factory
        self._remuxer_factory = remuxer_factory
        self.login_service = login_service or BilibiliLoginService()
        self.static_dir = static_dir
        self.manage_daemon_lifecycle = manage_daemon_lifecycle
        self._categories_cache: dict[str, tuple[float, list[VideoCategory]]] = {}

    @property
    def web_token(self) -> str:
        """返回生效的访问口令（空字符串表示内网免密模式）。"""
        if self._explicit_token is not None:
            return self._explicit_token.strip()
        return os.environ.get("BILIUP_LIVE_WEB_TOKEN", "").strip()

    def get_config(self) -> AppConfig:
        """获取当前 SQLite 热生效配置。"""
        return self.config_store.get_effective_config()

    def get_biliup_client(self, cfg: AppConfig | None = None) -> BiliupClient:
        """构造 biliup CLI 客户端。"""
        current = cfg or self.get_config()
        if self._biliup_factory is not None:
            return self._biliup_factory(current)
        return BiliupClient(current.app.biliup_bin)

    def get_bililive_client(self, cfg: AppConfig | None = None) -> BililiveClient | None:
        """构造 bililive-go HTTP 客户端。"""
        current = cfg or self.get_config()
        if self._bililive_factory is not None:
            return self._bililive_factory(current)
        if not current.bililive.base_url:
            return None
        return BililiveClient(
            current.bililive.base_url,
            timeout_seconds=current.bililive.timeout_seconds,
            path_prefix_from=current.bililive.path_prefix_from,
        )

    def get_remuxer(self, cfg: AppConfig | None = None) -> FlvRemuxer:
        """构造 FFmpeg 转封装器。"""
        current = cfg or self.get_config()
        if self._remuxer_factory is not None:
            return self._remuxer_factory(current)
        return FlvRemuxer(current.app.ffmpeg_bin)

    def resolve_cookie_path(self, raw_cookie: str | None) -> Path:
        """将前端传入的凭证文件名或受控路径安全解析为凭证文件绝对路径。

        只允许访问 cookies_dir 目录下的 .json 文件，或当前配置中已显式登记的凭证路径。
        """
        cfg = self.get_config()
        if not raw_cookie or not raw_cookie.strip():
            return cfg.upload.default_cookie

        cleaned = raw_cookie.strip()
        cookies_root = cfg.effective_cookies_dir.expanduser().resolve()

        # 允许的既有已登记凭证白名单（含默认凭证与房间覆写凭证）
        allowed_configured: set[Path] = {cfg.upload.default_cookie.expanduser().resolve()}
        for room in cfg.rooms:
            if room.cookie is not None:
                allowed_configured.add(room.cookie.expanduser().resolve())

        # 若为纯文件名，优先在 cookies_dir 中按白名单校验
        if "/" not in cleaned and "\\" not in cleaned:
            return ensure_safe_child_path(cookies_root, cleaned, SAFE_COOKIE_FILENAME_RE)

        # 若为路径，必须位于 cookies_dir 下且文件名符合白名单，或精确等于已登记凭证路径
        candidate = Path(cleaned).expanduser().resolve()
        if candidate in allowed_configured:
            return candidate
        try:
            rel = candidate.relative_to(cookies_root)
        except ValueError as exc:
            raise UnsafePathError(f"凭证路径必须位于凭证目录内: {raw_cookie!r}") from exc
        if len(rel.parts) != 1 or not SAFE_COOKIE_FILENAME_RE.match(rel.parts[0]):
            raise UnsafePathError(f"非法凭证文件名: {raw_cookie!r}")
        return candidate

    def get_cached_categories(self, cookie: Path) -> list[VideoCategory]:
        """带短 TTL 内存缓存获取 B 站分区列表。"""
        key = str(cookie)
        now = time.monotonic()
        cached = self._categories_cache.get(key)
        if cached is not None and (now - cached[0]) < CATEGORIES_CACHE_TTL_SECONDS:
            return cached[1]
        client = self.get_biliup_client()
        items = client.list_categories(cookie)
        self._categories_cache[key] = (now, items)
        return items

    def invalidate_categories_cache(self) -> None:
        """清空分区列表短时缓存，便于新账号登录后重新拉取。"""
        self._categories_cache.clear()

    def resolve_static_dir(self) -> Path | None:
        """解析前端静态构建目录（显式参数 > 配置 web.static_dir > 内置路径）。"""
        if self.static_dir is not None and self.static_dir.is_dir():
            return self.static_dir
        cfg = self.get_config()
        if cfg.web.static_dir is not None and cfg.web.static_dir.is_dir():
            return cfg.web.static_dir
        # 默认探测仓库 frontend/dist 或容器内置 /app/frontend_dist
        candidates = [
            Path("/app/frontend_dist"),
            Path(__file__).resolve().parents[3] / "frontend" / "dist",
        ]
        for cand in candidates:
            if (cand / "index.html").is_file():
                return cand
        return None


def make_json_safe_path(path: Path | None) -> str | None:
    """将 Path 转为正斜杠字符串或 None。"""
    return str(path) if path is not None else None


def serialize_dataclass(obj: Any) -> dict[str, Any]:
    """将简单 dataclass 或对象字段转为字典。"""
    return dict(obj.__dict__)
