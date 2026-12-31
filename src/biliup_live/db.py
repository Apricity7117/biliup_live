"""SQLite 状态库：管理活跃稿件、文件上传状态机与异步合集队列。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

FileTaskStatus = Literal[
    "discovered",
    "remuxing",
    "uploading",
    "uploaded",
    "skipped_oversize",
    "skipped_too_small",
    "skipped_duplicate_stem",
    "failed",
]

SeasonTaskStatus = Literal["pending", "done", "failed"]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS alias_state (
    platform TEXT NOT NULL,
    alias TEXT NOT NULL,
    active_bvid TEXT,
    part_count INTEGER NOT NULL DEFAULT 0,
    last_synced_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (platform, alias)
);

CREATE TABLE IF NOT EXISTS file_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL,
    alias TEXT NOT NULL,
    stem_key TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    bvid TEXT,
    remuxed_path TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_file_tasks_room_stem
    ON file_tasks (platform, alias, stem_key, status);

CREATE INDEX IF NOT EXISTS idx_file_tasks_status
    ON file_tasks (status);

CREATE TABLE IF NOT EXISTS season_tasks (
    bvid TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    alias TEXT NOT NULL,
    season_id INTEGER,
    section_id INTEGER,
    season_name TEXT,
    section_title TEXT NOT NULL DEFAULT '正片',
    sort_mode TEXT NOT NULL DEFAULT 'tail',
    status TEXT NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_checked_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_season_tasks_status
    ON season_tasks (status);

CREATE TABLE IF NOT EXISTS runtime_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rooms (
    platform TEXT NOT NULL,
    alias TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (platform, alias)
);

CREATE TABLE IF NOT EXISTS archive_targets (
    archive_key TEXT PRIMARY KEY,
    scope_type TEXT NOT NULL DEFAULT 'room',
    platform TEXT,
    alias TEXT,
    season_id INTEGER,
    section_id INTEGER,
    season_name TEXT,
    section_title TEXT,
    active_bvid TEXT,
    part_count INTEGER NOT NULL DEFAULT 0,
    last_synced_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_archive_targets_scope
    ON archive_targets (scope_type, section_id);
"""


def _utc_now_iso() -> str:
    """返回 UTC ISO-8601 时间戳。"""
    return datetime.now(UTC).isoformat(timespec="seconds")


def normalize_stem_key(platform: str, alias: str, file_path: Path | str) -> str:
    """生成用于同主名 MP4/FLV 去重的规范化主名键。"""
    stem = Path(file_path).stem
    return f"{platform.strip()}/{alias.strip()}/{stem}"


@dataclass(frozen=True)
class AliasState:
    """房间当前活跃稿件状态（一期兼容模型）。"""

    platform: str
    alias: str
    active_bvid: str | None
    part_count: int
    last_synced_at: str | None
    updated_at: str


@dataclass(frozen=True)
class ArchiveTarget:
    """按归档键索引的活跃稿件状态（支持一对一与多对一共享合集）。"""

    archive_key: str
    scope_type: str
    platform: str | None
    alias: str | None
    season_id: int | None
    section_id: int | None
    season_name: str | None
    section_title: str | None
    active_bvid: str | None
    part_count: int
    last_synced_at: str | None
    updated_at: str


@dataclass(frozen=True)
class StoredRoomRow:
    """SQLite 中持久化的房间配置记录。"""

    platform: str
    alias: str
    sort_order: int
    config_json: str
    updated_at: str


@dataclass(frozen=True)
class FileTask:
    """单个录播文件的处理状态记录。"""

    id: int
    file_path: str
    platform: str
    alias: str
    stem_key: str
    file_size: int
    status: str
    bvid: str | None
    remuxed_path: str | None
    retry_count: int
    last_error: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class SeasonTask:
    """新开稿件异步入合集任务记录。"""

    bvid: str
    platform: str
    alias: str
    season_id: int | None
    section_id: int | None
    season_name: str | None
    section_title: str
    sort_mode: str
    status: str
    retry_count: int
    last_checked_at: str | None
    last_error: str | None
    created_at: str
    updated_at: str


class StateStore:
    """基于 SQLite（WAL 模式）的状态持久化仓储。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=10000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._transaction() as conn:
            conn.executescript(SCHEMA_SQL)
            self._migrate_legacy_alias_state(conn)

    @staticmethod
    def _migrate_legacy_alias_state(conn: sqlite3.Connection) -> None:
        """幂等将一期 alias_state 存量记录无损迁移至 archive_targets。"""
        rows = conn.execute(
            """
            SELECT platform, alias, active_bvid, part_count, last_synced_at, updated_at
            FROM alias_state
            """
        ).fetchall()
        for row in rows:
            archive_key = f"room:{row['platform']}/{row['alias']}"
            conn.execute(
                """
                INSERT OR IGNORE INTO archive_targets (
                    archive_key, scope_type, platform, alias,
                    season_id, section_id, season_name, section_title,
                    active_bvid, part_count, last_synced_at, updated_at
                )
                VALUES (?, 'room', ?, ?, NULL, NULL, NULL, NULL, ?, ?, ?, ?)
                """,
                (
                    archive_key,
                    row["platform"],
                    row["alias"],
                    row["active_bvid"],
                    row["part_count"],
                    row["last_synced_at"],
                    row["updated_at"],
                ),
            )

    # ------------------------------------------------------------------
    # runtime_settings 与 rooms 持久化操作
    # ------------------------------------------------------------------

    def get_setting(self, key: str) -> Any | None:
        """读取指定键的动态配置 JSON 对象，不存在时返回 None。"""
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT value_json FROM runtime_settings WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["value_json"])

    def set_setting(self, key: str, value: Any) -> None:
        """原子写入指定键的动态配置 JSON 对象。"""
        now = _utc_now_iso()
        payload = json.dumps(value, ensure_ascii=False)
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO runtime_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT (key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, payload, now),
            )

    def set_settings_bulk(self, items: dict[str, Any]) -> None:
        """在单个事务中批量写入多组动态配置。"""
        now = _utc_now_iso()
        with self._transaction() as conn:
            for key, value in items.items():
                payload = json.dumps(value, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT INTO runtime_settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT (key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (key, payload, now),
                )

    def list_room_rows(self) -> list[StoredRoomRow]:
        """按排序号与名称返回全部持久化房间配置记录。"""
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT platform, alias, sort_order, config_json, updated_at
                FROM rooms
                ORDER BY sort_order ASC, platform ASC, alias ASC
                """
            ).fetchall()
        return [StoredRoomRow(**dict(row)) for row in rows]

    def upsert_room_row(
        self,
        platform: str,
        alias: str,
        config_dict: dict[str, Any],
        *,
        sort_order: int | None = None,
    ) -> None:
        """新增或更新单个房间配置记录。"""
        now = _utc_now_iso()
        payload = json.dumps(config_dict, ensure_ascii=False)
        with self._transaction() as conn:
            if sort_order is None:
                existing = conn.execute(
                    "SELECT sort_order FROM rooms WHERE platform = ? AND alias = ?",
                    (platform, alias),
                ).fetchone()
                if existing is not None:
                    resolved_order = int(existing["sort_order"])
                else:
                    max_row = conn.execute(
                        "SELECT COALESCE(MAX(sort_order), -1) + 1 AS next_order FROM rooms"
                    ).fetchone()
                    resolved_order = int(max_row["next_order"])
            else:
                resolved_order = sort_order

            conn.execute(
                """
                INSERT INTO rooms (platform, alias, sort_order, config_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (platform, alias) DO UPDATE SET
                    sort_order = excluded.sort_order,
                    config_json = excluded.config_json,
                    updated_at = excluded.updated_at
                """,
                (platform, alias, resolved_order, payload, now),
            )

    def delete_room_row(self, platform: str, alias: str) -> bool:
        """删除指定房间配置记录，返回是否实际删除。"""
        with self._transaction() as conn:
            cur = conn.execute(
                "DELETE FROM rooms WHERE platform = ? AND alias = ?",
                (platform, alias),
            )
            return cur.rowcount > 0

    def replace_room_rows(self, room_dicts: list[tuple[str, str, dict[str, Any]]]) -> None:
        """在单个事务中完整替换房间配置表。"""
        now = _utc_now_iso()
        with self._transaction() as conn:
            conn.execute("DELETE FROM rooms")
            for idx, (platform, alias, config_dict) in enumerate(room_dicts):
                payload = json.dumps(config_dict, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT INTO rooms (platform, alias, sort_order, config_json, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (platform, alias, idx, payload, now),
                )

    # ------------------------------------------------------------------
    # archive_targets 操作（多对一共享合集与一对一统一活跃稿件仓储）
    # ------------------------------------------------------------------

    def get_archive_target(self, archive_key: str) -> ArchiveTarget | None:
        """按归档键读取活跃稿件状态。"""
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT archive_key, scope_type, platform, alias, season_id, section_id,
                       season_name, section_title, active_bvid, part_count,
                       last_synced_at, updated_at
                FROM archive_targets
                WHERE archive_key = ?
                """,
                (archive_key,),
            ).fetchone()
        return ArchiveTarget(**dict(row)) if row is not None else None

    def list_archive_targets(self) -> list[ArchiveTarget]:
        """列出全部活跃稿件归档状态记录。"""
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT archive_key, scope_type, platform, alias, season_id, section_id,
                       season_name, section_title, active_bvid, part_count,
                       last_synced_at, updated_at
                FROM archive_targets
                ORDER BY scope_type ASC, archive_key ASC
                """
            ).fetchall()
        return [ArchiveTarget(**dict(row)) for row in rows]

    def upsert_archive_target(
        self,
        archive_key: str,
        active_bvid: str | None,
        part_count: int,
        *,
        scope_type: str = "room",
        platform: str | None = None,
        alias: str | None = None,
        season_id: int | None = None,
        section_id: int | None = None,
        season_name: str | None = None,
        section_title: str | None = None,
        mark_synced: bool = False,
    ) -> ArchiveTarget:
        """新增或更新归档键对应的活跃稿件号与分 P 数，并同步兼容一期 alias_state。"""
        if part_count < 0:
            raise ValueError(f"分 P 数不能为负数: {part_count}")
        now = _utc_now_iso()
        synced_at = now if mark_synced else None
        if (
            scope_type == "room"
            and (platform is None or alias is None)
            and archive_key.startswith("room:")
            and "/" in archive_key[5:]
        ):
            p_part, a_part = archive_key[5:].split("/", 1)
            platform = platform or p_part
            alias = alias or a_part

        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO archive_targets (
                    archive_key, scope_type, platform, alias,
                    season_id, section_id, season_name, section_title,
                    active_bvid, part_count, last_synced_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (archive_key) DO UPDATE SET
                    scope_type = excluded.scope_type,
                    platform = COALESCE(excluded.platform, archive_targets.platform),
                    alias = COALESCE(excluded.alias, archive_targets.alias),
                    season_id = COALESCE(excluded.season_id, archive_targets.season_id),
                    section_id = COALESCE(excluded.section_id, archive_targets.section_id),
                    season_name = COALESCE(excluded.season_name, archive_targets.season_name),
                    section_title = COALESCE(
                        excluded.section_title, archive_targets.section_title
                    ),
                    active_bvid = excluded.active_bvid,
                    part_count = excluded.part_count,
                    last_synced_at = COALESCE(
                        excluded.last_synced_at, archive_targets.last_synced_at
                    ),
                    updated_at = excluded.updated_at
                """,
                (
                    archive_key,
                    scope_type,
                    platform,
                    alias,
                    season_id,
                    section_id,
                    season_name,
                    section_title,
                    active_bvid,
                    part_count,
                    synced_at,
                    now,
                ),
            )
            if scope_type == "room" and platform and alias:
                conn.execute(
                    """
                    INSERT INTO alias_state (
                        platform, alias, active_bvid, part_count, last_synced_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (platform, alias) DO UPDATE SET
                        active_bvid = excluded.active_bvid,
                        part_count = excluded.part_count,
                        last_synced_at = COALESCE(
                            excluded.last_synced_at, alias_state.last_synced_at
                        ),
                        updated_at = excluded.updated_at
                    """,
                    (platform, alias, active_bvid, part_count, synced_at, now),
                )

        target = self.get_archive_target(archive_key)
        assert target is not None
        return target

    def reset_archive_target(self, archive_key: str) -> bool:
        """清空指定归档键的活跃稿件锚点（下个视频将新开稿件）。"""
        existing = self.get_archive_target(archive_key)
        if existing is None:
            return False
        self.upsert_archive_target(
            archive_key,
            None,
            0,
            scope_type=existing.scope_type,
            platform=existing.platform,
            alias=existing.alias,
            season_id=existing.season_id,
            section_id=existing.section_id,
            season_name=existing.season_name,
            section_title=existing.section_title,
            mark_synced=True,
        )
        return True

    def migrate_archive_key(
        self,
        old_key: str,
        new_key: str,
        *,
        scope_type: str = "section",
        season_id: int | None = None,
        section_id: int | None = None,
        season_name: str | None = None,
        section_title: str | None = None,
    ) -> ArchiveTarget | None:
        """将旧归档键无损迁移为新归档键（目标键已存在时不覆盖）。"""
        if old_key == new_key:
            return self.get_archive_target(new_key)
        old = self.get_archive_target(old_key)
        if old is None:
            return self.get_archive_target(new_key)
        existing_new = self.get_archive_target(new_key)
        if existing_new is not None:
            return existing_new
        now = _utc_now_iso()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO archive_targets (
                    archive_key, scope_type, platform, alias,
                    season_id, section_id, season_name, section_title,
                    active_bvid, part_count, last_synced_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_key,
                    scope_type,
                    old.platform,
                    old.alias,
                    season_id if season_id is not None else old.season_id,
                    section_id if section_id is not None else old.section_id,
                    season_name if season_name is not None else old.season_name,
                    section_title if section_title is not None else old.section_title,
                    old.active_bvid,
                    old.part_count,
                    old.last_synced_at,
                    now,
                ),
            )
            conn.execute("DELETE FROM archive_targets WHERE archive_key = ?", (old_key,))
        return self.get_archive_target(new_key)

    # ------------------------------------------------------------------
    # alias_state 操作
    # ------------------------------------------------------------------

    def get_alias_state(self, platform: str, alias: str) -> AliasState | None:
        """读取指定平台与别名的活跃稿件状态。"""
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT platform, alias, active_bvid, part_count, last_synced_at, updated_at
                FROM alias_state
                WHERE platform = ? AND alias = ?
                """,
                (platform, alias),
            ).fetchone()
        if row is None:
            return None
        return AliasState(**dict(row))

    def list_alias_states(self) -> list[AliasState]:
        """列出所有已记录的房间活跃稿件状态。"""
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT platform, alias, active_bvid, part_count, last_synced_at, updated_at
                FROM alias_state
                ORDER BY platform, alias
                """
            ).fetchall()
        return [AliasState(**dict(row)) for row in rows]

    def upsert_alias_state(
        self,
        platform: str,
        alias: str,
        active_bvid: str | None,
        part_count: int,
        *,
        mark_synced: bool = False,
    ) -> AliasState:
        """新增或更新房间当前活跃稿件号与分 P 数（同步维护 archive_targets）。

        Args:
            platform: 直播平台名。
            alias: 房间别名。
            active_bvid: 当前活跃稿件 BVID（None 表示尚未建稿）。
            part_count: 当前已提交分 P 数量。
            mark_synced: 是否将本次更新时间同时记为最近线上校准时间。

        Returns:
            更新后的 AliasState 记录。
        """
        if part_count < 0:
            raise ValueError(f"分 P 数不能为负数: {part_count}")
        self.upsert_archive_target(
            f"room:{platform}/{alias}",
            active_bvid,
            part_count,
            scope_type="room",
            platform=platform,
            alias=alias,
            mark_synced=mark_synced,
        )
        state = self.get_alias_state(platform, alias)
        assert state is not None
        return state

    def sync_legacy_alias_mirror(
        self,
        platform: str,
        alias: str,
        active_bvid: str | None,
        part_count: int,
        *,
        mark_synced: bool = True,
    ) -> None:
        """仅同步写入一期 alias_state 镜像表，不影响 archive_targets 的独立房间键。"""
        now = _utc_now_iso()
        synced_at = now if mark_synced else None
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO alias_state (
                    platform, alias, active_bvid, part_count, last_synced_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (platform, alias) DO UPDATE SET
                    active_bvid = excluded.active_bvid,
                    part_count = excluded.part_count,
                    last_synced_at = COALESCE(
                        excluded.last_synced_at, alias_state.last_synced_at
                    ),
                    updated_at = excluded.updated_at
                """,
                (platform, alias, active_bvid, part_count, synced_at, now),
            )

    # ------------------------------------------------------------------
    # file_tasks 操作
    # ------------------------------------------------------------------

    def get_file_task(self, file_path: Path | str) -> FileTask | None:
        """按规范化文件路径查询文件任务记录。"""
        key = str(Path(file_path))
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT id, file_path, platform, alias, stem_key, file_size, status,
                       bvid, remuxed_path, retry_count, last_error, created_at, updated_at
                FROM file_tasks
                WHERE file_path = ?
                """,
                (key,),
            ).fetchone()
        return FileTask(**dict(row)) if row is not None else None

    def has_uploaded_stem(self, platform: str, alias: str, stem_key: str) -> bool:
        """检查同房间同主名视频是否已成功上传，防止残留同名 FLV 重复上传。"""
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT 1
                FROM file_tasks
                WHERE platform = ? AND alias = ? AND stem_key = ? AND status = 'uploaded'
                LIMIT 1
                """,
                (platform, alias, stem_key),
            ).fetchone()
        return row is not None

    def upsert_file_task(
        self,
        file_path: Path | str,
        platform: str,
        alias: str,
        file_size: int,
        status: FileTaskStatus,
        *,
        bvid: str | None = None,
        remuxed_path: str | None = None,
        last_error: str | None = None,
        increment_retry: bool = False,
    ) -> FileTask:
        """插入或更新单个视频文件的状态记录（幂等）。"""
        key = str(Path(file_path))
        stem_key = normalize_stem_key(platform, alias, key)
        now = _utc_now_iso()
        retry_delta = 1 if increment_retry else 0
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO file_tasks (
                    file_path, platform, alias, stem_key, file_size, status,
                    bvid, remuxed_path, retry_count, last_error, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (file_path) DO UPDATE SET
                    file_size = excluded.file_size,
                    status = excluded.status,
                    bvid = COALESCE(excluded.bvid, file_tasks.bvid),
                    remuxed_path = COALESCE(excluded.remuxed_path, file_tasks.remuxed_path),
                    retry_count = file_tasks.retry_count + ?,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    platform,
                    alias,
                    stem_key,
                    file_size,
                    status,
                    bvid,
                    remuxed_path,
                    retry_delta,
                    last_error,
                    now,
                    now,
                    retry_delta,
                ),
            )
        task = self.get_file_task(key)
        assert task is not None
        return task

    def list_file_tasks(
        self,
        *,
        status: str | None = None,
        platform: str | None = None,
        alias: str | None = None,
        limit: int = 200,
    ) -> list[FileTask]:
        """按可选条件查询文件任务列表。"""
        clauses: list[str] = []
        params: list[object] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if platform is not None:
            clauses.append("platform = ?")
            params.append(platform)
        if alias is not None:
            clauses.append("alias = ?")
            params.append(alias)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._transaction() as conn:
            rows = conn.execute(
                f"""
                SELECT id, file_path, platform, alias, stem_key, file_size, status,
                       bvid, remuxed_path, retry_count, last_error, created_at, updated_at
                FROM file_tasks
                {where}
                ORDER BY updated_at DESC, id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [FileTask(**dict(row)) for row in rows]

    def reset_failed_tasks(
        self,
        *,
        platform: str | None = None,
        alias: str | None = None,
        task_id: int | None = None,
    ) -> int:
        """将失败状态的文件任务重置为待发现状态，供下一轮重新执行。"""
        clauses = ["status = 'failed'"]
        params: list[object] = [_utc_now_iso()]
        if platform is not None:
            clauses.append("platform = ?")
            params.append(platform)
        if alias is not None:
            clauses.append("alias = ?")
            params.append(alias)
        if task_id is not None:
            clauses.append("id = ?")
            params.append(task_id)
        with self._transaction() as conn:
            cur = conn.execute(
                f"""
                UPDATE file_tasks
                SET status = 'discovered', last_error = NULL, updated_at = ?
                WHERE {' AND '.join(clauses)}
                """,
                params,
            )
            return cur.rowcount

    def reset_season_task(self, bvid: str) -> SeasonTask | None:
        """将失败的合集任务重新置为 pending 供下一轮重试。"""
        now = _utc_now_iso()
        with self._transaction() as conn:
            conn.execute(
                """
                UPDATE season_tasks
                SET status = 'pending', last_error = NULL, last_checked_at = NULL, updated_at = ?
                WHERE bvid = ? AND status != 'done'
                """,
                (now, bvid),
            )
        return self.get_season_task(bvid)

    # ------------------------------------------------------------------
    # season_tasks 操作
    # ------------------------------------------------------------------

    def get_season_task(self, bvid: str) -> SeasonTask | None:
        """按稿件 BVID 查询合集任务。"""
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT bvid, platform, alias, season_id, section_id, season_name,
                       section_title, sort_mode, status, retry_count, last_checked_at,
                       last_error, created_at, updated_at
                FROM season_tasks
                WHERE bvid = ?
                """,
                (bvid,),
            ).fetchone()
        return SeasonTask(**dict(row)) if row is not None else None

    def enqueue_season_task(
        self,
        *,
        bvid: str,
        platform: str,
        alias: str,
        season_id: int | None,
        section_id: int | None,
        season_name: str | None,
        section_title: str = "正片",
        sort_mode: str = "tail",
    ) -> SeasonTask:
        """登记新开稿件的异步入合集任务（已完成的稿件不会被重置）。"""
        now = _utc_now_iso()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO season_tasks (
                    bvid, platform, alias, season_id, section_id, season_name,
                    section_title, sort_mode, status, retry_count, last_checked_at,
                    last_error, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, NULL, NULL, ?, ?)
                ON CONFLICT (bvid) DO UPDATE SET
                    season_id = COALESCE(excluded.season_id, season_tasks.season_id),
                    section_id = COALESCE(excluded.section_id, season_tasks.section_id),
                    season_name = COALESCE(excluded.season_name, season_tasks.season_name),
                    section_title = excluded.section_title,
                    sort_mode = excluded.sort_mode,
                    updated_at = excluded.updated_at
                WHERE season_tasks.status != 'done'
                """,
                (
                    bvid,
                    platform,
                    alias,
                    season_id,
                    section_id,
                    season_name,
                    section_title,
                    sort_mode,
                    now,
                    now,
                ),
            )
        task = self.get_season_task(bvid)
        assert task is not None
        return task

    def list_season_tasks(self, *, status: str | None = None) -> list[SeasonTask]:
        """列出合集任务（可按状态筛选）。"""
        with self._transaction() as conn:
            if status is not None:
                rows = conn.execute(
                    """
                    SELECT bvid, platform, alias, season_id, section_id, season_name,
                           section_title, sort_mode, status, retry_count, last_checked_at,
                           last_error, created_at, updated_at
                    FROM season_tasks
                    WHERE status = ?
                    ORDER BY created_at ASC
                    """,
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT bvid, platform, alias, season_id, section_id, season_name,
                           section_title, sort_mode, status, retry_count, last_checked_at,
                           last_error, created_at, updated_at
                    FROM season_tasks
                    ORDER BY created_at ASC
                    """
                ).fetchall()
        return [SeasonTask(**dict(row)) for row in rows]

    def update_season_task(
        self,
        bvid: str,
        *,
        status: SeasonTaskStatus,
        season_id: int | None = None,
        section_id: int | None = None,
        last_error: str | None = None,
        increment_retry: bool = False,
    ) -> SeasonTask | None:
        """更新合集任务执行状态与最近检查时间。"""
        now = _utc_now_iso()
        retry_delta = 1 if increment_retry else 0
        with self._transaction() as conn:
            conn.execute(
                """
                UPDATE season_tasks
                SET status = ?,
                    season_id = COALESCE(?, season_id),
                    section_id = COALESCE(?, section_id),
                    retry_count = retry_count + ?,
                    last_checked_at = ?,
                    last_error = ?,
                    updated_at = ?
                WHERE bvid = ?
                """,
                (status, season_id, section_id, retry_delta, now, last_error, now, bvid),
            )
        return self.get_season_task(bvid)
