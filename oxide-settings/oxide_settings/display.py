"""The displays the session runs, and the modes each one offers.

The compositor owns the displays: it is the only process that can change a
mode, and it is the only one that knows every mode a connector offers (Wayland
shows a client one mode at a time). The settings app asks it, over the session
bus, for a summary and sends changes back the same way.

Without a running compositor there is nothing to change and nothing to ask;
`displays()` answers `None` and the page falls back to what it can see.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import dbus

BACKLIGHT = Path("/sys/class/backlight")

OXIDE = "org.oxide.Desktop"
OXIDE_PATH = "/org/oxide/Desktop"
OXIDE_INTERFACE = "org.oxide.Desktop"


@dataclass(frozen=True)
class Display:
    name: str
    primary: bool
    current: str
    modes: tuple[str, ...]


def _session():
    return dbus.bus(system=False)


def desktop_available() -> bool:
    try:
        return dbus.has_owner(_session(), OXIDE)
    except dbus.DBusError:
        return False


def displays() -> list[Display] | None:
    """Every display and its modes, or `None` without a compositor."""
    try:
        reply = dbus.call(
            _session(),
            OXIDE,
            OXIDE_PATH,
            OXIDE_INTERFACE,
            "GetDisplays",
            None,
            (),
            "(s)",
        )
        text = reply.unpack()[0]
    except dbus.DBusError:
        return None
    result: list[Display] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        primary = line.startswith("*")
        if primary:
            line = line[1:]
        fields = line.split("\t")
        if len(fields) < 2:
            continue
        result.append(
            Display(
                name=fields[0],
                primary=primary,
                current=fields[1],
                modes=tuple(fields[2:]),
            )
        )
    return result


def set_mode(output: str, mode: str) -> None:
    dbus.call(
        _session(),
        OXIDE,
        OXIDE_PATH,
        OXIDE_INTERFACE,
        "ChangeDisplayMode",
        "(ss)",
        (output, mode),
        "(b)",
    )


def set_primary(output: str) -> None:
    dbus.call(
        _session(),
        OXIDE,
        OXIDE_PATH,
        OXIDE_INTERFACE,
        "ChangePrimaryDisplay",
        "(s)",
        (output,),
        "(b)",
    )


def _backlight() -> Path | None:
    try:
        return next(path for path in BACKLIGHT.iterdir() if path.is_dir())
    except (OSError, StopIteration):
        return None


def brightness() -> int | None:
    """The first backlight's brightness as a percentage, if there is one."""
    path = _backlight()
    if path is None:
        return None
    try:
        current = int((path / "brightness").read_text().strip())
        maximum = int((path / "max_brightness").read_text().strip())
    except (OSError, ValueError):
        return None
    return round(current * 100 / maximum) if maximum > 0 else None


def set_brightness(percent: int) -> None:
    path = _backlight()
    if path is None:
        raise RuntimeError("This machine has no adjustable backlight.")
    maximum = int((path / "max_brightness").read_text().strip())
    value = round(maximum * max(0, min(100, percent)) / 100)
    (path / "brightness").write_text(str(value))
