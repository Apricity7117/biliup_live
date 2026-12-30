"""bililive-go 只读 HTTP 探活客户端。

严格避免调用无参全量 `/api/pipeline/tasks`，先查 `/api/pipeline/tasks/stats`，
仅当存在运行中或排队中任务时才按 status 过滤拉取。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import httpx


class BililiveUnavailableError(RuntimeError):
    """bililive-go 接口不可达或返回异常响应。"""


@dataclass(frozen=True)
class BililiveInfo:
    """bililive-go /api/info 版本与运行环境信息。"""

    app_name: str
    app_version: str
    git_hash: str = ""
    is_docker: bool = False


@dataclass(frozen=True)
class LiveRoomStatus:
    """bililive-go /api/lives 单个直播间实时状态。"""

    live_id: str
    platform_cn_name: str
    host_name: str
    nick_name: str
    listening: bool
    recording: bool
    recording_preparing: bool = False
    initializing: bool = False

    @property
    def is_busy_recording(self) -> bool:
        """房间是否处于录制中、准备录制或初始化状态。"""
        return self.recording or self.recording_preparing or self.initializing

    @property
    def effective_alias(self) -> str:
        """优先返回固化别名 nick_name，未设置时回退 host_name。"""
        return self.nick_name.strip() or self.host_name.strip()


@dataclass(frozen=True)
class PipelineStats:
    """bililive-go /api/pipeline/tasks/stats 统计摘要。"""

    max_concurrent: int = 0
    running_count: int = 0
    pending_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    cancelled_count: int = 0


@dataclass(frozen=True)
class BililiveActivitySnapshot:
    """单轮扫描所需的 bililive-go 活跃录制与后处理占用快照。"""

    recording_room_keys: frozenset[tuple[str, str]] = field(default_factory=frozenset)
    active_file_paths: frozenset[str] = field(default_factory=frozenset)
    active_rel_suffixes: frozenset[str] = field(default_factory=frozenset)
    active_stems: frozenset[tuple[str, str, str]] = field(default_factory=frozenset)
    active_filenames: frozenset[str] = field(default_factory=frozenset)
    running_pipeline_count: int = 0
    pending_pipeline_count: int = 0

    def is_room_recording(self, platform: str, alias: str) -> bool:
        """判断指定「平台 + 别名」房间是否正在录制或初始化。"""
        return (platform.strip(), alias.strip()) in self.recording_room_keys

    def is_file_in_pipeline(self, file_path: Path, platform: str, alias: str) -> bool:
        """判断指定视频文件或其同主名文件是否正处于 bililive-go 后处理管道中。"""
        normalized = _normalize_path_str(str(file_path))
        if normalized in self.active_file_paths:
            return True

        rel_suffix = f"{platform.strip()}/{alias.strip()}/videos/{file_path.name}"
        if rel_suffix in self.active_rel_suffixes:
            return True

        if (platform.strip(), alias.strip(), file_path.stem) in self.active_stems:
            return True

        return file_path.name in self.active_filenames


def _normalize_path_str(raw: str) -> str:
    """将路径分隔符统一为正斜杠并去除多余尾部斜杠。"""
    cleaned = raw.replace("\\", "/").strip()
    if not cleaned:
        return ""
    return str(PurePosixPath(cleaned))


def _map_remote_path(raw_path: str, prefix_from: str, local_root: Path) -> str:
    """按配置的前缀映射规则将 bililive-go 容器路径映射为本机路径。"""
    normalized = _normalize_path_str(raw_path)
    if not normalized or not prefix_from.strip():
        return normalized

    norm_from = _normalize_path_str(prefix_from)
    norm_to = _normalize_path_str(str(local_root))
    if normalized == norm_from:
        return norm_to
    if normalized.startswith(f"{norm_from}/"):
        suffix = normalized[len(norm_from) :]
        return f"{norm_to}{suffix}"
    return normalized


def _extract_rel_videos_parts(raw_path: str) -> tuple[str, str, str] | None:
    """提取路径中的 (platform, alias, filename) 三元组（匹配 .../videos/file）。"""
    parts = PurePosixPath(_normalize_path_str(raw_path)).parts
    for idx in range(len(parts) - 1, 1, -1):
        if parts[idx - 1] == "videos" and idx >= 3:
            return (parts[idx - 3], parts[idx - 2], parts[idx])
    return None


def _collect_task_paths(task: dict[str, Any]) -> list[str]:
    """从单条 PipelineTask JSON 中提取所有关联文件路径。"""
    paths: list[str] = []
    for key in ("initial_files", "current_files"):
        for item in task.get(key) or []:
            if isinstance(item, dict):
                for field_name in ("path", "source_path"):
                    val = item.get(field_name)
                    if isinstance(val, str) and val.strip():
                        paths.append(val.strip())

    for stage in task.get("stage_results") or []:
        if not isinstance(stage, dict):
            continue
        for key in ("input_files", "output_files"):
            for item in stage.get(key) or []:
                if isinstance(item, dict):
                    for field_name in ("path", "source_path"):
                        val = item.get(field_name)
                        if isinstance(val, str) and val.strip():
                            paths.append(val.strip())
    return paths


class BililiveClient:
    """bililive-go 只读 HTTP 客户端。"""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 10.0,
        path_prefix_from: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.path_prefix_from = path_prefix_from.strip()
        self._external_client = client

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}{path}"
        try:
            if self._external_client is not None:
                resp = self._external_client.get(url, params=params, timeout=self.timeout_seconds)
            else:
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    resp = client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            raise BililiveUnavailableError(f"请求 bililive-go 接口 {url} 失败: {exc}") from exc

    def get_info(self) -> BililiveInfo:
        """获取 bililive-go 版本与运行环境信息。"""
        data = self._get_json("/api/info")
        if not isinstance(data, dict):
            raise BililiveUnavailableError(f"/api/info 返回非对象结构: {type(data).__name__}")
        return BililiveInfo(
            app_name=str(data.get("app_name") or "bililive-go"),
            app_version=str(data.get("app_version") or ""),
            git_hash=str(data.get("git_hash") or ""),
            is_docker=bool(data.get("is_docker", False)),
        )

    def get_lives(self) -> list[LiveRoomStatus]:
        """获取全部直播间当前监听与录制状态。"""
        data = self._get_json("/api/lives")
        if not isinstance(data, list):
            raise BililiveUnavailableError(f"/api/lives 返回非列表结构: {type(data).__name__}")
        rooms: list[LiveRoomStatus] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            platform = str(item.get("platform_cn_name") or item.get("live_name") or "").strip()
            rooms.append(
                LiveRoomStatus(
                    live_id=str(item.get("id") or ""),
                    platform_cn_name=platform,
                    host_name=str(item.get("host_name") or "").strip(),
                    nick_name=str(item.get("nick_name") or "").strip(),
                    listening=bool(item.get("listening", False)),
                    recording=bool(item.get("recording", False)),
                    recording_preparing=bool(item.get("recording_preparing", False)),
                    initializing=bool(item.get("initializing", False)),
                )
            )
        return rooms

    def get_pipeline_stats(self) -> PipelineStats:
        """获取后处理管道任务统计（轻量级瞬时接口）。"""
        data = self._get_json("/api/pipeline/tasks/stats")
        if not isinstance(data, dict):
            raise BililiveUnavailableError(
                f"/api/pipeline/tasks/stats 返回非对象结构: {type(data).__name__}"
            )
        return PipelineStats(
            max_concurrent=int(data.get("max_concurrent") or 0),
            running_count=int(data.get("running_count") or 0),
            pending_count=int(data.get("pending_count") or 0),
            completed_count=int(data.get("completed_count") or 0),
            failed_count=int(data.get("failed_count") or 0),
            cancelled_count=int(data.get("cancelled_count") or 0),
        )

    def list_pipeline_tasks_by_status(self, status: str) -> list[dict[str, Any]]:
        """按状态筛选拉取后处理管道任务（严禁无参全量拉取）。"""
        if status not in {"running", "pending"}:
            raise ValueError(f"仅允许按 running 或 pending 筛选管道任务: {status}")
        data = self._get_json("/api/pipeline/tasks", params={"status": status})
        if not isinstance(data, list):
            raise BililiveUnavailableError(
                f"/api/pipeline/tasks?status={status} 返回非列表结构: {type(data).__name__}"
            )
        return [item for item in data if isinstance(item, dict)]

    def fetch_activity_snapshot(self, local_recordings_root: Path) -> BililiveActivitySnapshot:
        """汇总当前正在录制房间与处于后处理管道中的文件快照。

        Args:
            local_recordings_root: 本服务侧的录播根目录路径，用于前缀映射。

        Returns:
            包含活跃录制房间与活跃管道文件的快照对象。
        """
        lives = self.get_lives()
        recording_keys: set[tuple[str, str]] = set()
        for room in lives:
            if not room.is_busy_recording:
                continue
            if room.effective_alias:
                recording_keys.add((room.platform_cn_name, room.effective_alias))
            if room.host_name:
                recording_keys.add((room.platform_cn_name, room.host_name))

        stats = self.get_pipeline_stats()
        active_tasks: list[dict[str, Any]] = []
        if stats.running_count > 0:
            active_tasks.extend(self.list_pipeline_tasks_by_status("running"))
        if stats.pending_count > 0:
            active_tasks.extend(self.list_pipeline_tasks_by_status("pending"))

        active_paths: set[str] = set()
        active_rel_suffixes: set[str] = set()
        active_stems: set[tuple[str, str, str]] = set()
        active_filenames: set[str] = set()

        for task in active_tasks:
            record_info = task.get("record_info") or {}
            task_platform = str(record_info.get("platform") or "").strip()
            for raw_path in _collect_task_paths(task):
                mapped = _map_remote_path(raw_path, self.path_prefix_from, local_recordings_root)
                if mapped:
                    active_paths.add(mapped)
                parsed_rel = _extract_rel_videos_parts(raw_path)
                if parsed_rel is not None:
                    rel_platform, rel_alias, rel_name = parsed_rel
                    active_rel_suffixes.add(f"{rel_platform}/{rel_alias}/videos/{rel_name}")
                    active_stems.add((rel_platform, rel_alias, Path(rel_name).stem))
                else:
                    # 路径无法拆出 videos 结构时，退回按文件名匹配防御
                    basename = PurePosixPath(_normalize_path_str(raw_path)).name
                    if basename:
                        active_filenames.add(basename)
                        if task_platform:
                            host = str(record_info.get("host_name") or "").strip()
                            if host:
                                active_stems.add((task_platform, host, Path(basename).stem))

        return BililiveActivitySnapshot(
            recording_room_keys=frozenset(recording_keys),
            active_file_paths=frozenset(active_paths),
            active_rel_suffixes=frozenset(active_rel_suffixes),
            active_stems=frozenset(active_stems),
            active_filenames=frozenset(active_filenames),
            running_pipeline_count=stats.running_count,
            pending_pipeline_count=stats.pending_count,
        )
