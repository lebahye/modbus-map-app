"""The single app version. Shown in the UI and compared against updates."""

from __future__ import annotations

import re

__version__ = "1.2.0"

_VERSION = re.compile(
    r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$"
)


def parse_version(value: str) -> tuple[int, int, int, tuple[str, ...] | None]:
    """Return (major, minor, patch, prerelease).

    A prerelease such as 1.2.0-rc.1 sorts before 1.2.0. Anything that is not
    major.minor.patch is rejected.
    """
    match = _VERSION.match(str(value).strip())
    if not match:
        raise ValueError(f"Not a version: {value}")
    major, minor, patch, pre = match.groups()
    prerelease = tuple(pre.split(".")) if pre else None
    return int(major), int(minor), int(patch), prerelease


def _pre_key(part: str) -> tuple[int, int | str]:
    if part.isdigit():
        return (0, int(part))
    return (1, part)


def compare_versions(left: str, right: str) -> int:
    """Negative if left is older, 0 if equal, positive if left is newer."""
    left_parts = parse_version(left)
    right_parts = parse_version(right)
    for left_num, right_num in zip(left_parts[:3], right_parts[:3]):
        if left_num != right_num:
            return -1 if left_num < right_num else 1
    left_pre, right_pre = left_parts[3], right_parts[3]
    if left_pre == right_pre:
        return 0
    if left_pre is None:
        return 1
    if right_pre is None:
        return -1
    for left_bit, right_bit in zip(left_pre, right_pre):
        if left_bit == right_bit:
            continue
        left_key, right_key = _pre_key(left_bit), _pre_key(right_bit)
        return -1 if left_key < right_key else 1
    return -1 if len(left_pre) < len(right_pre) else 1


def is_newer(candidate: str, current: str) -> bool:
    return compare_versions(candidate, current) > 0
