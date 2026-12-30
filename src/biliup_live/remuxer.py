"""FFmpeg FLV 无损转封装模块。

沿用已验证的抖音时间戳修复参数 `-fflags +genpts+igndts -c copy -movflags +faststart`，
采用临时产物原子重命名，仅在目标 MP4 完整且非空后才删除源 FLV。
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class RemuxError(RuntimeError):
    """FLV 转封装失败异常。"""


@dataclass(frozen=True)
class CommandOutput:
    """外部子进程执行结果。"""

    returncode: int
    stdout: str
    stderr: str


CommandRunner = Callable[[list[str]], CommandOutput]


def _default_runner(cmd: list[str]) -> CommandOutput:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return CommandOutput(proc.returncode, proc.stdout or "", proc.stderr or "")


class FlvRemuxer:
    """基于 FFmpeg 的安全幂等 FLV -> MP4 无损转封装器。"""

    def __init__(
        self,
        ffmpeg_bin: str = "ffmpeg",
        *,
        runner: CommandRunner | None = None,
    ) -> None:
        self.ffmpeg_bin = ffmpeg_bin
        self._runner = runner or _default_runner

    def check_version(self) -> str:
        """探测 FFmpeg 可执行文件并返回首行版本信息。"""
        try:
            res = self._runner([self.ffmpeg_bin, "-version"])
        except OSError as exc:
            raise RemuxError(f"无法执行 FFmpeg ({self.ffmpeg_bin}): {exc}") from exc
        if res.returncode != 0:
            raise RemuxError(f"FFmpeg 版本检查失败（退出码 {res.returncode}）: {res.stderr[:200]}")
        first_line = next((line.strip() for line in res.stdout.splitlines() if line.strip()), "")
        return first_line or "ffmpeg"

    def build_command(self, src: Path, dst: Path) -> list[str]:
        """构造含抖音时间戳修复参数的 FFmpeg 无损转封装命令。"""
        return [
            self.ffmpeg_bin,
            "-y",
            "-fflags",
            "+genpts+igndts",
            "-i",
            str(src),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(dst),
        ]

    def remux(self, src: Path, *, delete_source: bool = True) -> Path:
        """将单个 FLV 文件无损转封装为同目录 MP4。

        Args:
            src: 源 FLV 文件路径。
            delete_source: 转换成功且产物非空后是否删除源 FLV 文件。

        Returns:
            生成的目标 MP4 路径。

        Raises:
            RemuxError: 源文件不存在、扩展名非 FLV、FFmpeg 返回失败或产物为空。
        """
        if not src.is_file():
            raise RemuxError(f"源 FLV 文件不存在: {src}")
        if src.suffix.lower() != ".flv":
            raise RemuxError(f"仅支持转封装 .flv 文件，当前文件为: {src.name}")

        dst = src.with_suffix(".mp4")
        # 临时文件名保留 .mp4 后缀供 FFmpeg 推断封装格式，同时以点开头避免被扫描器拾取
        tmp_dst = src.with_name(f".{src.stem}.remux.tmp.mp4")

        if tmp_dst.exists():
            tmp_dst.unlink(missing_ok=True)

        cmd = self.build_command(src, tmp_dst)
        try:
            result = self._runner(cmd)
        except OSError as exc:
            tmp_dst.unlink(missing_ok=True)
            raise RemuxError(f"调用 FFmpeg 失败 ({src.name}): {exc}") from exc

        if result.returncode != 0:
            tmp_dst.unlink(missing_ok=True)
            tail = (result.stderr or result.stdout)[-500:].strip()
            raise RemuxError(
                f"FLV 转封装失败（退出码 {result.returncode}）: {src.name}; {tail}"
            )

        if not tmp_dst.is_file() or tmp_dst.stat().st_size == 0:
            tmp_dst.unlink(missing_ok=True)
            raise RemuxError(f"FLV 转封装产物缺失或为空: {src.name}")

        tmp_dst.replace(dst)

        if not dst.is_file() or dst.stat().st_size == 0:
            raise RemuxError(f"原子替换后的目标 MP4 无效: {dst}")

        if delete_source:
            src.unlink(missing_ok=True)

        return dst
