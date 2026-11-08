"""Pointer and keyboard settings the Oxide compositor owns.

The values live in the desktop's own `settings.conf`, not in a desktop
environment's settings daemon. A change is sent to `org.oxide.Desktop` so the
running session applies it immediately; with no session running, the file is
written so the next session starts with the chosen value.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from . import dbus, oxide

OXIDE = "org.oxide.Desktop"
OXIDE_PATH = "/org/oxide/Desktop"
OXIDE_INTERFACE = "org.oxide.Desktop"

SPEED_KEYS = ("mouse-speed", "touchpad-speed")
BOOL_KEYS = (
    "mouse-natural-scroll",
    "touchpad-natural-scroll",
    "mouse-acceleration",
    "touchpad-tap-to-click",
    "touchpad-disable-while-typing",
    "keyboard-repeat",
)
KEYS = SPEED_KEYS + BOOL_KEYS + ("keyboard-delay", "keyboard-rate")

_TOUCHPAD_WORDS = (
    "touchpad",
    "touch pad",
    "trackpad",
    "synaptics",
    "elan",
    "alps",
    "clickpad",
    "glidepoint",
)
_MOUSE_WORDS = ("mouse", "trackball", "pointing", "optical", "gaming")


@dataclass(frozen=True)
class Input:
    mouse_speed: float
    touchpad_speed: float
    mouse_natural_scroll: bool
    touchpad_natural_scroll: bool
    mouse_acceleration: bool
    touchpad_tap_to_click: bool
    touchpad_disable_while_typing: bool
    keyboard_repeat: bool
    keyboard_delay: int
    keyboard_rate: int


DEFAULTS = Input(
    mouse_speed=0.0,
    touchpad_speed=0.0,
    mouse_natural_scroll=False,
    touchpad_natural_scroll=False,
    mouse_acceleration=True,
    touchpad_tap_to_click=True,
    touchpad_disable_while_typing=True,
    keyboard_repeat=True,
    keyboard_delay=250,
    keyboard_rate=25,
)


def hardware() -> tuple[bool, bool]:
    """Whether a mouse and a touchpad are actually present.

    The settings keys exist on machines with no touchpad, so the settings
    alone cannot decide whether to show the Touchpad section.
    """
    try:
        text = Path("/proc/bus/input/devices").read_text()
    except OSError:
        return True, True

    mouse = False
    touchpad = False
    for block in re.split(r"\n\s*\n", text.strip()):
        if "Handlers=" not in block or "event" not in block:
            continue
        name_match = re.search(r'^N: Name="(.*)"', block, re.MULTILINE)
        name = (name_match.group(1) if name_match else "").lower()
        rel_match = re.search(r"^B: REL=([0-9a-f]+)", block, re.MULTILINE)
        abs_match = re.search(r"^B: ABS=([0-9a-f]+)", block, re.MULTILINE)
        key_match = re.search(r"^B: KEY=([0-9a-f ]+)", block, re.MULTILINE)
        rel = int(rel_match.group(1), 16) if rel_match else 0
        abs_bits = int(abs_match.group(1), 16) if abs_match else 0
        key_words = (
            [int(word, 16) for word in key_match.group(1).split()]
            if key_match
            else []
        )

        def key_bit(bit: int) -> bool:
            word = bit // 64
            return bool(
                word < len(key_words) and key_words[word] & (1 << (bit % 64))
            )

        rel_xy = (rel & 0x3) == 0x3
        abs_xy = (abs_bits & 0x3) == 0x3
        if any(word in name for word in _TOUCHPAD_WORDS):
            touchpad = True
        elif any(word in name for word in _MOUSE_WORDS):
            mouse = True
        elif abs_xy and key_bit(0x14A):  # ABS_X/Y + BTN_TOUCH
            touchpad = True
        elif rel_xy and key_bit(0x110):  # REL_X/Y + BTN_LEFT
            mouse = True
    return mouse, touchpad


def _bool(values: dict[str, str], key: str, fallback: bool) -> bool:
    value = values.get(key)
    if value is None:
        return fallback
    lowered = value.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    return fallback


def _speed(values: dict[str, str], key: str, fallback: float) -> float:
    try:
        value = float(values[key])
    except (KeyError, ValueError):
        return fallback
    return max(-1.0, min(1.0, value)) if math.isfinite(value) else fallback


def _number(
    values: dict[str, str], key: str, fallback: int, low: int, high: int
) -> int:
    try:
        value = int(values[key])
    except (KeyError, ValueError):
        return fallback
    return max(low, min(high, value))


def current() -> Input:
    values = oxide.read_settings()
    default = DEFAULTS
    return Input(
        mouse_speed=_speed(values, "mouse-speed", default.mouse_speed),
        touchpad_speed=_speed(values, "touchpad-speed", default.touchpad_speed),
        mouse_natural_scroll=_bool(
            values, "mouse-natural-scroll", default.mouse_natural_scroll
        ),
        touchpad_natural_scroll=_bool(
            values, "touchpad-natural-scroll", default.touchpad_natural_scroll
        ),
        mouse_acceleration=_bool(
            values, "mouse-acceleration", default.mouse_acceleration
        ),
        touchpad_tap_to_click=_bool(
            values, "touchpad-tap-to-click", default.touchpad_tap_to_click
        ),
        touchpad_disable_while_typing=_bool(
            values,
            "touchpad-disable-while-typing",
            default.touchpad_disable_while_typing,
        ),
        keyboard_repeat=_bool(values, "keyboard-repeat", default.keyboard_repeat),
        keyboard_delay=_number(
            values, "keyboard-delay", default.keyboard_delay, 100, 1000
        ),
        keyboard_rate=_number(
            values, "keyboard-rate", default.keyboard_rate, 1, 100
        ),
    )


def _desktop_available() -> bool:
    try:
        return dbus.has_owner(dbus.bus(system=False), OXIDE)
    except dbus.DBusError:
        return False


def _format(key: str, value: object) -> str:
    if key in SPEED_KEYS:
        speed = max(-1.0, min(1.0, float(value)))
        return f"{speed:.2f}"
    if key in BOOL_KEYS:
        return "true" if bool(value) else "false"
    if key == "keyboard-delay":
        return str(max(100, min(1000, int(value))))
    if key == "keyboard-rate":
        return str(max(1, min(100, int(value))))
    raise ValueError(f"{key!r} is not a pointer or keyboard setting")


def set_value(key: str, value: object) -> str:
    """Remember one input setting and apply it to the running session."""
    if key not in KEYS:
        raise ValueError(f"{key!r} is not a pointer or keyboard setting")
    text = _format(key, value)
    if not _desktop_available():
        oxide.write_setting(key, text)
        return text
    try:
        reply = dbus.call(
            dbus.bus(system=False),
            OXIDE,
            OXIDE_PATH,
            OXIDE_INTERFACE,
            "ChangeInputSetting",
            "(ss)",
            (key, text),
            "(b)",
        )
    except dbus.ServiceUnavailable:
        oxide.write_setting(key, text)
        return text
    if not reply.unpack()[0]:
        raise ValueError("Oxide Desktop rejected that setting")
    return text
