from __future__ import annotations

import re
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio

from .. import widgets
from .base import Page

MOUSE = "org.gnome.desktop.peripherals.mouse"
TOUCHPAD = "org.gnome.desktop.peripherals.touchpad"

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


def _input_hardware() -> tuple[bool, bool]:
    """Whether a mouse and a touchpad are actually present.

    The GNOME schemas exist on machines with no touchpad, so the settings
    keys alone cannot decide whether to show the Touchpad section.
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


def _settings(schema: str) -> Gio.Settings | None:
    try:
        return Gio.Settings.new(schema)
    except Exception:  # noqa: BLE001 - a desktop without the schema
        return None


class MousePage(Page):
    @classmethod
    def available(cls) -> bool:
        mouse, touchpad = _input_hardware()
        return mouse or touchpad

    def __init__(self) -> None:
        has_mouse, has_touchpad = _input_hardware()
        if has_mouse and has_touchpad:
            title, icon_name = "Mouse/Trackpad", "mouse"
        elif has_mouse:
            title, icon_name = "Mouse", "mouse"
        elif has_touchpad:
            title, icon_name = "Touchpad", "touchpad"
        else:
            title, icon_name = "Mouse/Trackpad", "mouse"
        super().__init__(
            title,
            icon_name,
            keywords=(
                "mouse",
                "trackpad",
                "touchpad",
                "pointer",
                "scroll",
                "tap",
            ),
        )
        self.has_mouse = has_mouse
        self.has_touchpad = has_touchpad
        self.mouse = _settings(MOUSE) if has_mouse else None
        self.touchpad = _settings(TOUCHPAD) if has_touchpad else None

        self.speed = None
        self.mouse_natural = None
        self.acceleration = None
        self.tap = None
        self.touchpad_natural = None
        self.typing = None
        self.touchpad_speed = None

        if has_mouse:
            self._build_mouse()
        if has_touchpad:
            self._build_touchpad()
        if not has_mouse and not has_touchpad:
            self.add(
                widgets.Notice(
                    "No pointer devices found",
                    "No mouse or touchpad was detected.",
                    "info",
                )
            )

    def _build_mouse(self) -> None:
        self.mouse_group = widgets.Group("Mouse")
        self.add(self.mouse_group)
        if self.mouse is None:
            self.mouse_group.add(
                widgets.Notice(
                    "Pointer settings are not available",
                    "The desktop does not provide the pointer settings schema.",
                    "info",
                )
            )
            return
        self.speed = widgets.SliderRow(
            "Pointer Speed",
            "",
            "mouse",
            minimum=-1,
            maximum=1,
            step=0.1,
            fmt=lambda value: f"{value:+.1f}",
        )
        self.speed.connect_changed(self._set_mouse_speed)
        self.mouse_group.add(self.speed)

        self.mouse_natural = widgets.SwitchRow(
            "Natural Scrolling", "Scrolling moves the content.", "mouse"
        )
        self.mouse_natural.connect_toggled(
            lambda _row, active: self._set_bool(self.mouse, "natural-scroll", active)
        )
        self.mouse_group.add(self.mouse_natural)

        self.acceleration = widgets.SwitchRow(
            "Mouse Acceleration", "Recommended for most people.", "mouse"
        )
        self.acceleration.connect_toggled(self._set_acceleration)
        self.mouse_group.add(self.acceleration)

    def _build_touchpad(self) -> None:
        self.touchpad_group = widgets.Group("Touchpad")
        self.add(self.touchpad_group)
        if self.touchpad is None:
            self.touchpad_group.add(
                widgets.Notice(
                    "Touchpad settings are not available",
                    "The desktop does not provide the touchpad settings schema.",
                    "info",
                )
            )
            return
        self.tap = widgets.SwitchRow(
            "Tap to Click", "Tap the touchpad to click.", "touchpad"
        )
        self.tap.connect_toggled(
            lambda _row, active: self._set_bool(self.touchpad, "tap-to-click", active)
        )
        self.touchpad_group.add(self.tap)

        self.touchpad_natural = widgets.SwitchRow(
            "Natural Scrolling", "Scrolling moves the content.", "touchpad"
        )
        self.touchpad_natural.connect_toggled(
            lambda _row, active: self._set_bool(
                self.touchpad, "natural-scroll", active
            )
        )
        self.touchpad_group.add(self.touchpad_natural)

        self.typing = widgets.SwitchRow(
            "Disable While Typing",
            "Ignore touches while keys are being pressed.",
            "keyboard",
        )
        self.typing.connect_toggled(
            lambda _row, active: self._set_bool(
                self.touchpad, "disable-while-typing", active
            )
        )
        self.touchpad_group.add(self.typing)

        self.touchpad_speed = widgets.SliderRow(
            "Pointer Speed",
            "",
            "touchpad",
            minimum=-1,
            maximum=1,
            step=0.1,
            fmt=lambda value: f"{value:+.1f}",
        )
        self.touchpad_speed.connect_changed(self._set_touchpad_speed)
        self.touchpad_group.add(self.touchpad_speed)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        if self.mouse is not None and self.speed is not None:
            self.speed.set_value(self.mouse.get_double("speed"))
            assert self.mouse_natural is not None
            self.mouse_natural.set_active(self.mouse.get_boolean("natural-scroll"))
            assert self.acceleration is not None
            self.acceleration.set_active(
                self.mouse.get_string("accel-profile") != "flat"
            )
        if self.touchpad is not None and self.touchpad_speed is not None:
            assert self.tap is not None
            self.tap.set_active(self.touchpad.get_boolean("tap-to-click"))
            assert self.touchpad_natural is not None
            self.touchpad_natural.set_active(
                self.touchpad.get_boolean("natural-scroll")
            )
            assert self.typing is not None
            self.typing.set_active(
                self.touchpad.get_boolean("disable-while-typing")
            )
            self.touchpad_speed.set_value(self.touchpad.get_double("speed"))

    def _set_mouse_speed(self, value: float) -> None:
        if self.mouse is not None:
            self.mouse.set_double("speed", round(value, 2))

    def _set_touchpad_speed(self, value: float) -> None:
        if self.touchpad is not None:
            self.touchpad.set_double("speed", round(value, 2))

    @staticmethod
    def _set_bool(settings: Gio.Settings | None, key: str, value: bool) -> None:
        if settings is not None:
            settings.set_boolean(key, value)

    def _set_acceleration(self, _row: widgets.SwitchRow, active: bool) -> None:
        if self.mouse is not None:
            self.mouse.set_string(
                "accel-profile", "default" if active else "flat"
            )
