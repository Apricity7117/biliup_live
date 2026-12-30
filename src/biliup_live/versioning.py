"""SemVer 版本号解析与兼容范围校验。

原生兼容带多段预发布后缀与 git describe 信息的版本号，例如：
- v0.8.0-apricity.1
- v0.9.0-rc.6-apricity.1
- v0.9.0-rc.6-apricity.1-1-g83855d4
- biliup 1.5.1
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 提取完整 SemVer 串（允许可选前导 v/V，兼容多段预发布与构建元数据）
_SEMVER_PATTERN = re.compile(
    r"(?<![0-9A-Za-z._-])v?"
    r"(?P<major>0|[1-9]\d*)\."
    r"(?P<minor>0|[1-9]\d*)\."
    r"(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?![0-9A-Za-z._-])"
)


@dataclass(frozen=True)
class SemVer:
    """语义化版本号模型（遵循 SemVer 2.0.0 优先级规则）。"""

    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: str = ""
    raw: str = ""

    @property
    def core(self) -> tuple[int, int, int]:
        """返回 (major, minor, patch) 核心三元组。"""
        return (self.major, self.minor, self.patch)

    def _compare_key(self) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]]:
        # 正式版高于同核心版本号的任何预发布版
        is_release = 1 if not self.prerelease else 0
        pre_parts: list[tuple[int, int | str]] = []
        for token in self.prerelease:
            if token.isdigit():
                pre_parts.append((0, int(token)))
            else:
                pre_parts.append((1, token))
        return (self.major, self.minor, self.patch, is_release, tuple(pre_parts))

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._compare_key() < other._compare_key()

    def __le__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._compare_key() <= other._compare_key()

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._compare_key() > other._compare_key()

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._compare_key() >= other._compare_key()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return self._compare_key() == other._compare_key()

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            base = f"{base}-{'.'.join(self.prerelease)}"
        if self.build:
            base = f"{base}+{self.build}"
        return base


def parse_semver(text: str) -> SemVer:
    """从原始版本字符串或命令输出中解析 SemVer 版本号。

    Args:
        text: 原始版本字符串（如 "v0.9.0-rc.6-apricity.1" 或 "biliup 1.5.1"）。

    Returns:
        解析后的 SemVer 对象。

    Raises:
        ValueError: 字符串中未找到合法的语义化版本号。
    """
    match = _SEMVER_PATTERN.search(text.strip())
    if not match:
        raise ValueError(f"无法解析合法的版本号: {text!r}")

    prerelease_raw = match.group("prerelease")
    prerelease = tuple(prerelease_raw.split(".")) if prerelease_raw else ()
    return SemVer(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        prerelease=prerelease,
        build=match.group("build") or "",
        raw=text.strip(),
    )


def is_version_in_range(
    actual: str | SemVer,
    min_version: str,
    max_version_exclusive: str,
) -> tuple[bool, SemVer]:
    """判断实际版本号是否落在 [min_version, max_version_exclusive) 兼容区间内。

    当上界不带预发布后缀（如 "0.10.0"）时，同时排除该主次修订号的预发布版本
    （如 "0.10.0-rc.1"），避免下一个大版本预览版误判为兼容。

    Args:
        actual: 实际版本字符串或 SemVer 实例。
        min_version: 最小允许版本（闭区间）。
        max_version_exclusive: 最大版本上界（开区间）。

    Returns:
        (是否兼容, 解析后的实际 SemVer)。
    """
    parsed_actual = actual if isinstance(actual, SemVer) else parse_semver(actual)
    lower = parse_semver(min_version)
    upper = parse_semver(max_version_exclusive)

    if parsed_actual < lower:
        return False, parsed_actual

    if not upper.prerelease:
        # 上界为正式版时，禁止同核心版本的任何预发布版（如 0.10.0-rc.1）越界进入
        if parsed_actual.core >= upper.core:
            return False, parsed_actual
    elif parsed_actual >= upper:
        return False, parsed_actual

    return True, parsed_actual
