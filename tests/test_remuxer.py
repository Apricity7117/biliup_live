"""FFmpeg FLV 无损转封装单元测试（含真实 FFmpeg 短视频样本）。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from biliup_live.remuxer import CommandOutput, FlvRemuxer, RemuxError


def test_remux_command_contains_douyin_timestamp_fix_flags(tmp_path: Path) -> None:
    """验证 FFmpeg 命令包含抖音时间戳修复与无损封装参数。"""
    remuxer = FlvRemuxer("ffmpeg")
    src = tmp_path / "clip.flv"
    dst = tmp_path / "clip.mp4"
    cmd = remuxer.build_command(src, dst)
    assert "-fflags" in cmd
    assert "+genpts+igndts" in cmd
    assert "-c" in cmd and "copy" in cmd
    assert "-movflags" in cmd and "+faststart" in cmd


def test_remux_failure_cleans_temp_and_keeps_source(tmp_path: Path) -> None:
    """转换失败时必须清理半成品并保留原始 FLV 文件。"""
    src = tmp_path / "bad.flv"
    src.write_bytes(b"fake-flv-data")

    def fake_fail_runner(cmd: list[str]) -> CommandOutput:
        # 模拟 FFmpeg 写入半成品后异常退出
        Path(cmd[-1]).write_bytes(b"partial-mp4")
        return CommandOutput(1, "", "Invalid data found when processing input")

    remuxer = FlvRemuxer("ffmpeg", runner=fake_fail_runner)
    with pytest.raises(RemuxError, match="FLV 转封装失败"):
        remuxer.remux(src)

    assert src.is_file()
    assert not (tmp_path / "bad.mp4").exists()
    assert not (tmp_path / ".bad.remux.tmp.mp4").exists()


def test_remux_empty_output_keeps_source(tmp_path: Path) -> None:
    """FFmpeg 返回 0 但输出空文件时视为失败并保留源 FLV。"""
    src = tmp_path / "empty_out.flv"
    src.write_bytes(b"fake-flv-data")

    def fake_empty_runner(cmd: list[str]) -> CommandOutput:
        Path(cmd[-1]).write_bytes(b"")
        return CommandOutput(0, "", "")

    remuxer = FlvRemuxer("ffmpeg", runner=fake_empty_runner)
    with pytest.raises(RemuxError, match="缺失或为空"):
        remuxer.remux(src)

    assert src.is_file()
    assert not (tmp_path / "empty_out.mp4").exists()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="本机未安装 ffmpeg")
def test_remux_real_ffmpeg_sample(tmp_path: Path) -> None:
    """使用本机真实 FFmpeg 合成 1 秒 FLV 并验证无损转封装后删除源 FLV。"""
    src = tmp_path / "[2026-12-30 12-00-00][测试][样例].flv"
    gen = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert gen.returncode == 0, gen.stderr
    assert src.is_file()

    remuxer = FlvRemuxer("ffmpeg")
    dst = remuxer.remux(src, delete_source=True)
    assert dst == src.with_suffix(".mp4")
    assert dst.is_file()
    assert dst.stat().st_size > 0
    assert not src.exists()
