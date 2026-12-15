"""The settings file `oxide-desktop` owns, read here for display.

The desktop keeps its own settings in
`~/.config/oxide-desktop/settings.conf`: the same directory and line-based
shape as the panel's `panel.conf`. The file is not this module's to write when
the desktop is running — the compositor applies a change to the live session
and writes the file itself (see `appearance` and `org.oxide.Desktop`). The
readers below are for showing the current values, and for a machine where no
oxide session is running.

Keys are `key = value`; unknown keys are left alone by the desktop's writer.
The accent is `#rrggbb`, the wallpaper a path, and `wallpaper-mode` one of the
names `appearance.MODES` carries.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

_HEX = re.compile(r"^#?(?P<hex>[0-9a-fA-F]{6})$")


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "oxide-desktop"


def settings_path() -> Path:
    return config_dir() / "settings.conf"


def parse(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def read_settings() -> dict[str, str]:
    try:
        return parse(settings_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        # A missing file is no settings; a file that is not text is the same
        # answer, not a settings app that fails to start.
        return {}


def _write(values: dict[str, str]) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{key} = {value}\n" for key, value in sorted(values.items()))
    # A half-written settings file is a session that starts with no accent and
    # no wallpaper. Write beside it and rename, which is atomic on the same
    # filesystem.
    fd, temporary = tempfile.mkstemp(prefix=".settings-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(body)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_setting(key: str, value: str) -> None:
    values = read_settings()
    values[key] = value
    _write(values)


def remove_setting(key: str) -> None:
    values = read_settings()
    if values.pop(key, None) is not None:
        _write(values)


def clock_format() -> tuple[bool, bool]:
    """``(24-hour, show seconds)``; the defaults are 12-hour, no seconds."""
    values = read_settings()

    def enabled(key: str) -> bool:
        return values.get(key, "").strip().lower() in ("true", "1", "yes", "on")

    return enabled("clock-24h"), enabled("clock-seconds")


def set_clock_format(use_24h: bool, show_seconds: bool) -> None:
    write_setting("clock-24h", "true" if use_24h else "false")
    write_setting("clock-seconds", "true" if show_seconds else "false")


def system_theme_targets() -> tuple[bool, bool]:
    """``(match GTK apps, match other Qt apps)``; both default to on.

    These two decide whether the theme writes the files other toolkits read:
    gtk-3.0/gtk-4.0 gtk.css for GTK apps and oxide-desktop/oxide.qss for Qt
    apps started with -stylesheet.
    """
    values = read_settings()

    def enabled(key: str) -> bool:
        return values.get(key, "true").strip().lower() in ("true", "1", "yes", "on")

    return enabled("theme-gtk"), enabled("theme-qt")


def set_system_theme_targets(match_gtk: bool, match_qt: bool) -> None:
    write_setting("theme-gtk", "true" if match_gtk else "false")
    write_setting("theme-qt", "true" if match_qt else "false")


def accent() -> str | None:
    value = read_settings().get("accent")
    if not value:
        return None
    try:
        return normalize_hex(value)
    except ValueError:
        # The compositor validates what it writes; a hand-edited bad value is
        # no accent rather than a color the GUI has to pretend to parse.
        return None


def normalize_hex(value: str) -> str:
    match = _HEX.match(value.strip())
    if not match:
        raise ValueError(f"{value!r} is not a #rrggbb color")
    return "#" + match.group("hex").lower()


def set_accent(value: str) -> str:
    normalized = normalize_hex(value)
    write_setting("accent", normalized)
    return normalized


def wallpaper() -> str | None:
    value = read_settings().get("wallpaper")
    # The compositor only remembers a path that was a file when it was chosen.
    # It may have been deleted since; a missing picture is no picture, not a
    # path for the preview to fail to load.
    if value and Path(value).is_file():
        return value
    return None


def set_wallpaper(path: str | Path) -> str:
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    write_setting("wallpaper", str(path))
    return str(path)
