from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QListWidget, QListWidgetItem, QPushButton

from oxide_settings import keyboard, peripherals

from .. import widgets
from ..tasks import error_text, run_async
from .base import Page


class KeyboardPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Keyboard",
            "keyboard",
            keywords=("keyboard", "layout", "repeat", "typing", "keys"),
        )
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

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        # `keyboard.current()` may run `localectl`, which is a process this
        # window should not wait for between two frames of the slide.
        self.load(self._snapshot, self._loaded, self.show_error)

    @staticmethod
    def _snapshot():
        return peripherals.current(), keyboard.current()

    def _loaded(self, result) -> None:
        current, layout = result
        self.repeat.set_active(current.keyboard_repeat)
        self.delay.set_value(current.keyboard_delay)
        self.speed.set_value(current.keyboard_rate)
        self.layout_row.set_subtitle(keyboard.label(layout))

    def _set_repeat(self, _row: widgets.SwitchRow, active: bool) -> None:
        self._set("keyboard-repeat", active)

    def _set_delay(self, value: float) -> None:
        self._set("keyboard-delay", round(value))

    def _set_speed(self, value: float) -> None:
        self._set("keyboard-rate", round(value))

    def _set(self, key: str, value: object) -> None:
        run_async(
            lambda: peripherals.set_value(key, value),
            lambda _result: None,
            self.show_error,
        )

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
        layouts: list[str] = []
        current = ""
        loading = QListWidgetItem("Loading layouts…")
        loading.setFlags(Qt.ItemFlag.NoItemFlags)
        listing.addItem(loading)
        search.setEnabled(False)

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
            if not listing.count():
                empty = QListWidgetItem("No matching layouts")
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                listing.addItem(empty)

        def loaded(result) -> None:
            nonlocal current
            found, selected = result
            layouts.extend(found)
            current = selected
            search.setEnabled(True)
            fill(search.text())

        def failed(err: BaseException) -> None:
            listing.clear()
            item = QListWidgetItem(error_text(err))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            listing.addItem(item)

        run_async(
            lambda: (keyboard.layouts(), keyboard.current()),
            loaded,
            failed,
        )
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
