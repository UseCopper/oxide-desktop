"""The applications the panel can show, name and launch.

A window reports its app as an id — usually a desktop entry's file name without
``.desktop``. This resolves that id to the entry behind it, for a menu row's
name and icon. Launching stays the compositor's job (the panel sends
``launch\\t<id>``), so this module never reads ``Exec``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

FALLBACK_ICON = "application-x-executable"


@dataclass(frozen=True)
class DesktopApp:
    id: str
    name: str
    icon: str

    def label(self) -> str:
        return self.name or self.id


_cache: dict[str, DesktopApp | None] = {}
_apps_cache: list[DesktopApp] | None = None
_apps_stamp: tuple[int, ...] | None = None


def data_dirs() -> list[Path]:
    home = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    dirs = [home]
    for entry in os.environ.get(
        "XDG_DATA_DIRS", "/usr/local/share:/usr/share"
    ).split(":"):
        if entry:
            dirs.append(Path(entry))
    return dirs


def application_dirs() -> list[Path]:
    return [directory / "applications" for directory in data_dirs()]


def is_app_id(identifier: str) -> bool:
    """Whether an id can name an installed app at all.

    Window keys that start with ``#`` are windows with no app id; those are not
    apps, cannot be launched and cannot be pinned.
    """
    return bool(identifier) and not identifier.startswith("#") and "/" not in identifier


def _parse_entry(path: Path) -> DesktopApp | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    in_group = False
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            if in_group:
                break
            in_group = stripped == "[Desktop Entry]"
            continue
        if not in_group:
            continue
        key, separator, value = stripped.partition("=")
        if separator:
            values[key.strip()] = value.strip()
    if values.get("Type", "Application") != "Application":
        return None
    if _truthy(values.get("Hidden")) or _truthy(values.get("NoDisplay")):
        return None
    name = values.get("Name", "")
    if not name:
        return None
    identifier = path.name
    if identifier.endswith(".desktop"):
        identifier = identifier[: -len(".desktop")]
    return DesktopApp(identifier, name, values.get("Icon", ""))


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


def _entries(directory: Path, depth: int = 0) -> list[Path]:
    try:
        children = sorted(directory.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    found: list[Path] = []
    for child in children:
        if child.is_dir():
            if depth < 1:
                found.extend(_entries(child, depth + 1))
        elif child.name.endswith(".desktop"):
            found.append(child)
    return found


def apps() -> list[DesktopApp]:
    """Every visible application, once, in a stable order.

    The cache is dropped when any application directory changes — an install
    appears in the launcher without restarting the panel.
    """
    global _apps_cache, _apps_stamp
    stamp: list[int] = []
    for directory in application_dirs():
        try:
            stamp.append(directory.stat().st_mtime_ns)
        except OSError:
            stamp.append(0)
    key = tuple(stamp)
    if _apps_cache is not None and _apps_stamp == key:
        return _apps_cache

    seen: dict[str, DesktopApp] = {}
    for directory in application_dirs():
        for path in _entries(directory):
            entry = _parse_entry(path)
            if entry is None or entry.id in seen:
                continue
            seen[entry.id] = entry
    result = sorted(seen.values(), key=lambda app: (app.label().casefold(), app.id))
    _apps_cache = result
    _apps_stamp = key
    return result


def lookup(identifier: str) -> DesktopApp | None:
    """The entry for an app id, tolerating the forms clients actually send."""
    if identifier in _cache:
        return _cache[identifier]
    candidates = [identifier]
    if identifier.endswith(".desktop"):
        candidates.append(identifier[: -len(".desktop")])
    else:
        candidates.append(identifier + ".desktop")
    if "." in identifier:
        # org.gnome.Nautilus is sometimes installed as nautilus.desktop.
        tail = identifier.rsplit(".", 1)[-1]
        candidates.extend([tail, tail + ".desktop"])
    lower = {candidate.lower() for candidate in candidates}
    found = next((app for app in apps() if app.id.lower() in lower), None)
    if found is None:
        found = next(
            (app for app in apps() if app.id.lower().split(".")[-1] in lower), None
        )
    _cache[identifier] = found
    return found


def label(identifier: str) -> str:
    entry = lookup(identifier)
    return entry.label() if entry else identifier


def icon(identifier: str) -> str:
    entry = lookup(identifier)
    return entry.icon if entry else FALLBACK_ICON


def icon_path(icon: str) -> str:
    """An icon name, or the absolute path when the entry named a file."""
    return icon
