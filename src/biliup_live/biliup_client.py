"""Rust 版 biliup CLI 结构化 JSON 封装与错误分类器。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

BiliupErrorKind = Literal[
    "rate_limit",
    "line",
    "auth_expired",
    "duplicate",
    "not_found",
    "other",
]


@dataclass(frozen=True)
class CliResult:
    """biliup 子进程原始输出。"""

    returncode: int
    stdout: str
    stderr: str


CliRunner = Callable[[list[str]], CliResult]


def _default_cli_runner(cmd: list[str]) -> CliResult:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return CliResult(proc.returncode, proc.stdout or "", proc.stderr or "")


class BiliupCommandError(RuntimeError):
    """biliup 命令执行失败及错误分类载体。"""

    def __init__(
        self,
        message: str,
        *,
        kind: BiliupErrorKind,
        exit_code: int,
        error_code: str = "",
        raw_output: str = "",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.exit_code = exit_code
        self.error_code = error_code
        self.raw_output = raw_output
        self.retryable = retryable


@dataclass(frozen=True)
class UploadResult:
    """新建投稿成功返回结果。"""

    bvid: str
    aid: int | None
    videos_count: int
    raw: dict[str, Any]


@dataclass(frozen=True)
class AppendResult:
    """追加分 P 成功返回结果。"""

    vid: str
    appended: int
    total_parts: int
    raw: dict[str, Any]


@dataclass(frozen=True)
class VideoStatus:
    """稿件审核状态与线上分 P 数量。"""

    bvid: str
    aid: int
    title: str
    state: int
    state_desc: str
    videos_count: int
    reject_reason: str = ""

    @property
    def is_approved(self) -> bool:
        """稿件是否已过审开放浏览（state == 0）。"""
        return self.state == 0


@dataclass(frozen=True)
class SeasonSectionSummary:
    """合集内单个小节摘要。"""

    id: int
    title: str
    season_id: int | None = None


@dataclass(frozen=True)
class SeasonSummary:
    """单个合集及其小节列表。"""

    id: int
    title: str
    sections: tuple[SeasonSectionSummary, ...]


@dataclass(frozen=True)
class SeasonEpisode:
    """合集小节内的单条稿件记录。"""

    id: int
    aid: int
    bvid: str
    title: str


@dataclass(frozen=True)
class SeasonSectionDetail:
    """合集小节详情（含全部已收录稿件）。"""

    id: int
    title: str
    season_id: int | None
    episodes: tuple[SeasonEpisode, ...]


@dataclass(frozen=True)
class VideoCategory:
    """B 站投稿分区项（对应 biliup video categories）。"""

    id: int
    name: str
    desc: str
    parent_id: int
    parent_name: str


@dataclass(frozen=True)
class ArchiveSummary:
    """账号名下单条投稿摘要（对应 biliup video list）。"""

    aid: int
    bvid: str
    title: str
    cover: str
    state: int
    state_desc: str
    ctime: int
    ptime: int


@dataclass(frozen=True)
class ArchivePage:
    """账号投稿分页列表。"""

    total: int
    total_pages: int
    archives: tuple[ArchiveSummary, ...]


@dataclass(frozen=True)
class AuthStatus:
    """脱敏后的 B 站账号登录态信息（对应 biliup auth status）。"""

    logged_in: bool
    status: str
    uid: int | None
    nickname: str
    level: int | None
    online_verified: bool
    expires_at: str | None
    verify_note: str


def parse_json_envelope(stdout: str) -> dict[str, Any] | None:
    """从 biliup --json 输出中提取 JSON 包络对象。

    兼容前后混入进度条或警告日志行的场景。
    """
    stripped = stdout.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 若 stdout 前部夹杂非 JSON 日志行，自底向上尝试定位最后一个 JSON 对象起始位置
    decoder = json.JSONDecoder()
    idx = stripped.rfind("{")
    while idx != -1:
        try:
            obj, end_offset = decoder.raw_decode(stripped[idx:])
            if isinstance(obj, dict) and not stripped[idx + end_offset :].strip():
                return obj
        except json.JSONDecodeError:
            pass
        idx = stripped.rfind("{", 0, idx)
    return None


def classify_biliup_error(
    exit_code: int,
    error_code: str,
    combined_text: str,
) -> BiliupErrorKind:
    """结合退出码、结构化错误码与错误文本对 biliup 失败原因分类。

    限流判定优先级必须高于线路故障：601 限流输出常包含 after retries 字样。
    """
    code_upper = error_code.strip().upper()
    text_lower = combined_text.lower()

    # 1. 账号/风控限流优先判定
    rate_limit_markers = (
        "code: 601",
        "code=601",
        "\"code\": 601",
        "\"code\":601",
        "error (601)",
        "您上传视频过快",
        "上传视频过快",
        "code: -412",
        "code: -352",
        "code: -509",
        "http 412",
        "http 429",
    )
    if code_upper == "RATE_LIMITED" or any(marker in text_lower for marker in rate_limit_markers):
        return "rate_limit"

    # 2. 登录态失效或缺失凭证
    auth_markers = (
        "auth_required",
        "auth_expired",
        "bili_jct",
        "cookie",
        "重新登录",
        "登录态",
        "code: -101",
        "code: -111",
    )
    if (
        exit_code == 3
        or code_upper in {"AUTH_REQUIRED", "AUTH_EXPIRED"}
        or any(marker in text_lower for marker in auth_markers)
    ):
        return "auth_expired"

    # 3. 重复投稿 / 冲突
    if exit_code == 7 or code_upper in {"DUPLICATE_SUBMISSION", "CONFLICT"}:
        return "duplicate"

    # 4. 线路 / 网络 / 证书故障
    line_markers = (
        "certificate expired",
        "invalid peer certificate",
        "error sending request for url (https://upos-",
        "upos-",
        "tls",
        "connection reset",
        "connection refused",
        "broken pipe",
        "timed out",
        "timeout",
        "dns error",
    )
    if code_upper in {"NETWORK_ERROR", "TIMEOUT"} or any(
        marker in text_lower for marker in line_markers
    ):
        return "line"

    # 5. 资源不存在
    if exit_code == 5 or code_upper == "NOT_FOUND":
        return "not_found"

    # 6. 若 biliup 返回退出码 6（可重试瞬时错误）且未命中特定线路特征，归类为线路瞬时故障
    if exit_code == 6:
        return "line"

    return "other"


class BiliupClient:
    """Rust 版 biliup CLI 的结构化 Python 适配客户端。"""

    def __init__(
        self,
        biliup_bin: str = "biliup",
        *,
        runner: CliRunner | None = None,
    ) -> None:
        self.biliup_bin = biliup_bin
        self._runner = runner or _default_cli_runner

    def get_version(self) -> str:
        """获取本地 biliup CLI 版本输出。"""
        try:
            res = self._runner([self.biliup_bin, "--version"])
        except OSError as exc:
            raise BiliupCommandError(
                f"无法执行 biliup ({self.biliup_bin}): {exc}",
                kind="other",
                exit_code=-1,
            ) from exc
        combined = f"{res.stdout}\n{res.stderr}".strip()
        if res.returncode != 0 or not combined:
            raise BiliupCommandError(
                f"获取 biliup 版本失败（退出码 {res.returncode}）: {combined}",
                kind="other",
                exit_code=res.returncode,
                raw_output=combined,
            )
        return combined.splitlines()[0].strip()

    def _run_json(self, args: list[str]) -> Any:
        cmd = [self.biliup_bin, *args]
        try:
            res = self._runner(cmd)
        except OSError as exc:
            raise BiliupCommandError(
                f"无法启动 biliup 子进程: {exc}",
                kind="other",
                exit_code=-1,
            ) from exc

        envelope = parse_json_envelope(res.stdout)
        combined = "\n".join(part for part in (res.stdout.strip(), res.stderr.strip()) if part)

        if res.returncode == 0 and envelope is not None and envelope.get("success") is True:
            return envelope.get("data")

        error_code = ""
        error_msg = ""
        retryable = False
        if envelope is not None and isinstance(envelope.get("error"), dict):
            err_obj = envelope["error"]
            error_code = str(err_obj.get("code") or "")
            error_msg = str(err_obj.get("message") or "")
            retryable = bool(err_obj.get("retryable", False))

        if not error_msg:
            error_msg = combined[-500:] if combined else f"biliup 退出码 {res.returncode}"

        kind = classify_biliup_error(res.returncode, error_code, f"{error_msg}\n{combined}")
        raise BiliupCommandError(
            error_msg,
            kind=kind,
            exit_code=res.returncode,
            error_code=error_code,
            raw_output=combined,
            retryable=retryable or kind in {"rate_limit", "line"},
        )

    def upload_video(
        self,
        cookie: Path,
        video_path: Path,
        *,
        title: str,
        tid: int,
        copyright_type: int,
        tags: list[str] | tuple[str, ...],
        source: str,
        desc: str,
        cover: Path | None = None,
        is_only_self: bool = False,
        line: str | None = None,
        limit: int = 3,
        submit: str | None = None,
        tid_v2: int | None = None,
        dynamic: str | None = None,
        dtime: int | None = None,
        no_reprint: bool = False,
        dolby: bool = False,
        lossless_music: bool = False,
        charging_pay: bool = False,
        up_selection_reply: bool = False,
        up_close_reply: bool = False,
        up_close_danmu: bool = False,
    ) -> UploadResult:
        """上传单个视频文件并创建新稿件。"""
        args = [
            "--json",
            "--no-interactive",
            "--yes",
            "-u",
            str(cookie),
            "video",
            "upload",
            "--title",
            title,
            "--tid",
            str(tid),
            "--copyright",
            str(copyright_type),
            "--source",
            source,
            "--tag",
            ",".join(tags),
            "--desc",
            desc,
            "--limit",
            str(limit),
        ]
        if tid_v2 is not None:
            args.extend(["--tid-v2", str(tid_v2)])
        if dynamic:
            args.extend(["--dynamic", dynamic])
        if dtime is not None:
            args.extend(["--dtime", str(dtime)])
        if cover is not None:
            args.extend(["--cover", str(cover)])
        if is_only_self:
            args.extend(["--is-only-self", "1"])
        if no_reprint and copyright_type == 1:
            args.extend(["--no-reprint", "1"])
        if dolby:
            args.extend(["--dolby", "1"])
        if lossless_music:
            args.extend(["--hires", "1"])
        if charging_pay:
            args.extend(["--charging-pay", "1"])
        if submit == "app":
            if up_selection_reply:
                args.append("--up-selection-reply")
            if up_close_reply:
                args.append("--up-close-reply")
            if up_close_danmu:
                args.append("--up-close-danmu")
        if line and line != "auto":
            args.extend(["--line", line])
        if submit:
            args.extend(["--submit", submit])
        args.append(str(video_path))

        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"video upload 返回异常数据结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        bvid = str(data.get("bvid") or "").strip()
        if not bvid or bvid == "-":
            raise BiliupCommandError(
                f"video upload 响应缺少有效 bvid: {data!r}",
                kind="other",
                exit_code=1,
            )
        aid_raw = data.get("aid")
        aid = int(aid_raw) if isinstance(aid_raw, int) else None
        videos_count = int(data.get("videos_count") or 1)
        return UploadResult(bvid=bvid, aid=aid, videos_count=videos_count, raw=data)

    def append_video(
        self,
        cookie: Path,
        bvid: str,
        video_path: Path,
        *,
        line: str | None = None,
        limit: int = 3,
        submit: str | None = None,
    ) -> AppendResult:
        """向已有稿件追加单个视频分 P。"""
        args = [
            "--json",
            "--no-interactive",
            "--yes",
            "-u",
            str(cookie),
            "video",
            "append",
            bvid,
            "--limit",
            str(limit),
        ]
        if line and line != "auto":
            args.extend(["--line", line])
        if submit:
            args.extend(["--submit", submit])
        args.append(str(video_path))

        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"video append 返回异常数据结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        return AppendResult(
            vid=str(data.get("vid") or bvid),
            appended=int(data.get("appended") or 1),
            total_parts=int(data.get("total_parts") or 0),
            raw=data,
        )

    def get_video_status(self, cookie: Path, bvid: str) -> VideoStatus:
        """查询稿件当前审核状态与线上分 P 数量。"""
        args = [
            "--json",
            "--no-interactive",
            "-u",
            str(cookie),
            "video",
            "status",
            bvid,
        ]
        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"video status 返回异常数据结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        return VideoStatus(
            bvid=str(data.get("bvid") or bvid),
            aid=int(data.get("aid") or 0),
            title=str(data.get("title") or ""),
            state=int(data.get("state") if data.get("state") is not None else -1),
            state_desc=str(data.get("state_desc") or ""),
            videos_count=int(data.get("videos_count") or 0),
            reject_reason=str(data.get("reject_reason") or ""),
        )

    def list_seasons(self, cookie: Path) -> list[SeasonSummary]:
        """列出当前账号名下全部合集及其小节摘要。"""
        args = ["--json", "--no-interactive", "-u", str(cookie), "season", "list"]
        data = self._run_json(args)
        if not isinstance(data, list):
            raise BiliupCommandError(
                f"season list 返回非列表结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        seasons: list[SeasonSummary] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            season_obj = entry.get("season") or {}
            season_id = int(season_obj.get("id") or 0)
            season_title = str(season_obj.get("title") or "")
            raw_sections = ((entry.get("sections") or {}).get("sections")) or []
            sections: list[SeasonSectionSummary] = []
            for sec in raw_sections:
                if not isinstance(sec, dict):
                    continue
                sec_id = int(sec.get("id") or 0)
                if sec_id > 0:
                    sections.append(
                        SeasonSectionSummary(
                            id=sec_id,
                            title=str(sec.get("title") or ""),
                            season_id=int(sec.get("seasonId") or season_id or 0) or None,
                        )
                    )
            if season_id > 0:
                seasons.append(
                    SeasonSummary(id=season_id, title=season_title, sections=tuple(sections))
                )
        return seasons

    def get_season_sections(self, cookie: Path, season_id: int) -> list[SeasonSectionDetail]:
        """查询指定合集下所有小节及其已收录稿件列表。"""
        args = [
            "--json",
            "--no-interactive",
            "-u",
            str(cookie),
            "season",
            "sections",
            str(season_id),
        ]
        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"season sections 返回异常结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        details: list[SeasonSectionDetail] = []
        for sec_item in data.get("sections") or []:
            if not isinstance(sec_item, dict):
                continue
            sec_meta = sec_item.get("section") or {}
            sec_id = int(sec_meta.get("id") or 0)
            episodes: list[SeasonEpisode] = []
            for ep in sec_item.get("episodes") or []:
                if not isinstance(ep, dict):
                    continue
                episodes.append(
                    SeasonEpisode(
                        id=int(ep.get("id") or 0),
                        aid=int(ep.get("aid") or 0),
                        bvid=str(ep.get("bvid") or ""),
                        title=str(ep.get("title") or ""),
                    )
                )
            details.append(
                SeasonSectionDetail(
                    id=sec_id,
                    title=str(sec_meta.get("title") or ""),
                    season_id=int(sec_meta.get("seasonId") or season_id or 0) or None,
                    episodes=tuple(episodes),
                )
            )
        return details

    def add_to_season(self, cookie: Path, section_id: int, bvid: str) -> dict[str, Any]:
        """将已过审稿件加入指定合集小节。"""
        args = [
            "--json",
            "--no-interactive",
            "--yes",
            "-u",
            str(cookie),
            "season",
            "add",
            str(section_id),
            "--vid",
            bvid,
        ]
        data = self._run_json(args)
        return data if isinstance(data, dict) else {"raw": data}

    def sort_season_top(
        self,
        cookie: Path,
        section_id: int,
        episode_id: int,
        *,
        season_id: int | None = None,
    ) -> dict[str, Any]:
        """将指定 episode 置顶排在合集小节最前。"""
        args = [
            "--json",
            "--no-interactive",
            "--yes",
            "-u",
            str(cookie),
            "season",
            "sort",
            str(section_id),
            str(episode_id),
        ]
        if season_id is not None:
            args.extend(["--season-id", str(season_id)])
        data = self._run_json(args)
        return data if isinstance(data, dict) else {"raw": data}

    def list_categories(self, cookie: Path) -> list[VideoCategory]:
        """拉取 B 站投稿分区列表（扁平子分区含父级信息）。"""
        args = ["--json", "--no-interactive", "-u", str(cookie), "video", "categories"]
        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"video categories 返回异常数据结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        items: list[VideoCategory] = []
        for raw in data.get("items") or []:
            if not isinstance(raw, dict):
                continue
            cat_id = int(raw.get("id") or 0)
            if cat_id <= 0:
                continue
            items.append(
                VideoCategory(
                    id=cat_id,
                    name=str(raw.get("name") or ""),
                    desc=str(raw.get("desc") or ""),
                    parent_id=int(raw.get("parent_id") or 0),
                    parent_name=str(raw.get("parent_name") or ""),
                )
            )
        return items

    def recommend_tags(self, cookie: Path, *, title: str, tid: int) -> list[str]:
        """根据稿件标题与分区拉取 B 站推荐标签。"""
        args = [
            "--json",
            "--no-interactive",
            "-u",
            str(cookie),
            "video",
            "recommend-tags",
            "--title",
            title,
            "--tid",
            str(tid),
        ]
        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"video recommend-tags 返回异常数据结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        raw_tags = data.get("tags") or []
        if not isinstance(raw_tags, list):
            return []
        return [str(tag).strip() for tag in raw_tags if str(tag).strip()]

    def list_videos(
        self,
        cookie: Path,
        *,
        status_filter: Literal["all", "pubed", "is_pubing", "not_pubed"] = "all",
        from_page: int = 1,
        max_pages: int = 2,
    ) -> ArchivePage:
        """分页拉取账号近期稿件列表，用于前端接管存量活跃稿件。"""
        args = ["--json", "--no-interactive", "-u", str(cookie), "video", "list"]
        if status_filter == "pubed":
            args.append("--pubed")
        elif status_filter == "is_pubing":
            args.append("--is-pubing")
        elif status_filter == "not_pubed":
            args.append("--not-pubed")
        args.extend(["--from-page", str(max(1, from_page)), "--max-pages", str(max(1, max_pages))])

        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"video list 返回异常数据结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        archives: list[ArchiveSummary] = []
        for item in data.get("archives") or []:
            if not isinstance(item, dict):
                continue
            bvid = str(item.get("bvid") or "").strip()
            if not bvid:
                continue
            archives.append(
                ArchiveSummary(
                    aid=int(item.get("aid") or 0),
                    bvid=bvid,
                    title=str(item.get("title") or ""),
                    cover=str(item.get("cover") or ""),
                    state=int(item.get("state") if item.get("state") is not None else -1),
                    state_desc=str(item.get("state_desc") or ""),
                    ctime=int(item.get("ctime") or 0),
                    ptime=int(item.get("ptime") or 0),
                )
            )
        return ArchivePage(
            total=int(data.get("total") or len(archives)),
            total_pages=int(data.get("total_pages") or 1),
            archives=tuple(archives),
        )

    def get_auth_status(self, cookie: Path, *, offline: bool = False) -> AuthStatus:
        """查询指定账号凭证的脱敏登录态信息（绝不泄露密钥字段）。"""
        args = ["--json", "--no-interactive", "-u", str(cookie), "auth", "status"]
        if offline:
            args.append("--offline")
        data = self._run_json(args)
        if not isinstance(data, dict):
            raise BiliupCommandError(
                f"auth status 返回异常数据结构: {data!r}",
                kind="other",
                exit_code=1,
            )
        uid_raw = data.get("uid")
        level_raw = data.get("level")
        expires_raw = data.get("expires_at")
        return AuthStatus(
            logged_in=bool(data.get("logged_in", False)),
            status=str(data.get("status") or "invalid"),
            uid=int(uid_raw) if isinstance(uid_raw, int) else None,
            nickname=str(data.get("nickname") or ""),
            level=int(level_raw) if isinstance(level_raw, int) else None,
            online_verified=bool(data.get("online_verified", False)),
            expires_at=str(expires_raw) if expires_raw else None,
            verify_note=str(data.get("verify_note") or ""),
        )

    def refresh_auth(self, cookie: Path) -> dict[str, Any]:
        """调用 biliup 原地刷新指定凭证文件的登录态。"""
        args = ["--json", "--no-interactive", "--yes", "-u", str(cookie), "auth", "refresh"]
        data = self._run_json(args)
        return data if isinstance(data, dict) else {"raw": data}
