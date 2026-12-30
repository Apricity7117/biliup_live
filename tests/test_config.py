"""配置加载、字段校验与 SemVer 版本兼容测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from biliup_live.config import load_compatibility_manifest, load_config
from biliup_live.versioning import is_version_in_range, parse_semver

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_load_example_config_and_manifest() -> None:
    """示例配置与默认版本兼容清单应能顺利加载并解析相对路径。"""
    cfg = load_config(PROJECT_ROOT / "configs" / "app.example.toml")
    assert cfg.upload.max_parts_per_video == 195
    assert cfg.upload.lines == ["bda2", "tx", "cntx", "alia"]
    assert len(cfg.rooms) == 1
    assert cfg.rooms[0].room_key == ("抖音", "主播A")

    effective = cfg.resolve_room(cfg.rooms[0])
    assert effective.render_title("261107") == "主播A的直播回放_261107"
    assert effective.has_season_target is True

    manifest = load_compatibility_manifest(cfg.app.compatibility_path)
    assert len(manifest.bililive_go.tested_baselines) == 2
    assert manifest.biliup.tested_baselines[0].version == "v1.5.1"


def test_semver_parses_prerelease_and_git_describe() -> None:
    """版本号解析器需兼容 v0.8.0-apricity.1 与 v0.9.0-rc.6-apricity.1-1-g83855d4。"""
    v08 = parse_semver("v0.8.0-apricity.1")
    v09_rc = parse_semver("v0.9.0-rc.6-apricity.1-1-g83855d4")
    v09_final = parse_semver("v0.9.0")
    v_biliup = parse_semver("biliup 1.5.1")

    assert v08.core == (0, 8, 0)
    assert v08 < v09_rc < v09_final
    assert str(v_biliup) == "1.5.1"

    manifest = load_compatibility_manifest(PROJECT_ROOT / "configs" / "compatibility.toml")
    bl = manifest.bililive_go
    assert is_version_in_range("v0.8.0-apricity.1", bl.min_version, bl.max_version_exclusive)[0]
    assert is_version_in_range(
        "v0.9.0-rc.6-apricity.1-1-g83855d4", bl.min_version, bl.max_version_exclusive
    )[0]
    assert is_version_in_range("v0.9.2", bl.min_version, bl.max_version_exclusive)[0]
    assert not is_version_in_range("v0.7.9", bl.min_version, bl.max_version_exclusive)[0]
    assert not is_version_in_range("v0.10.0-rc.1", bl.min_version, bl.max_version_exclusive)[0]
    assert not is_version_in_range("v0.10.0", bl.min_version, bl.max_version_exclusive)[0]

    bu = manifest.biliup
    assert is_version_in_range("biliup 1.5.1", bu.min_version, bu.max_version_exclusive)[0]
    assert not is_version_in_range("biliup 1.4.9", bu.min_version, bu.max_version_exclusive)[0]
    assert not is_version_in_range("biliup 2.0.0-rc.1", bu.min_version, bu.max_version_exclusive)[0]


def test_config_rejects_invalid_cases(tmp_path: Path) -> None:
    """非法配置（缺白名单、分 P 上限非正、未知线路、重复别名）应被阻断。"""
    cases = [
        # 缺少白名单房间
        """
[app]
recordings_root = "/tmp/rec"
[upload]
default_cookie = "/tmp/cookie.json"
""",
        # 分 P 上限非正
        """
[app]
recordings_root = "/tmp/rec"
[upload]
default_cookie = "/tmp/cookie.json"
max_parts_per_video = 0
[[rooms]]
platform = "抖音"
alias = "测试"
""",
        # 未知上传线路
        """
[app]
recordings_root = "/tmp/rec"
[upload]
default_cookie = "/tmp/cookie.json"
lines = ["bda2", "unknown_line"]
[[rooms]]
platform = "抖音"
alias = "测试"
""",
        # 重复平台 + 别名
        """
[app]
recordings_root = "/tmp/rec"
[upload]
default_cookie = "/tmp/cookie.json"
[[rooms]]
platform = "抖音"
alias = "同名"
[[rooms]]
platform = "抖音"
alias = "同名"
""",
        # 最小体积大于等于最大体积
        """
[app]
recordings_root = "/tmp/rec"
[upload]
default_cookie = "/tmp/cookie.json"
min_file_size_mb = 20480
max_file_size_gib = 16
[[rooms]]
platform = "抖音"
alias = "测试"
""",
    ]

    for idx, content in enumerate(cases):
        cfg_file = tmp_path / f"bad_{idx}.toml"
        cfg_file.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError):
            load_config(cfg_file)


def test_private_room_disables_season_target(tmp_path: Path) -> None:
    """仅自己可见的房间即使填了合集也不触发入合集队列。"""
    cfg_file = tmp_path / "private.toml"
    cfg_file.write_text(
        """
[app]
recordings_root = "/tmp/rec"
[upload]
default_cookie = "/tmp/cookie.json"
[[rooms]]
platform = "抖音"
alias = "私密主播"
is_only_self = true
section_id = 12345
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    effective = cfg.resolve_room(cfg.rooms[0])
    assert effective.is_only_self is True
    assert effective.has_season_target is False
