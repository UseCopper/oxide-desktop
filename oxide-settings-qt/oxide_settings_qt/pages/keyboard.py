from __future__ import annotations

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QListWidget, QListWidgetItem, QPushButton

from oxide_settings import keyboard

from .. import widgets
from ..tasks import run_async
from .base import Page

KEYBOARD = "org.gnome.desktop.peripherals.keyboard"


def _settings() -> Gio.Settings | None:
    try:
        return Gio.Settings.new(KEYBOARD)
    except Exception:  # noqa: BLE001 - a desktop without the schema
        return None


class KeyboardPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Keyboard",
            "keyboard",
            keywords=("keyboard", "layout", "repeat", "typing", "keys"),
        )
        self.settings = _settings()

        self.group = widgets.Group("Keyboard")
        self.add(self.group)
        self.repeat = widgets.SwitchRow(
            "Repeat Keys", "Hold a key to keep typing it.", "keyboard"
        )
        self.repeat.connect_toggled(self._set_repeat)
        self.group.add(self.repeat)

        self.delay = widgets.SliderRow(
            "Delay",
            "How long a key is held before it repeats.",
            "keyboard",
            minimum=100,
            maximum=1000,
            step=10,
            fmt=lambda value: f"{round(value)} ms",
        )
        self.delay.connect_changed(self._set_delay)
        self.group.add(self.delay)

        self.speed = widgets.SliderRow(
            "Speed",
            "How quickly a held key repeats.",
            "keyboard",
            minimum=1,
            maximum=100,
            step=1,
            fmt=lambda value: f"{round(value)} /s",
        )
        self.speed.connect_changed(self._set_speed)
        self.group.add(self.speed)

        self.layout_group = widgets.Group("Layout")
        self.add(self.layout_group)
        self.layout_row = widgets.Row("Layout", "", "keyboard")
        change = QPushButton("Change…")
        change.setProperty("flat", True)
        change.clicked.connect(self._change_layout)
        self.layout_row.add_suffix(change)
        self.layout_row.set_action(change)
        self.layout_group.add(self.layout_row)

        self.group.setEnabled(self.settings is not None)
        if self.settings is None:
            self.group.add(
                widgets.Notice(
                    "Keyboard settings are not available",
                    "The desktop does not provide the keyboard settings schema.",
                    "info",
                )
            )

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        layout = keyboard.current()
        self.layout_row.set_subtitle(keyboard.label(layout))
        if self.settings is None:
            return
        self.repeat.set_active(self.settings.get_boolean("repeat"))
        self.delay.set_value(self.settings.get_uint("delay"))
        interval = max(1, self.settings.get_uint("repeat-interval"))
        self.speed.set_value(max(1, min(100, round(1000 / interval))))

    def _set_repeat(self, _row: widgets.SwitchRow, active: bool) -> None:
        if self.settings is not None:
            self.settings.set_boolean("repeat", active)

    def _set_delay(self, value: float) -> None:
        if self.settings is not None:
            self.settings.set_uint("delay", round(value))

    def _set_speed(self, value: float) -> None:
        if self.settings is not None:
            interval = max(1, round(1000 / max(1, value)))
            self.settings.set_uint("repeat-interval", interval)

    def _change_layout(self) -> None:
        dialog = widgets.Dialog(
            "Keyboard Layout",
            "Choose the layout the session should type with.",
            self.window(),
        )
        dialog.setMinimumSize(520, 520)

        search = QLineEdit()
        search.setPlaceholderText("Search layouts")
        dialog.add(search)

        listing = QListWidget()
        listing.setMinimumHeight(300)
        dialog.add(listing)
        layouts = keyboard.layouts()
        current = keyboard.current()

        def fill(query: str = "") -> None:
            listing.clear()
            needle = query.strip().lower()
            for code in layouts:
                name = keyboard.label(code)
                if needle and needle not in name.lower() and needle not in code.lower():
                    continue
                item = QListWidgetItem(f"{name}   ·   {code}")
                item.setData(Qt.UserRole, code)
                listing.addItem(item)
                if code == current:
                    listing.setCurrentItem(item)

        fill()
        search.textChanged.connect(fill)

        def activated(item: QListWidgetItem) -> None:
            code = item.data(Qt.UserRole)
            if not code:
                return
            dialog.accept()
            run_async(
                lambda: keyboard.set_layout(code),
                lambda _result: self.reload(),
                self.show_error,
            )

        listing.itemActivated.connect(activated)
        listing.itemDoubleClicked.connect(activated)
        dialog.add_response("cancel", "Cancel")
        dialog.present()
