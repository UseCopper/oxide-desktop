"""Mouse and touchpad: speed, scrolling and the touchpad's taps."""

from __future__ import annotations

import gi

gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gio, Gtk

from .. import widgets
from .base import Page

MOUSE = "org.gnome.desktop.peripherals.mouse"
TOUCHPAD = "org.gnome.desktop.peripherals.touchpad"


def _settings(schema: str) -> Gio.Settings | None:
    try:
        return Gio.Settings.new(schema)
    except Exception:  # noqa: BLE001 - no schema is a desktop without it
        return None


class MousePage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Mouse/Trackpad",
            "mouse",
            keywords=("mouse", "trackpad", "touchpad", "pointer", "scroll", "tap"),
        )
        self.mouse = _settings(MOUSE)
        self.touchpad = _settings(TOUCHPAD)

        self.mouse_group = widgets.Group("Mouse")
        self.add(self.mouse_group)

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
            "Natural Scrolling",
            "Scrolling moves the content.",
            "mouse",
        )
        self.mouse_natural.connect_toggled(
            lambda _row, active: self._set_bool(self.mouse, "natural-scroll", active)
        )
        self.mouse_group.add(self.mouse_natural)

        self.acceleration = widgets.SwitchRow(
            "Mouse Acceleration",
            "Recommended for most people.",
            "mouse",
        )
        self.acceleration.connect_toggled(self._set_acceleration)
        self.mouse_group.add(self.acceleration)

        self.touchpad_group = widgets.Group("Touchpad")
        self.add(self.touchpad_group)

        self.tap = widgets.SwitchRow(
            "Tap to Click",
            "Tap the touchpad to click.",
            "mouse",
        )
        self.tap.connect_toggled(
            lambda _row, active: self._set_bool(self.touchpad, "tap-to-click", active)
        )
        self.touchpad_group.add(self.tap)

        self.touchpad_natural = widgets.SwitchRow(
            "Natural Scrolling",
            "Scrolling moves the content.",
            "mouse",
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
            "mouse",
            minimum=-1,
            maximum=1,
            step=0.1,
            fmt=lambda value: f"{value:+.1f}",
        )
        self.touchpad_speed.connect_changed(self._set_touchpad_speed)
        self.touchpad_group.add(self.touchpad_speed)

        self._set_sensitive(bool(self.mouse), bool(self.touchpad))

    def on_shown(self) -> None:
        self.reload()

    def _set_sensitive(self, has_mouse: bool, has_touchpad: bool) -> None:
        self.mouse_group.set_sensitive(has_mouse)
        self.touchpad_group.set_sensitive(has_touchpad)
        if not has_mouse:
            self.mouse_group.add(
                widgets.Notice(
                    "Pointer settings are not available",
                    "The desktop does not provide the pointer settings schema.",
                    "info",
                    "info",
                )
            )
        if not has_touchpad:
            self.touchpad_group.add(
                widgets.Notice(
                    "Touchpad settings are not available",
                    "The desktop does not provide the touchpad settings schema.",
                    "info",
                    "info",
                )
            )

    def reload(self) -> None:
        if self.mouse is not None:
            self.speed.set_value(self.mouse.get_double("speed"))
            self.mouse_natural.set_active(self.mouse.get_boolean("natural-scroll"))
            self.acceleration.set_active(
                self.mouse.get_string("accel-profile") != "flat"
            )
        if self.touchpad is not None:
            self.tap.set_active(self.touchpad.get_boolean("tap-to-click"))
            self.touchpad_natural.set_active(
                self.touchpad.get_boolean("natural-scroll")
            )
            self.typing.set_active(
                self.touchpad.get_boolean("disable-while-typing")
            )
            self.touchpad_speed.set_value(self.touchpad.get_double("speed"))

    # -------------------------------------------------------------- actions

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
            self.mouse.set_string("accel-profile", "default" if active else "flat")
