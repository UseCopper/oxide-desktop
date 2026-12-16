"""The quick-settings tiles a person chooses and arranges.

The panel owns ``$XDG_CONFIG_HOME/oxide-desktop/quick.conf``; it holds a
line-based ``key = value`` map.  ``tiles`` is the ordered comma-separated list
of tile ids shown on the quick-settings grid; a missing key means the default
tiles, and unknown ids are ignored so an edited or stale file never makes the
panel fail.  The same file keeps the small preferences the tiles toggle
(``night-light`` and ``do-not-disturb``).
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import oxide


@dataclass(frozen=True)
class Tile:
    id: str
    title: str
    description: str
    icon: str
    settings_icon: str
    default: bool = False


TILES: tuple[Tile, ...] = (
    Tile(
        "wifi",
        "Wi-Fi",
        "Turn the wireless radio on or off and choose a network.",
        "wifi.svg",
        "wifi",
        default=True,
    ),
    Tile(
        "bluetooth",
        "Bluetooth",
        "Turn Bluetooth on or off and manage devices.",
        "bluetooth.svg",
        "bluetooth",
        default=True,
    ),
    Tile(
        "power",
        "Power Mode",
        "Choose Balanced, Power Saver or Performance.",
        "bolt.svg",
        "power",
        default=True,
    ),
    Tile(
        "night",
        "Night Light",
        "Warm the display for evening use.",
        "moon.svg",
        "moon",
        default=True,
    ),
    Tile(
        "airplane",
        "Airplane Mode",
        "Turn off all wireless radios at once.",
        "airplane.svg",
        "airplane",
        default=True,
    ),
    Tile(
        "mute",
        "Mute",
        "Mute or unmute the default audio output.",
        "volume-off.svg",
        "sound",
    ),
    Tile(
        "battery",
        "Battery",
        "Show battery level and charging state.",
        "battery.svg",
        "battery",
    ),
    Tile(
        "saver",
        "Battery Saver",
        "Switch between Power Saver and Balanced.",
        "leaf.svg",
        "leaf",
    ),
    Tile(
        "dnd",
        "Do Not Disturb",
        "Silence notification banners and sounds.",
        "notifications.svg",
        "notifications",
    ),
    Tile(
        "touchpad",
        "Touchpad",
        "Turn tap-to-click on or off for the touchpad.",
        "touchpad.svg",
        "touchpad",
    ),
    Tile(
        "lock",
        "Lock",
        "Lock the screen now.",
        "lock.svg",
        "lock",
    ),
    Tile(
        "settings",
        "Settings",
        "Open Oxide Settings.",
        "settings.svg",
        "settings",
    ),
    Tile(
        "logout",
        "Log Out",
        "Close apps and return to the login screen.",
        "logout.svg",
        "logout",
    ),
    Tile(
        "shutdown",
        "Shut Down",
        "Close apps and power off the computer.",
        "power.svg",
        "shutdown",
    ),
)

TILE_BY_ID: dict[str, Tile] = {tile.id: tile for tile in TILES}
DEFAULT_TILES: tuple[str, ...] = tuple(tile.id for tile in TILES if tile.default)


def config_path() -> Path:
    return oxide.config_dir() / "quick.conf"


def read_values(path: Path | None = None) -> dict[str, str]:
    target = path or config_path()
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, separator, value = line.partition("=")
        if separator:
            values[key.strip()] = value.strip()
    return values


def _write(values: dict[str, str], path: Path | None = None) -> None:
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{key}={value}\n" for key, value in sorted(values.items()))
    # Write beside the file, then rename: the panel watches this directory
    # and must never read a half-written preferences file.
    fd, temporary = tempfile.mkstemp(prefix=".quick-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(body)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def default_tiles() -> list[str]:
    return list(DEFAULT_TILES)


def tiles(path: Path | None = None) -> list[str]:
    values = read_values(path)
    raw = values.get("tiles")
    if raw is None:
        return default_tiles()
    result: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        tile_id = part.strip()
        if tile_id in TILE_BY_ID and tile_id not in seen:
            result.append(tile_id)
            seen.add(tile_id)
    return result


def set_tiles(ids: list[str], path: Path | None = None) -> list[str]:
    """Remember the ordered visible tiles; unknown or duplicate ids are dropped."""
    clean: list[str] = []
    seen: set[str] = set()
    for tile_id in ids:
        tile_id = str(tile_id).strip()
        if tile_id in TILE_BY_ID and tile_id not in seen:
            clean.append(tile_id)
            seen.add(tile_id)
    values = read_values(path)
    values["tiles"] = ",".join(clean)
    _write(values, path)
    return clean


def reset_tiles(path: Path | None = None) -> list[str]:
    values = read_values(path)
    values.pop("tiles", None)
    _write(values, path)
    return default_tiles()


def pref(key: str, default: str = "", path: Path | None = None) -> str:
    return read_values(path).get(key, default)


def set_pref(key: str, value: str, path: Path | None = None) -> None:
    values = read_values(path)
    values[key] = value
    _write(values, path)


def _flag(key: str, default: bool = False) -> bool:
    raw = read_values().get(key)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def do_not_disturb() -> bool:
    return _flag("do-not-disturb", False)


def set_do_not_disturb(enabled: bool) -> None:
    set_pref("do-not-disturb", "on" if enabled else "off")


def night_light() -> bool:
    return _flag("night-light", False)


def set_night_light(enabled: bool) -> None:
    set_pref("night-light", "on" if enabled else "off")
