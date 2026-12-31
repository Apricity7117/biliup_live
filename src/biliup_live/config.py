"""配置加载、校验与上游版本兼容清单模型。"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from biliup_live.versioning import parse_semver

# 允许的上传线路集合（对齐 biliup 1.5.1 UploadLine 枚举，外加 auto）
ALLOWED_UPLOAD_LINES: frozenset[str] = frozenset(
    {
        "auto",
        "bldsa",
        "cnbldsa",
        "andsa",
        "atdsa",
        "bda2",
        "cnbd",
        "anbd",
        "atbd",
        "tx",
        "cntx",
        "antx",
        "attx",
        "bda",
        "txa",
        "alia",
        "estx",
        "akbd",
    }
)

# B 站单稿件最大分 P 硬上限
MAX_BILIBILI_PARTS = 200

# B 站定时发布延迟时间约束（4 小时 ～ 15 天）
MIN_DTIME_SECONDS = 4 * 3600
MAX_DTIME_SECONDS = 15 * 24 * 3600

SubmitMode = Literal["app", "web", "b-cut-android"]
SortMode = Literal["tail", "top"]
ArchiveMode = Literal["shared_season", "isolated"]
RemotePartCheckFailPolicy = Literal["abort", "use_local"]


class TestedBaseline(BaseModel):
    """已验证的上游组件基线记录。"""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1)
    commit: str = Field(min_length=1)
    tag_commit: str | None = None
    note: str = ""

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        parse_semver(value)
        return value


class ComponentCompatibility(BaseModel):
    """单个上游组件的兼容版本范围定义。"""

    model_config = ConfigDict(extra="forbid")

    min_version: str = Field(min_length=1)
    max_version_exclusive: str = Field(min_length=1)
    tested_baselines: list[TestedBaseline] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_range(self) -> ComponentCompatibility:
        lower = parse_semver(self.min_version)
        upper = parse_semver(self.max_version_exclusive)
        if lower >= upper:
            raise ValueError(
                f"兼容版本下界 ({self.min_version}) 必须小于上界 ({self.max_version_exclusive})"
            )
        return self


class CompatibilityManifest(BaseModel):
    """上游组件兼容版本清单。"""

    model_config = ConfigDict(extra="forbid")

    bililive_go: ComponentCompatibility
    biliup: ComponentCompatibility


class AppSection(BaseModel):
    """应用基础路径与调度参数。"""

    model_config = ConfigDict(extra="forbid")

    recordings_root: Path
    db_path: Path = Path("../data/biliup_live.db")
    log_dir: Path = Path("../logs")
    compatibility_path: Path = Path("compatibility.toml")
    scan_interval_seconds: int = Field(default=300, ge=5)
    file_stable_seconds: int = Field(default=180, ge=0)
    biliup_bin: str = Field(default="biliup", min_length=1)
    ffmpeg_bin: str = Field(default="ffmpeg", min_length=1)


class BililiveSection(BaseModel):
    """bililive-go 只读接口联动配置。"""

    model_config = ConfigDict(extra="forbid")

    base_url: str = ""
    timeout_seconds: float = Field(default=10.0, gt=0)
    path_prefix_from: str = ""
    fail_closed_on_unreachable: bool = True

    @field_validator("base_url")
    @classmethod
    def _normalize_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if cleaned and not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError(f"bililive.base_url 必须以 http:// 或 https:// 开头: {value}")
        return cleaned


class WebSection(BaseModel):
    """一体化 Web 运维台启动与本地目录配置。"""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(default="0.0.0.0", min_length=1)
    port: int = Field(default=8090, ge=1, le=65535)
    cookies_dir: Path | None = None
    covers_dir: Path = Path("../data/covers")
    static_dir: Path | None = None

    @field_validator("cookies_dir", "static_dir", mode="before")
    @classmethod
    def _empty_optional_path_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class UploadSection(BaseModel):
    """全局默认投稿与抗限流配置。"""

    model_config = ConfigDict(extra="forbid")

    default_cookie: Path
    default_cover: Path | None = None
    default_tid: int = Field(default=65, gt=0)
    default_tid_v2: int | None = Field(default=None, gt=0)
    default_copyright: Literal[1, 2] = 2
    default_tags: list[str] = Field(default_factory=lambda: ["直播回放"])
    default_source: str = "{platform}直播"
    default_desc: str = "{display_name}的直播回放"
    default_dynamic: str = ""
    default_title_template: str = "{display_name}的直播回放_{date}"
    default_dtime_seconds: int | None = Field(
        default=None, ge=MIN_DTIME_SECONDS, le=MAX_DTIME_SECONDS
    )
    default_no_reprint: bool = False
    default_dolby: bool = False
    default_lossless_music: bool = False
    default_charging_pay: bool = False
    default_up_selection_reply: bool = False
    default_up_close_reply: bool = False
    default_up_close_danmu: bool = False
    max_parts_per_video: int = Field(default=195, gt=0, le=MAX_BILIBILI_PARTS)
    min_file_size_mb: float = Field(default=5.0, ge=0)
    max_file_size_gib: float = Field(default=16.0, gt=0)
    lines: list[str] = Field(default_factory=lambda: ["bda2", "tx", "cntx", "alia"])
    limit: int = Field(default=3, ge=1, le=16)
    submit: SubmitMode | None = None
    file_interval_seconds: int = Field(default=180, ge=0)
    rate_limit_backoff_minutes: list[int] = Field(default_factory=lambda: [5, 10, 20, 40])
    rate_limit_abort_streak: int = Field(default=3, ge=1)
    delete_after_upload: bool = True
    verify_remote_parts_before_append: bool = True
    remote_part_check_fail_policy: RemotePartCheckFailPolicy = "abort"

    @field_validator("default_cover", mode="before")
    @classmethod
    def _empty_cover_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("default_tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        cleaned = [t.strip() for t in value if t.strip()]
        if not cleaned:
            raise ValueError("默认标签列表至少需要包含 1 个非空标签")
        if len(cleaned) > 12:
            raise ValueError(f"标签数量不能超过 12 个（当前 {len(cleaned)} 个）")
        for tag in cleaned:
            if len(tag) > 20:
                raise ValueError(f"单个标签不能超过 20 字: {tag}")
        return cleaned

    @field_validator("lines")
    @classmethod
    def _validate_lines(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("候选上传线路不能为空，可设为 [\"auto\"] 或指定线路列表")
        normalized: list[str] = []
        for raw in value:
            line = raw.strip().lower()
            if line not in ALLOWED_UPLOAD_LINES:
                allowed = ", ".join(sorted(ALLOWED_UPLOAD_LINES))
                raise ValueError(f"未知上传线路: {raw!r}（允许值: {allowed}）")
            if line not in normalized:
                normalized.append(line)
        if "auto" in normalized and len(normalized) > 1:
            raise ValueError("上传线路设为 auto 时不能同时混用其他固定线路")
        return normalized

    @field_validator("rate_limit_backoff_minutes")
    @classmethod
    def _validate_backoff(cls, value: list[int]) -> list[int]:
        if not value:
            raise ValueError("限流退避分钟列表不能为空")
        if any(item <= 0 for item in value):
            raise ValueError("限流退避分钟数必须全部大于 0")
        return value

    @model_validator(mode="after")
    def _validate_size_bounds(self) -> UploadSection:
        min_bytes = int(self.min_file_size_mb * 1024 * 1024)
        max_bytes = int(self.max_file_size_gib * 1024 * 1024 * 1024)
        if min_bytes >= max_bytes:
            raise ValueError(
                f"最小文件体积 ({self.min_file_size_mb} MB) 必须小于最大文件体积 "
                f"({self.max_file_size_gib} GiB)"
            )
        return self


class SeasonSection(BaseModel):
    """异步入合集工作器配置。"""

    model_config = ConfigDict(extra="forbid")

    check_interval_seconds: int = Field(default=300, ge=5)
    default_section_title: str = Field(default="正片", min_length=1)
    default_sort_mode: SortMode = "tail"


class RoomConfig(BaseModel):
    """白名单房间（平台 + 别名）配置。"""

    model_config = ConfigDict(extra="forbid")

    platform: str = Field(min_length=1)
    alias: str = Field(min_length=1)
    enabled: bool = True
    display_name: str | None = None
    title_template: str | None = None
    cookie: Path | None = None
    cover: Path | None = None
    tid: int | None = Field(default=None, gt=0)
    tid_v2: int | None = Field(default=None, gt=0)
    copyright: Literal[1, 2] | None = None
    tags: list[str] | None = None
    source: str | None = None
    desc: str | None = None
    dynamic: str | None = None
    dtime_seconds: int | None = Field(default=None, ge=MIN_DTIME_SECONDS, le=MAX_DTIME_SECONDS)
    no_reprint: bool | None = None
    dolby: bool | None = None
    lossless_music: bool | None = None
    charging_pay: bool | None = None
    up_selection_reply: bool | None = None
    up_close_reply: bool | None = None
    up_close_danmu: bool | None = None
    is_only_self: bool = False
    max_parts_per_video: int | None = Field(default=None, gt=0, le=MAX_BILIBILI_PARTS)
    submit: SubmitMode | None = None
    archive_mode: ArchiveMode | None = None
    season_id: int | None = Field(default=None, gt=0)
    section_id: int | None = Field(default=None, gt=0)
    season_name: str | None = None
    section_title: str | None = None
    sort_mode: SortMode | None = None

    @field_validator("platform", "alias")
    @classmethod
    def _strip_key_fields(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("平台与别名不能为空白字符")
        if "/" in cleaned or "\\" in cleaned or cleaned in {".", ".."}:
            raise ValueError(f"平台或别名不能包含路径分隔符: {value!r}")
        return cleaned

    @field_validator("cover", "cookie", mode="before")
    @classmethod
    def _empty_path_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("tags")
    @classmethod
    def _validate_room_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [t.strip() for t in value if t.strip()]
        if not cleaned:
            raise ValueError("房间标签列表若配置则至少需要 1 个非空标签")
        if len(cleaned) > 12:
            raise ValueError(f"房间标签数量不能超过 12 个（当前 {len(cleaned)} 个）")
        for tag in cleaned:
            if len(tag) > 20:
                raise ValueError(f"单个标签不能超过 20 字: {tag}")
        return cleaned

    @property
    def room_key(self) -> tuple[str, str]:
        """返回 (platform, alias) 唯一键。"""
        return (self.platform, self.alias)


@dataclass(frozen=True)
class EffectiveRoomSettings:
    """合并全局默认与房间覆写后的生效参数。"""

    platform: str
    alias: str
    display_name: str
    title_template: str
    cookie: Path
    cover: Path | None
    tid: int
    tid_v2: int | None
    copyright: int
    tags: tuple[str, ...]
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
    submit: SubmitMode | None
    archive_mode: ArchiveMode
    season_id: int | None
    section_id: int | None
    season_name: str | None
    section_title: str
    sort_mode: SortMode

    @property
    def has_season_target(self) -> bool:
        """是否配置了合集目标（仅公开稿件生效）。"""
        return not self.is_only_self and (
            self.section_id is not None
            or self.season_id is not None
            or bool(self.season_name)
        )

    @property
    def archive_scope_type(self) -> Literal["section", "season", "season_name", "room"]:
        """返回生效的归档锚点类型。"""
        if self.archive_mode == "shared_season" and self.has_season_target:
            if self.section_id is not None:
                return "section"
            if self.season_id is not None:
                return "season"
            return "season_name"
        return "room"

    @property
    def archive_key(self) -> str:
        """返回该房间当前归属的活跃稿件归档键。"""
        scope = self.archive_scope_type
        if scope == "section":
            return f"section:{self.section_id}"
        if scope == "season":
            return f"season:{self.season_id}:{self.section_title}"
        if scope == "season_name":
            return f"season_name:{self.season_name}:{self.section_title}"
        return f"room:{self.platform}/{self.alias}"

    def render_title(self, date_yymmdd: str) -> str:
        """按模板渲染新开稿件标题。"""
        return self.title_template.format(
            platform=self.platform,
            alias=self.alias,
            display_name=self.display_name,
            date=date_yymmdd,
        )

    def render_source(self) -> str:
        """渲染转载来源字段。"""
        return self.source.format(
            platform=self.platform,
            alias=self.alias,
            display_name=self.display_name,
        )

    def render_desc(self, date_yymmdd: str) -> str:
        """渲染稿件简介字段。"""
        return self.desc.format(
            platform=self.platform,
            alias=self.alias,
            display_name=self.display_name,
            date=date_yymmdd,
        )

    def render_dynamic(self, date_yymmdd: str) -> str:
        """渲染粉丝动态字段。"""
        if not self.dynamic:
            return ""
        return self.dynamic.format(
            platform=self.platform,
            alias=self.alias,
            display_name=self.display_name,
            date=date_yymmdd,
        )


class AppConfig(BaseModel):
    """完整应用配置根模型。"""

    model_config = ConfigDict(extra="forbid")

    app: AppSection
    bililive: BililiveSection = Field(default_factory=BililiveSection)
    upload: UploadSection
    season: SeasonSection = Field(default_factory=SeasonSection)
    web: WebSection = Field(default_factory=WebSection)
    rooms: list[RoomConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_unique_rooms(self) -> AppConfig:
        seen: set[tuple[str, str]] = set()
        for room in self.rooms:
            if room.room_key in seen:
                raise ValueError(
                    f"白名单中存在重复的平台与别名组合: {room.platform}/{room.alias}"
                )
            seen.add(room.room_key)
        return self

    @property
    def effective_cookies_dir(self) -> Path:
        """返回账号凭证目录（未单独配置时默认取默认凭证所在目录）。"""
        if self.web.cookies_dir is not None:
            return self.web.cookies_dir
        return self.upload.default_cookie.parent

    @property
    def min_file_size_bytes(self) -> int:
        """最小允许文件体积（字节）。"""
        return int(self.upload.min_file_size_mb * 1024 * 1024)

    @property
    def max_file_size_bytes(self) -> int:
        """最大允许文件体积（字节）。"""
        return int(self.upload.max_file_size_gib * 1024 * 1024 * 1024)

    def enabled_rooms(self, alias_filter: str | None = None) -> list[RoomConfig]:
        """返回已启用的白名单房间列表，可按别名或 platform/alias 过滤。"""
        result: list[RoomConfig] = []
        for room in self.rooms:
            if not room.enabled:
                continue
            if alias_filter:
                target = alias_filter.strip()
                if target != room.alias and target != f"{room.platform}/{room.alias}":
                    continue
            result.append(room)
        return result

    def find_room(self, platform: str, alias: str) -> RoomConfig | None:
        """按精确的平台与别名查找白名单房间配置。"""
        key = (platform.strip(), alias.strip())
        for room in self.rooms:
            if room.room_key == key:
                return room
        return None

    def resolve_room(self, room: RoomConfig) -> EffectiveRoomSettings:
        """合并全局默认与房间覆写，返回生效配置。"""
        display_name = (room.display_name or room.alias).strip()
        has_season = not room.is_only_self and (
            room.section_id is not None
            or room.season_id is not None
            or bool(room.season_name and room.season_name.strip())
        )
        effective_archive_mode: ArchiveMode = (
            (room.archive_mode or "shared_season") if has_season else "isolated"
        )
        return EffectiveRoomSettings(
            platform=room.platform,
            alias=room.alias,
            display_name=display_name,
            title_template=room.title_template or self.upload.default_title_template,
            cookie=room.cookie or self.upload.default_cookie,
            cover=room.cover if room.cover is not None else self.upload.default_cover,
            tid=room.tid if room.tid is not None else self.upload.default_tid,
            tid_v2=room.tid_v2 if room.tid_v2 is not None else self.upload.default_tid_v2,
            copyright=(
                room.copyright if room.copyright is not None else self.upload.default_copyright
            ),
            tags=tuple(room.tags if room.tags is not None else self.upload.default_tags),
            source=room.source if room.source is not None else self.upload.default_source,
            desc=room.desc if room.desc is not None else self.upload.default_desc,
            dynamic=room.dynamic if room.dynamic is not None else self.upload.default_dynamic,
            dtime_seconds=(
                room.dtime_seconds
                if room.dtime_seconds is not None
                else self.upload.default_dtime_seconds
            ),
            no_reprint=(
                room.no_reprint if room.no_reprint is not None else self.upload.default_no_reprint
            ),
            dolby=room.dolby if room.dolby is not None else self.upload.default_dolby,
            lossless_music=(
                room.lossless_music
                if room.lossless_music is not None
                else self.upload.default_lossless_music
            ),
            charging_pay=(
                room.charging_pay
                if room.charging_pay is not None
                else self.upload.default_charging_pay
            ),
            up_selection_reply=(
                room.up_selection_reply
                if room.up_selection_reply is not None
                else self.upload.default_up_selection_reply
            ),
            up_close_reply=(
                room.up_close_reply
                if room.up_close_reply is not None
                else self.upload.default_up_close_reply
            ),
            up_close_danmu=(
                room.up_close_danmu
                if room.up_close_danmu is not None
                else self.upload.default_up_close_danmu
            ),
            is_only_self=room.is_only_self,
            max_parts_per_video=(
                room.max_parts_per_video
                if room.max_parts_per_video is not None
                else self.upload.max_parts_per_video
            ),
            submit=room.submit if room.submit is not None else self.upload.submit,
            archive_mode=effective_archive_mode,
            season_id=room.season_id,
            section_id=room.section_id,
            season_name=room.season_name.strip() if room.season_name else None,
            section_title=(
                room.section_title.strip()
                if room.section_title
                else self.season.default_section_title
            ),
            sort_mode=room.sort_mode or self.season.default_sort_mode,
        )

    def validate_business_rules(self, *, strict_private_season: bool = True) -> None:
        """校验跨房间业务一致性规则（同共享合集账号一致、私密房不可绑合集）。

        Args:
            strict_private_season: 为真时禁止私密房间同时配置合集目标。

        Raises:
            ValueError: 违反任一业务一致性规则。
        """
        shared_groups: dict[str, list[EffectiveRoomSettings]] = {}
        for room in self.rooms:
            if strict_private_season and room.is_only_self and (
                room.section_id is not None
                or room.season_id is not None
                or bool(room.season_name and room.season_name.strip())
            ):
                raise ValueError(
                    f"房间 {room.platform}/{room.alias} 已开启仅自己可见，不能同时绑定合集"
                )
            if not room.enabled:
                continue
            eff = self.resolve_room(room)
            if eff.archive_mode == "shared_season" and eff.has_season_target:
                shared_groups.setdefault(eff.archive_key, []).append(eff)

        for archive_key, members in shared_groups.items():
            if len(members) <= 1:
                continue
            cookies = {str(m.cookie.expanduser().resolve()) for m in members}
            if len(cookies) > 1:
                names = "、".join(f"{m.platform}/{m.alias}" for m in members)
                raise ValueError(
                    f"共享合集分组 {archive_key} 下的启用房间（{names}）使用了不同的账号凭证，"
                    "同共享活跃稿件分组必须使用同一 B 站账号凭证"
                )


class StrictTomlAppConfig(AppConfig):
    """一期兼容的严格 TOML 启动模型（要求至少配置 1 个白名单房间）。"""

    rooms: list[RoomConfig] = Field(min_length=1)


def _resolve_relative(path: Path, base_dir: Path) -> Path:
    """将相对路径按配置文件所在目录解析为规范绝对路径。"""
    expanded = path.expanduser()
    if expanded.is_absolute():
        return expanded
    return (base_dir / expanded).resolve()


def normalize_config_paths(cfg: AppConfig, base_dir: Path) -> AppConfig:
    """将配置模型中的所有相对路径基于指定目录规范化为绝对路径。"""
    cfg.app.recordings_root = _resolve_relative(cfg.app.recordings_root, base_dir)
    cfg.app.db_path = _resolve_relative(cfg.app.db_path, base_dir)
    cfg.app.log_dir = _resolve_relative(cfg.app.log_dir, base_dir)
    cfg.app.compatibility_path = _resolve_relative(cfg.app.compatibility_path, base_dir)
    cfg.upload.default_cookie = _resolve_relative(cfg.upload.default_cookie, base_dir)
    if cfg.upload.default_cover is not None:
        cfg.upload.default_cover = _resolve_relative(cfg.upload.default_cover, base_dir)
    if cfg.web.cookies_dir is not None:
        cfg.web.cookies_dir = _resolve_relative(cfg.web.cookies_dir, base_dir)
    cfg.web.covers_dir = _resolve_relative(cfg.web.covers_dir, base_dir)
    if cfg.web.static_dir is not None:
        cfg.web.static_dir = _resolve_relative(cfg.web.static_dir, base_dir)

    for room in cfg.rooms:
        if room.cookie is not None:
            room.cookie = _resolve_relative(room.cookie, base_dir)
        if room.cover is not None:
            room.cover = _resolve_relative(room.cover, base_dir)

    return cfg


def load_config(config_path: Path | str, *, allow_empty_rooms: bool = False) -> AppConfig:
    """读取并校验 TOML 主配置文件，同时解析其中的相对路径。

    Args:
        config_path: 主配置文件路径。
        allow_empty_rooms: 是否允许白名单房间列表为空（Web 引导启动时可开启）。

    Returns:
        校验并规范化路径后的 AppConfig 实例。

    Raises:
        FileNotFoundError: 配置文件不存在。
        ValueError: TOML 语法错误或字段校验不通过。
    """
    path = Path(config_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")

    with path.open("rb") as fh:
        raw = tomllib.load(fh)

    model_cls = AppConfig if allow_empty_rooms else StrictTomlAppConfig
    cfg = model_cls.model_validate(raw)
    base_dir = path.parent
    return normalize_config_paths(AppConfig.model_validate(cfg.model_dump()), base_dir)


def load_compatibility_manifest(manifest_path: Path | str) -> CompatibilityManifest:
    """读取并校验上游版本兼容清单。

    Args:
        manifest_path: 兼容清单 TOML 路径。

    Returns:
        校验后的 CompatibilityManifest 实例。
    """
    path = Path(manifest_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"上游版本兼容清单不存在: {path}")
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    return CompatibilityManifest.model_validate(raw)
