"""Mounted filesystems and how full they are.

Everything here is read-only: `/proc/self/mounts` says what is mounted and
`statvfs(3)` says how much room each mount has. Pseudo filesystems (proc,
sysfs, tmpfs, cgroup, ...) have no capacity of their own, so they are left out
instead of showing up as full disks nobody can clean.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

MOUNTS_PATH = Path("/proc/self/mounts")

# Filesystems that describe the kernel or the session rather than storage.
VIRTUAL_FILESYSTEMS = frozenset(
    {
        "autofs",
        "binfmt_misc",
        "bpf",
        "cgroup",
        "cgroup2",
        "configfs",
        "debugfs",
        "devpts",
        "devtmpfs",
        "efivarfs",
        "fuse.gvfsd-fuse",
        "fuse.portal",
        "fusectl",
        "hugetlbfs",
        "mqueue",
        "nsfs",
        "proc",
        "pstore",
        "ramfs",
        "rpc_pipefs",
        "securityfs",
        "selinuxfs",
        "sysfs",
        "tmpfs",
        "tracefs",
    }
)

_ESCAPE = re.compile(r"\\([0-7]{3})")


@dataclass(frozen=True)
class Filesystem:
    """One mounted filesystem with the room left on it."""

    device: str
    mountpoint: str
    filesystem: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: int
    read_only: bool


def _unescape(value: str) -> str:
    """Undo the octal escapes `/proc/self/mounts` uses for spaces and tabs."""
    return _ESCAPE.sub(lambda match: chr(int(match.group(1), 8)), value)


def parse_mounts(text: str) -> list[tuple[str, str, str, bool]]:
    """`(device, mountpoint, filesystem, read_only)` for each mount line."""
    rows: list[tuple[str, str, str, bool]] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        device, mountpoint, filesystem, options = fields[:4]
        read_only = "ro" in options.split(",")
        rows.append(
            (
                _unescape(device),
                _unescape(mountpoint),
                _unescape(filesystem),
                read_only,
            )
        )
    return rows


def _order(item: Filesystem) -> tuple[int, str]:
    if item.mountpoint == "/":
        return (0, "")
    if item.mountpoint == "/home":
        return (1, "")
    if item.mountpoint.startswith(("/boot", "/media/", "/run/media/")):
        return (2, item.mountpoint)
    return (3, item.mountpoint)


def filesystems(
    mounts_path: Path | None = None,
    stat=os.statvfs,
) -> list[Filesystem]:
    """Every mounted filesystem that has a capacity, root first.

    A mountpoint that disappeared between reading the table and asking the
    kernel is skipped rather than treated as an error: storage can be hot
    unplugged while the page refreshes.
    """
    path = MOUNTS_PATH if mounts_path is None else mounts_path
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    seen_mounts: set[str] = set()
    found: list[Filesystem] = []
    for device, mountpoint, filesystem, read_only in parse_mounts(text):
        if filesystem in VIRTUAL_FILESYSTEMS:
            continue
        if mountpoint in seen_mounts:
            continue
        try:
            stats = stat(mountpoint)
        except OSError:
            continue
        block_size = int(getattr(stats, "f_frsize", 0) or getattr(stats, "f_bsize", 0))
        total = int(stats.f_blocks) * block_size
        if total <= 0:
            continue
        free = int(stats.f_bfree) * block_size
        available = int(stats.f_bavail) * block_size
        used = max(0, total - free)
        percent = max(0, min(100, round(used * 100 / total)))
        seen_mounts.add(mountpoint)
        found.append(
            Filesystem(
                device=device,
                mountpoint=mountpoint,
                filesystem=filesystem,
                total_bytes=total,
                used_bytes=used,
                free_bytes=max(0, available),
                percent=percent,
                read_only=read_only,
            )
        )
    return sorted(found, key=_order)


def format_size(size: int) -> str:
    """A byte count in the units a person reads."""
    value = max(0.0, float(size))
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{int(size)} B"
