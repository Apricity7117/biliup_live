"""SQLite 动态业务配置真源：首次 TOML 自动导入、热读取、校验与备份导入导出。"""

from __future__ import annotations

import json
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from biliup_live.config import (
    AppConfig,
    BililiveSection,
    RoomConfig,
    SeasonSection,
    UploadSection,
    load_config,
    normalize_config_paths,
)
from biliup_live.db import StateStore

_KEY_INITIALIZED = "initialized_from_toml"
_KEY_APP_RUNTIME = "app_runtime"
_KEY_BILILIVE = "bililive"
_KEY_UPLOAD = "upload"
_KEY_SEASON = "season"


class AppRuntimeSettings(BaseModel):
    """允许通过 Web 热更新的应用调度参数子集。"""

    model_config = ConfigDict(extra="forbid")

    scan_interval_seconds: int = Field(default=300, ge=5)
    file_stable_seconds: int = Field(default=180, ge=0)


class ConfigBackupPayload(BaseModel):
    """可导出与导入的业务配置完整备份载荷（绝不含凭证密钥内容）。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 2
    app_runtime: AppRuntimeSettings = Field(default_factory=AppRuntimeSettings)
    bililive: BililiveSection = Field(default_factory=BililiveSection)
    upload: UploadSection
    season: SeasonSection = Field(default_factory=SeasonSection)
    rooms: list[RoomConfig] = Field(default_factory=list)


def _toml_quote(value: str) -> str:
    """将字符串按 TOML 基本字符串格式安全转义。"""
    return json.dumps(value, ensure_ascii=False)


def _toml_format_value(value: Any) -> str:
    """将标量或列表序列化为合法 TOML 值字面量。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return _toml_quote(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_format_value(item) for item in value) + "]"
    raise TypeError(f"不支持序列化为 TOML 的类型: {type(value).__name__}")


def _dump_section_toml(name: str, data: dict[str, Any]) -> list[str]:
    lines = [f"[{name}]"]
    for key, val in data.items():
        if val is None:
            continue
        lines.append(f"{key} = {_toml_format_value(val)}")
    return lines


def dump_backup_toml(payload: ConfigBackupPayload) -> str:
    """将业务配置备份载荷序列化为规范 TOML 文本。"""
    dumped = payload.model_dump(mode="json")
    blocks: list[str] = [
        f"schema_version = {dumped['schema_version']}",
        "",
        *_dump_section_toml("app_runtime", dumped["app_runtime"]),
        "",
        *_dump_section_toml("bililive", dumped["bililive"]),
        "",
        *_dump_section_toml("upload", dumped["upload"]),
        "",
        *_dump_section_toml("season", dumped["season"]),
    ]
    for room in dumped["rooms"]:
        blocks.append("")
        blocks.append("[[rooms]]")
        for key, val in room.items():
            if val is None:
                continue
            blocks.append(f"{key} = {_toml_format_value(val)}")
    return "\n".join(blocks).strip() + "\n"


class ConfigStore:
    """管理「静态启动引导配置 + SQLite 业务配置真源」的热加载仓储。"""

    def __init__(
        self,
        bootstrap_config: AppConfig,
        store: StateStore,
        *,
        source_path: Path | None = None,
    ) -> None:
        self.bootstrap_config = bootstrap_config
        self.store = store
        self.source_path = source_path
        self.base_dir = source_path.parent if source_path is not None else Path.cwd()
        self.ensure_initialized()

    def ensure_initialized(self) -> bool:
        """若 SQLite 尚未初始化业务配置，则从启动引导 TOML 一次性导入。

        Returns:
            本次是否执行了首次导入。
        """
        if self.store.get_setting(_KEY_INITIALIZED) is not None:
            return False

        app_runtime = AppRuntimeSettings(
            scan_interval_seconds=self.bootstrap_config.app.scan_interval_seconds,
            file_stable_seconds=self.bootstrap_config.app.file_stable_seconds,
        )
        self.store.set_settings_bulk(
            {
                _KEY_APP_RUNTIME: app_runtime.model_dump(mode="json"),
                _KEY_BILILIVE: self.bootstrap_config.bililive.model_dump(mode="json"),
                _KEY_UPLOAD: self.bootstrap_config.upload.model_dump(mode="json"),
                _KEY_SEASON: self.bootstrap_config.season.model_dump(mode="json"),
                _KEY_INITIALIZED: {
                    "imported_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "source": str(self.source_path) if self.source_path else "",
                    "schema_version": 2,
                },
            }
        )
        room_rows = [
            (r.platform, r.alias, r.model_dump(mode="json")) for r in self.bootstrap_config.rooms
        ]
        self.store.replace_room_rows(room_rows)
        return True

    def get_effective_config(self) -> AppConfig:
        """合并静态引导路径与 SQLite 最新业务配置，返回当前热生效配置。"""
        app_section = self.bootstrap_config.app.model_copy(deep=True)
        raw_runtime = self.store.get_setting(_KEY_APP_RUNTIME)
        if raw_runtime is not None:
            rt = AppRuntimeSettings.model_validate(raw_runtime)
            app_section.scan_interval_seconds = rt.scan_interval_seconds
            app_section.file_stable_seconds = rt.file_stable_seconds

        raw_bililive = self.store.get_setting(_KEY_BILILIVE)
        bililive_section = (
            BililiveSection.model_validate(raw_bililive)
            if raw_bililive is not None
            else self.bootstrap_config.bililive.model_copy(deep=True)
        )

        raw_upload = self.store.get_setting(_KEY_UPLOAD)
        upload_section = (
            UploadSection.model_validate(raw_upload)
            if raw_upload is not None
            else self.bootstrap_config.upload.model_copy(deep=True)
        )

        raw_season = self.store.get_setting(_KEY_SEASON)
        season_section = (
            SeasonSection.model_validate(raw_season)
            if raw_season is not None
            else self.bootstrap_config.season.model_copy(deep=True)
        )

        rooms = [
            RoomConfig.model_validate(json.loads(row.config_json))
            for row in self.store.list_room_rows()
        ]

        cfg = AppConfig(
            app=app_section,
            bililive=bililive_section,
            upload=upload_section,
            season=season_section,
            web=self.bootstrap_config.web.model_copy(deep=True),
            rooms=rooms,
        )
        return normalize_config_paths(cfg, self.base_dir)

    def _build_candidate_config(
        self,
        *,
        app_runtime: AppRuntimeSettings | None = None,
        bililive: BililiveSection | None = None,
        upload: UploadSection | None = None,
        season: SeasonSection | None = None,
        rooms: list[RoomConfig] | None = None,
    ) -> AppConfig:
        current = self.get_effective_config()
        next_app = current.app.model_copy(deep=True)
        if app_runtime is not None:
            next_app.scan_interval_seconds = app_runtime.scan_interval_seconds
            next_app.file_stable_seconds = app_runtime.file_stable_seconds

        cfg = AppConfig(
            app=next_app,
            bililive=bililive if bililive is not None else current.bililive.model_copy(deep=True),
            upload=upload if upload is not None else current.upload.model_copy(deep=True),
            season=season if season is not None else current.season.model_copy(deep=True),
            web=current.web.model_copy(deep=True),
            rooms=rooms if rooms is not None else [r.model_copy(deep=True) for r in current.rooms],
        )
        return normalize_config_paths(cfg, self.base_dir)

    def update_global_settings(
        self,
        *,
        app_runtime: AppRuntimeSettings | None = None,
        bililive: BililiveSection | None = None,
        upload: UploadSection | None = None,
        season: SeasonSection | None = None,
    ) -> AppConfig:
        """校验并更新全局动态业务配置，立即热生效。"""
        candidate = self._build_candidate_config(
            app_runtime=app_runtime,
            bililive=bililive,
            upload=upload,
            season=season,
        )
        candidate.validate_business_rules(strict_private_season=False)

        updates: dict[str, Any] = {}
        if app_runtime is not None:
            updates[_KEY_APP_RUNTIME] = app_runtime.model_dump(mode="json")
        if bililive is not None:
            updates[_KEY_BILILIVE] = candidate.bililive.model_dump(mode="json")
        if upload is not None:
            updates[_KEY_UPLOAD] = candidate.upload.model_dump(mode="json")
        if season is not None:
            updates[_KEY_SEASON] = candidate.season.model_dump(mode="json")
        if updates:
            self.store.set_settings_bulk(updates)
        return self.get_effective_config()

    def upsert_room(
        self,
        room: RoomConfig,
        *,
        strict_private_season: bool = True,
    ) -> AppConfig:
        """新增或更新单个白名单房间，强制校验跨房间共享合集凭证一致性。"""
        current = self.get_effective_config()
        next_rooms = [r.model_copy(deep=True) for r in current.rooms]
        replaced = False
        for idx, existing in enumerate(next_rooms):
            if existing.room_key == room.room_key:
                next_rooms[idx] = room.model_copy(deep=True)
                replaced = True
                break
        if not replaced:
            next_rooms.append(room.model_copy(deep=True))

        candidate = self._build_candidate_config(rooms=next_rooms)
        candidate.validate_business_rules(strict_private_season=strict_private_season)

        saved_room = candidate.find_room(room.platform, room.alias)
        assert saved_room is not None
        self.store.upsert_room_row(
            saved_room.platform,
            saved_room.alias,
            saved_room.model_dump(mode="json"),
        )
        return self.get_effective_config()

    def delete_room(self, platform: str, alias: str) -> bool:
        """从白名单中移除指定房间。"""
        return self.store.delete_room_row(platform.strip(), alias.strip())

    def replace_rooms(
        self,
        rooms: list[RoomConfig],
        *,
        strict_private_season: bool = True,
    ) -> AppConfig:
        """校验并整体替换白名单房间列表。"""
        candidate = self._build_candidate_config(rooms=rooms)
        candidate.validate_business_rules(strict_private_season=strict_private_season)
        self.store.replace_room_rows(
            [(r.platform, r.alias, r.model_dump(mode="json")) for r in candidate.rooms]
        )
        return self.get_effective_config()

    def export_backup(self, fmt: Literal["json", "toml"] = "json") -> str:
        """导出当前 SQLite 业务配置与房间列表（仅含凭证路径，绝不含密钥内容）。"""
        cfg = self.get_effective_config()
        payload = ConfigBackupPayload(
            app_runtime=AppRuntimeSettings(
                scan_interval_seconds=cfg.app.scan_interval_seconds,
                file_stable_seconds=cfg.app.file_stable_seconds,
            ),
            bililive=cfg.bililive,
            upload=cfg.upload,
            season=cfg.season,
            rooms=cfg.rooms,
        )
        if fmt == "toml":
            return dump_backup_toml(payload)
        return json.dumps(payload.model_dump(mode="json"), ensure_ascii=False, indent=2)

    def import_backup(
        self,
        content: str,
        fmt: Literal["json", "toml"] = "json",
        *,
        strict_private_season: bool = True,
    ) -> AppConfig:
        """校验并导入业务配置备份，原子覆盖写入 SQLite。"""
        raw = tomllib.loads(content) if fmt == "toml" else json.loads(content)

        # 兼容一期 app.toml 格式直接导入（带 [app] 而非 [app_runtime]）
        if isinstance(raw, dict) and "app" in raw and "app_runtime" not in raw:
            raw_app = raw.get("app") or {}
            raw = {
                "schema_version": 2,
                "app_runtime": {
                    "scan_interval_seconds": raw_app.get("scan_interval_seconds", 300),
                    "file_stable_seconds": raw_app.get("file_stable_seconds", 180),
                },
                "bililive": raw.get("bililive") or {},
                "upload": raw.get("upload"),
                "season": raw.get("season") or {},
                "rooms": raw.get("rooms") or [],
            }

        payload = ConfigBackupPayload.model_validate(raw)
        candidate = self._build_candidate_config(
            app_runtime=payload.app_runtime,
            bililive=payload.bililive,
            upload=payload.upload,
            season=payload.season,
            rooms=payload.rooms,
        )
        candidate.validate_business_rules(strict_private_season=strict_private_season)

        self.store.set_settings_bulk(
            {
                _KEY_APP_RUNTIME: payload.app_runtime.model_dump(mode="json"),
                _KEY_BILILIVE: candidate.bililive.model_dump(mode="json"),
                _KEY_UPLOAD: candidate.upload.model_dump(mode="json"),
                _KEY_SEASON: candidate.season.model_dump(mode="json"),
            }
        )
        self.store.replace_room_rows(
            [(r.platform, r.alias, r.model_dump(mode="json")) for r in candidate.rooms]
        )
        return self.get_effective_config()


def load_runtime_config(
    config_path: Path | str,
    *,
    allow_empty_rooms: bool = True,
) -> tuple[AppConfig, StateStore, ConfigStore]:
    """统一加载引导 TOML、初始化 SQLite 并返回当前热生效配置。

    Args:
        config_path: TOML 启动引导配置文件路径。
        allow_empty_rooms: 是否允许初始 TOML 中白名单房间为空。

    Returns:
        (当前生效 AppConfig, StateStore 实例, ConfigStore 实例)。
    """
    path = Path(config_path).expanduser().resolve()
    bootstrap = load_config(path, allow_empty_rooms=allow_empty_rooms)
    store = StateStore(bootstrap.app.db_path)
    cfg_store = ConfigStore(bootstrap, store, source_path=path)
    effective = cfg_store.get_effective_config()
    return effective, store, cfg_store
