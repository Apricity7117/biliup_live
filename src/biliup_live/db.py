"""SQLite 状态库：管理活跃稿件、文件上传状态机与异步合集队列。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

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
    """房间当前活跃稿件状态。"""

    platform: str
    alias: str
    active_bvid: str | None
    part_count: int
    last_synced_at: str | None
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
        """新增或更新房间当前活跃稿件号与分 P 数。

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
                    last_synced_at = COALESCE(excluded.last_synced_at, alias_state.last_synced_at),
                    updated_at = excluded.updated_at
                """,
                (platform, alias, active_bvid, part_count, synced_at, now),
            )
        state = self.get_alias_state(platform, alias)
        assert state is not None
        return state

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
