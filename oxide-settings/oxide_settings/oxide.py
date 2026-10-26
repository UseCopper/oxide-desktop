"""The contract with oxide-desktop: one settings file under its config directory.

The desktop already keeps the panel's pins and order in
`~/.config/oxide-desktop/panel.conf`. This is the same directory and the same
line-based shape, for the settings the session itself owns: the accent, the
wallpaper, and whatever else the desktop grows a setting for.

It is deliberately a file, and deliberately not a promise that the running
desktop has already noticed a change. The panel reads the accent from the XDG
portal today. The next desktop-side piece is a small `org.oxide.Desktop1`
interface that watches this file and tells the running session; until then the
GUI says "takes effect at next start" rather than pretending.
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
    except OSError:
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


def accent() -> str | None:
    return read_settings().get("accent")


def normalize_hex(value: str) -> str:
    match = _HEX.match(value.strip())
    if not match:
        raise ValueError(f"{value!r} is not a #rrggbb colour")
    return "#" + match.group("hex").lower()


def set_accent(value: str) -> str:
    normalized = normalize_hex(value)
    write_setting("accent", normalized)
    return normalized


def wallpaper() -> str | None:
    value = read_settings().get("wallpaper")
    return value or None


def set_wallpaper(path: str | Path) -> str:
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    write_setting("wallpaper", str(path))
    return str(path)
