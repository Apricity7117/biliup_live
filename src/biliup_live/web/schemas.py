"""Web API 请求与响应 Pydantic 模型定义（严格脱敏）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from biliup_live.config import (
    BililiveSection,
    RoomConfig,
    SeasonSection,
    UploadSection,
)
from biliup_live.config_store import AppRuntimeSettings


class AuthStatusResponse(BaseModel):
    """Web 口令保护状态。"""

    token_enabled: bool
    authenticated: bool


class AuthLoginRequest(BaseModel):
    """口令登录请求。"""

    token: str = Field(min_length=1)


class ReadonlyAppPaths(BaseModel):
    """只读启动引导路径摘要（展示给前端，不允许通过 Web 修改宿主机路径）。"""

    recordings_root: str
    db_path: str
    log_dir: str
    compatibility_path: str
    biliup_bin: str
    ffmpeg_bin: str
    cookies_dir: str
    covers_dir: str


class GlobalSettingsResponse(BaseModel):
    """全局配置响应。"""

    app_runtime: AppRuntimeSettings
    bililive: BililiveSection
    upload: UploadSection
    season: SeasonSection
    readonly_paths: ReadonlyAppPaths


class GlobalSettingsUpdateRequest(BaseModel):
    """更新全局配置请求（支持按段提交）。"""

    model_config = ConfigDict(extra="forbid")

    app_runtime: AppRuntimeSettings | None = None
    bililive: BililiveSection | None = None
    upload: UploadSection | None = None
    season: SeasonSection | None = None


class ImportBackupRequest(BaseModel):
    """导入配置备份请求。"""

    format: Literal["json", "toml"] = "json"
    content: str = Field(min_length=1)


class CookieAccountInfo(BaseModel):
    """脱敏后的单个凭证文件信息（绝不含任何 Cookie 密钥字段）。"""

    filename: str
    path: str
    size_bytes: int
    modified_at: str
    is_default: bool = False
    used_by_rooms: list[str] = Field(default_factory=list)
    auth_checked: bool = False
    logged_in: bool | None = None
    status: str | None = None
    uid: int | None = None
    nickname: str = ""
    level: int | None = None
    online_verified: bool | None = None
    expires_at: str | None = None
    verify_note: str = ""
    error: str | None = None


class CookieActionRequest(BaseModel):
    """针对指定凭证的状态检查或刷新请求。"""

    cookie: str = Field(min_length=1)
    offline: bool = False


class QrLoginStartResponse(BaseModel):
    """启动 B 站扫码登录会话响应。"""

    session_id: str
    qr_url: str
    expires_in: int


class QrLoginPollRequest(BaseModel):
    """轮询 B 站扫码登录状态请求。"""

    session_id: str = Field(min_length=1)
    filename: str | None = None
    set_as_default: bool = False


class QrLoginPollResponse(BaseModel):
    """单次轮询 B 站扫码登录状态响应（严格脱敏）。"""

    status: Literal["pending", "scanned", "confirmed", "expired"]
    message: str
    account: CookieAccountInfo | None = None


class WebCookieLoginRequest(BaseModel):
    """使用网页端 Cookie 换取 B 站完整凭证请求。"""

    sessdata: str | None = None
    bili_jct: str | None = None
    raw_cookie: str | None = None
    filename: str | None = None
    set_as_default: bool = False


class SmsSendRequest(BaseModel):
    """发送 B 站登录短信验证码请求。"""

    phone: str = Field(min_length=6, max_length=20)
    country_code: int = Field(default=86, ge=1, le=9999)


class SmsSendResponse(BaseModel):
    """发送短信验证码结果响应。"""

    status: Literal["sent", "recaptcha_required"]
    message: str
    session_id: str | None = None
    recaptcha_url: str | None = None


class SmsVerifyRequest(BaseModel):
    """提交短信验证码完成 B 站登录请求。"""

    session_id: str = Field(min_length=1)
    code: str = Field(min_length=4, max_length=8)
    filename: str | None = None
    set_as_default: bool = False


class CoverItem(BaseModel):
    """本地已上传封面图条目。"""

    filename: str
    path: str
    preview_url: str
    size_bytes: int
    modified_at: str


class RoomEffectiveSummary(BaseModel):
    """房间合并全局默认后的生效参数摘要。"""

    display_name: str
    title_template: str
    cookie: str
    cover: str | None
    tid: int
    tid_v2: int | None
    copyright: int
    tags: list[str]
    source: str
    desc: str
    dynamic: str
    dtime_seconds: int | None
    no_reprint: bool
    dolby: bool
    lossless_music: bool
    charging_pay: bool
    up_selection_reply: bool
    up_close_reply: bool
    up_close_danmu: bool
    is_only_self: bool
    max_parts_per_video: int
    submit: str | None
    archive_mode: str
    archive_scope_type: str
    archive_key: str
    has_season_target: bool
    season_id: int | None
    section_id: int | None
    season_name: str | None
    section_title: str
    sort_mode: str


class ArchiveTargetView(BaseModel):
    """活跃稿件归档状态视图。"""

    archive_key: str
    scope_type: str
    platform: str | None = None
    alias: str | None = None
    season_id: int | None = None
    section_id: int | None = None
    season_name: str | None = None
    section_title: str | None = None
    active_bvid: str | None = None
    part_count: int = 0
    max_parts_per_video: int = 195
    last_synced_at: str | None = None
    updated_at: str | None = None
    member_rooms: list[str] = Field(default_factory=list)
    cookie: str | None = None


class RoomDetailView(BaseModel):
    """单个白名单房间的完整展示视图。"""

    config: RoomConfig
    effective: RoomEffectiveSummary
    archive: ArchiveTargetView | None = None


class BililiveImportItem(BaseModel):
    """从 bililive-go 导入单个房间的条目。"""

    platform: str = Field(min_length=1)
    alias: str = Field(min_length=1)
    display_name: str | None = None


class BililiveImportRequest(BaseModel):
    """批量从 bililive-go 导入白名单房间请求。"""

    items: list[BililiveImportItem] = Field(min_length=1)


class ArchiveTakeoverRequest(BaseModel):
    """一键接管线上已有稿件请求。"""

    archive_key: str = Field(min_length=1)
    bvid: str = Field(min_length=4)
    part_count: int | None = Field(default=None, ge=0)
    cookie: str | None = None
    scope_type: str | None = None
    platform: str | None = None
    alias: str | None = None
    season_id: int | None = None
    section_id: int | None = None
    season_name: str | None = None
    section_title: str | None = None


class ArchiveCalibrateRequest(BaseModel):
    """线上校准活跃稿件分 P 数请求（archive_key 留空时校准全部）。"""

    archive_key: str | None = None


class ArchiveResetRequest(BaseModel):
    """重置活跃稿件锚点请求。"""

    archive_key: str = Field(min_length=1)


class RecommendTagsRequest(BaseModel):
    """拉取推荐标签请求。"""

    title: str = Field(min_length=1)
    tid: int = Field(gt=0)
    cookie: str | None = None


class BililiveTestRequest(BaseModel):
    """测试 bililive-go 连通性请求。"""

    base_url: str = Field(min_length=1)
    timeout_seconds: float = Field(default=10.0, gt=0, le=60.0)


class RetryFailedFilesRequest(BaseModel):
    """重置失败文件任务请求。"""

    task_id: int | None = None
    platform: str | None = None
    alias: str | None = None


class DryRunRequest(BaseModel):
    """触发演练预览请求。"""

    alias_filter: str | None = None
    include_failed: bool = False


class SyncTriggerRequest(BaseModel):
    """触发同步执行请求。"""

    alias_filter: str | None = None
    include_failed: bool = False
    force_season_check: bool = False
    async_mode: bool = True


class SyncActionItem(BaseModel):
    """单个文件演练或同步动作摘要。"""

    platform: str
    alias: str
    archive_key: str
    file_name: str
    file_path: str
    action: str
    needs_remux: bool
    target_bvid: str | None
    planned_title: str | None
    outcome: str
    detail: str


class DryRunResponse(BaseModel):
    """演练预览完整响应。"""

    bililive_unreachable: bool
    total_candidates: int
    warnings: list[str]
    actions: list[SyncActionItem]
    season_messages: list[str]
    skipped_summary: dict[str, int]
    raw_summary: dict[str, Any] = Field(default_factory=dict)
