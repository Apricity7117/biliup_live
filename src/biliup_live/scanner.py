"""安全录播目录扫描器。

职责边界：
- 仅遍历白名单 `{recordings_root}/{platform}/{alias}/videos/` 下的直接文件；
- 绝不触碰 `danmaku/`、`@eaDir`、脚本或非白名单房间；
- 忽略 `*.fix_p*.flv` 修复中间产物与临时文件；
- 按「录制时间戳 + 分段序号」自然正序排列；
- 同主名同时存在 `.mp4` 与 `.flv` 时去重优先 `.mp4`，并结合状态库防止残留 `.flv` 重复上传；
- 叠加静默窗口、最小碎片过滤、超大单文件告警跳过、以及 bililive-go 录制/后处理占用检查。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from biliup_live.bililive_client import BililiveActivitySnapshot
from biliup_live.config import AppConfig, RoomConfig
from biliup_live.db import StateStore, normalize_stem_key

logger = logging.getLogger(__name__)

# 允许扫描的视频扩展名白名单
ALLOWED_VIDEO_EXTS: frozenset[str] = frozenset({".mp4", ".flv"})

# bililive-go FLV 修复中间文件命名（如 xxx.fix_p001.flv）
_FIX_INTERMEDIATE_RE = re.compile(r"\.fix_p\d+\.flv$", re.IGNORECASE)

# 常见临时下载或转封装后缀
_TEMP_SUFFIXES: tuple[str, ...] = (".tmp", ".part", ".crdownload")

# bililive-go 默认文件名中的录制时间戳 [YYYY-MM-DD HH-MM-SS]
_TIMESTAMP_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2})[ T](\d{2}-\d{2}-\d{2})\]")

# 录播姬分段后缀 _PART000 / _PART001
_PART_SUFFIX_RE = re.compile(r"_PART(\d+)$", re.IGNORECASE)

# 多段修复输出尾部序号（如 ...]001 或 ..._001，排除时间戳方括号内部数字）
_TRAILING_SEG_RE = re.compile(r"(?:\]|[^\d])(\d{1,4})$")


@dataclass(frozen=True)
class CandidateVideo:
    """通过全部安全与规则过滤、等待投稿的单个录播文件。"""

    platform: str
    alias: str
    path: Path
    size_bytes: int
    recorded_at: datetime
    segment_index: int
    timestamp_from_mtime: bool = False

    @property
    def recorded_date_yymmdd(self) -> str:
        """返回用于新开稿件标题的 YYMMDD 日期串。"""
        return self.recorded_at.strftime("%y%m%d")

    @property
    def needs_remux(self) -> bool:
        """是否为需要先转封装的 FLV 文件。"""
        return self.path.suffix.lower() == ".flv"


@dataclass(frozen=True)
class SkippedFile:
    """被扫描器跳过的文件及原因。"""

    path: Path
    size_bytes: int
    reason: str
    persist_status: str | None = None


@dataclass
class RoomScanResult:
    """单个白名单房间的扫描结果汇总。"""

    platform: str
    alias: str
    videos_dir: Path
    room_recording: bool = False
    candidates: list[CandidateVideo] = field(default_factory=list)
    skipped: list[SkippedFile] = field(default_factory=list)


def is_ignored_filename(name: str) -> bool:
    """判断文件名是否属于应直接忽略的隐藏、临时或修复中间产物。"""
    if not name or name.startswith(".") or name == "@eaDir":
        return True
    lower = name.lower()
    if lower.endswith(_TEMP_SUFFIXES):
        return True
    if _FIX_INTERMEDIATE_RE.search(name):
        return True
    return Path(name).suffix.lower() not in ALLOWED_VIDEO_EXTS


def parse_recording_sort_info(path: Path, mtime: float) -> tuple[datetime, int, bool]:
    """从文件名提取录制时间与分段序号，无法提取时间戳时回退文件修改时间。

    Args:
        path: 视频文件路径。
        mtime: 文件最后修改时间戳（秒）。

    Returns:
        (录制时间, 分段序号, 是否回退使用了 mtime)。
    """
    stem = path.stem
    ts_match = _TIMESTAMP_RE.search(stem)
    if ts_match:
        date_part, time_part = ts_match.group(1), ts_match.group(2)
        try:
            recorded_at = datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H-%M-%S")
            from_mtime = False
        except ValueError:
            recorded_at = datetime.fromtimestamp(mtime)
            from_mtime = True
    else:
        recorded_at = datetime.fromtimestamp(mtime)
        from_mtime = True

    part_match = _PART_SUFFIX_RE.search(stem)
    if part_match:
        segment_index = int(part_match.group(1))
    else:
        # 仅在去掉所有 [...] 方括号段后的末尾查找纯数字段号，避免把时间戳数字误当段号
        after_last_bracket = stem.rsplit("]", maxsplit=1)[-1]
        seg_match = _TRAILING_SEG_RE.search(f"]{after_last_bracket}")
        segment_index = int(seg_match.group(1)) if seg_match else -1

    return recorded_at, segment_index, from_mtime


class RoomScanner:
    """白名单房间视频目录扫描器。"""

    def __init__(
        self,
        config: AppConfig,
        store: StateStore,
        *,
        now_fn: callable | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self._now_fn = now_fn or time.time

    def scan_room(
        self,
        room: RoomConfig,
        snapshot: BililiveActivitySnapshot | None = None,
        *,
        include_failed: bool = False,
        persist_skips: bool = True,
    ) -> RoomScanResult:
        """扫描单个白名单房间的 `videos/` 目录并返回合规排序后的候选列表。"""
        videos_dir = self.config.app.recordings_root / room.platform / room.alias / "videos"
        result = RoomScanResult(
            platform=room.platform,
            alias=room.alias,
            videos_dir=videos_dir,
        )

        if not videos_dir.is_dir():
            logger.debug("房间视频目录不存在，跳过: %s", videos_dir)
            return result

        if snapshot is not None and snapshot.is_room_recording(room.platform, room.alias):
            result.room_recording = True
            logger.info(
                "房间正在录制中，本轮跳过扫描以防误传: %s/%s",
                room.platform,
                room.alias,
            )
            return result

        raw_files: list[Path] = []
        for entry in videos_dir.iterdir():
            if not entry.is_file():
                continue
            if is_ignored_filename(entry.name):
                continue
            raw_files.append(entry)

        # 同主名 MP4 与 FLV 共存去重：存在成品 .mp4 时跳过同名 .flv
        mp4_stems: set[str] = {
            p.stem for p in raw_files if p.suffix.lower() == ".mp4"
        }

        now = float(self._now_fn())
        stable_seconds = self.config.app.file_stable_seconds
        min_bytes = self.config.min_file_size_bytes
        max_bytes = self.config.max_file_size_bytes

        candidates: list[CandidateVideo] = []
        for path in raw_files:
            try:
                stat = path.stat()
            except OSError as exc:
                logger.warning("读取文件状态失败，跳过 %s: %s", path, exc)
                continue

            size_bytes = stat.st_size
            stem_key = normalize_stem_key(room.platform, room.alias, path)

            # 1. 同目录已有同主名成品 .mp4，跳过同名 .flv
            if path.suffix.lower() == ".flv" and path.stem in mp4_stems:
                result.skipped.append(
                    SkippedFile(path, size_bytes, "duplicate_stem_with_mp4")
                )
                continue

            # 2. 检查数据库已有终态记录
            existing = self.store.get_file_task(path)
            if existing is not None:
                if existing.status == "uploaded":
                    result.skipped.append(SkippedFile(path, size_bytes, "already_uploaded"))
                    continue
                if (
                    existing.status
                    in {"skipped_oversize", "skipped_too_small", "skipped_duplicate_stem"}
                    and existing.file_size == size_bytes
                ):
                    result.skipped.append(SkippedFile(path, size_bytes, existing.status))
                    continue
                if existing.status == "failed" and not include_failed:
                    result.skipped.append(SkippedFile(path, size_bytes, "previously_failed"))
                    continue

            # 3. 检查历史已上传同主名记录（防止残留 FLV 在 MP4 上传删除后被重复转封装重传）
            if self.store.has_uploaded_stem(room.platform, room.alias, stem_key):
                result.skipped.append(
                    SkippedFile(
                        path,
                        size_bytes,
                        "skipped_duplicate_stem",
                        persist_status="skipped_duplicate_stem",
                    )
                )
                if persist_skips:
                    self.store.upsert_file_task(
                        path,
                        room.platform,
                        room.alias,
                        size_bytes,
                        "skipped_duplicate_stem",
                        last_error="同主名视频已上传，跳过残留文件",
                    )
                logger.info("跳过已上传同主名的残留文件: %s", path.name)
                continue

            # 4. bililive-go 后处理管道占用检查
            if snapshot is not None and snapshot.is_file_in_pipeline(
                path, room.platform, room.alias
            ):
                result.skipped.append(SkippedFile(path, size_bytes, "in_pipeline"))
                logger.info("文件正处于 bililive-go 后处理队列中，暂缓处理: %s", path.name)
                continue

            # 5. 文件静默窗口检查
            age_seconds = now - stat.st_mtime
            if age_seconds < stable_seconds:
                result.skipped.append(SkippedFile(path, size_bytes, "unstable_mtime"))
                logger.debug(
                    "文件尚未度过静默期 (%.0fs < %ds)，跳过: %s",
                    age_seconds,
                    stable_seconds,
                    path.name,
                )
                continue

            # 6. 最小体积碎片过滤
            if size_bytes < min_bytes:
                result.skipped.append(
                    SkippedFile(
                        path,
                        size_bytes,
                        "skipped_too_small",
                        persist_status="skipped_too_small",
                    )
                )
                if persist_skips:
                    self.store.upsert_file_task(
                        path,
                        room.platform,
                        room.alias,
                        size_bytes,
                        "skipped_too_small",
                        last_error=f"文件体积 {size_bytes} B 低于阈值 {min_bytes} B",
                    )
                logger.info(
                    "跳过断流碎片文件 (%.2f MB < %.2f MB): %s",
                    size_bytes / (1024 * 1024),
                    self.config.upload.min_file_size_mb,
                    path.name,
                )
                continue

            # 7. 超大单文件告警跳过（不做自动切片）
            if size_bytes > max_bytes:
                gib = size_bytes / (1024**3)
                err_msg = (
                    f"文件体积 {gib:.2f} GiB 超过单分 P 上限 "
                    f"{self.config.upload.max_file_size_gib:.2f} GiB，已跳过请人工处理"
                )
                result.skipped.append(
                    SkippedFile(
                        path,
                        size_bytes,
                        "skipped_oversize",
                        persist_status="skipped_oversize",
                    )
                )
                if persist_skips:
                    self.store.upsert_file_task(
                        path,
                        room.platform,
                        room.alias,
                        size_bytes,
                        "skipped_oversize",
                        last_error=err_msg,
                    )
                logger.warning(
                    "超大单文件告警 [%s/%s] %s: %s",
                    room.platform,
                    room.alias,
                    path.name,
                    err_msg,
                )
                continue

            recorded_at, segment_index, from_mtime = parse_recording_sort_info(path, stat.st_mtime)
            if from_mtime:
                logger.warning(
                    "文件名缺少 [YYYY-MM-DD HH-MM-SS] 时间戳，回退使用修改时间排序: %s",
                    path.name,
                )

            candidates.append(
                CandidateVideo(
                    platform=room.platform,
                    alias=room.alias,
                    path=path,
                    size_bytes=size_bytes,
                    recorded_at=recorded_at,
                    segment_index=segment_index,
                    timestamp_from_mtime=from_mtime,
                )
            )

        candidates.sort(
            key=lambda item: (item.recorded_at.timestamp(), item.segment_index, item.path.name)
        )
        result.candidates = candidates
        return result
