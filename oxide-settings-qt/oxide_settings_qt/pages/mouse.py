from __future__ import annotations

from oxide_settings import peripherals

from .. import widgets
from ..tasks import run_async
from .base import Page


class MousePage(Page):
    @classmethod
    def available(cls) -> bool:
        mouse, touchpad = peripherals.hardware()
        return mouse or touchpad

    def __init__(self) -> None:
        has_mouse, has_touchpad = peripherals.hardware()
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

        self.speed = widgets.SliderRow(
            "Pointer Speed",
            "",
            "mouse",
            minimum=-1,
            maximum=1,
            step=0.1,
            fmt=lambda value: f"{value:+.1f}",
        )
        self.speed.connect_changed(lambda value: self._set("mouse-speed", value))
        self.mouse_group.add(self.speed)

        self.mouse_natural = widgets.SwitchRow(
            "Natural Scrolling", "Scrolling moves the content.", "mouse"
        )
        self.mouse_natural.connect_toggled(
            lambda _row, active: self._set("mouse-natural-scroll", active)
        )
        self.mouse_group.add(self.mouse_natural)

        self.acceleration = widgets.SwitchRow(
            "Mouse Acceleration", "Recommended for most people.", "mouse"
        )
        self.acceleration.connect_toggled(
            lambda _row, active: self._set("mouse-acceleration", active)
        )
        self.mouse_group.add(self.acceleration)

    def _build_touchpad(self) -> None:
        self.touchpad_group = widgets.Group("Touchpad")
        self.add(self.touchpad_group)

        self.tap = widgets.SwitchRow(
            "Tap to Click", "Tap the touchpad to click.", "touchpad"
        )
        self.tap.connect_toggled(
            lambda _row, active: self._set("touchpad-tap-to-click", active)
        )
        self.touchpad_group.add(self.tap)

        self.touchpad_natural = widgets.SwitchRow(
            "Natural Scrolling", "Scrolling moves the content.", "touchpad"
        )
        self.touchpad_natural.connect_toggled(
            lambda _row, active: self._set("touchpad-natural-scroll", active)
        )
        self.touchpad_group.add(self.touchpad_natural)

        self.typing = widgets.SwitchRow(
            "Disable While Typing",
            "Ignore touches while keys are being pressed.",
            "keyboard",
        )
        self.typing.connect_toggled(
            lambda _row, active: self._set(
                "touchpad-disable-while-typing", active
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
        self.touchpad_speed.connect_changed(
            lambda value: self._set("touchpad-speed", value)
        )
        self.touchpad_group.add(self.touchpad_speed)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(peripherals.current, self._loaded, self.show_error)

    def _loaded(self, current) -> None:
        if self.has_mouse:
            self.speed.set_value(current.mouse_speed)
            self.mouse_natural.set_active(current.mouse_natural_scroll)
            self.acceleration.set_active(current.mouse_acceleration)
        if self.has_touchpad:
            self.tap.set_active(current.touchpad_tap_to_click)
            self.touchpad_natural.set_active(current.touchpad_natural_scroll)
            self.typing.set_active(current.touchpad_disable_while_typing)
            self.touchpad_speed.set_value(current.touchpad_speed)

    def _set(self, key: str, value: object) -> None:
        run_async(
            lambda: peripherals.set_value(key, value),
            lambda _result: None,
            self.show_error,
        )
