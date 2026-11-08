"""Keyboard: repeat keys, and the layout the session is using."""

from __future__ import annotations

import gi

gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gio, Gtk

from oxide_settings import keyboard

from .. import widgets
from ..tasks import error_text, run_async
from .base import Page

KEYBOARD = "org.gnome.desktop.peripherals.keyboard"


def _settings() -> Gio.Settings | None:
    try:
        return Gio.Settings.new(KEYBOARD)
    except Exception:  # noqa: BLE001 - no schema is a desktop without it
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
            "Repeat Keys",
            "Hold a key to keep typing it.",
            "keyboard",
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
        change = Gtk.Button(label="Change…")
        change.add_css_class("flat")
        change.connect("clicked", self._change_layout)
        self.layout_row.add_suffix(change)
        self.layout_row.set_action(change)
        self.layout_group.add(self.layout_row)

        self.group.set_sensitive(self.settings is not None)
        if self.settings is None:
            self.group.add(
                widgets.Notice(
                    "Keyboard settings are not available",
                    "The desktop does not provide the keyboard settings schema.",
                    "info",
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

    # -------------------------------------------------------------- actions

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

    def _change_layout(self, _button: Gtk.Button) -> None:
        dialog = widgets.Dialog(
            "Keyboard Layout",
            "Choose the layout the session should type with.",
            self.get_root(),
        )
        dialog.set_default_size(520, 520)

        search = Gtk.SearchEntry()
        search.set_placeholder_text("Search layouts")
        dialog.add(search)

        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        listbox.add_css_class("zone-list")
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(300)
        scroll.set_child(listbox)
        dialog.add(scroll)

        layouts = keyboard.layouts()
        current = keyboard.current()

        def fill(query: str = "") -> None:
            while (child := listbox.get_first_child()) is not None:
                listbox.remove(child)
            needle = query.strip().lower()
            for layout in layouts:
                name = keyboard.label(layout)
                if needle and needle not in name.lower() and needle not in layout.lower():
                    continue
                row = Gtk.ListBoxRow()
                box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                box.set_margin_top(8)
                box.set_margin_bottom(8)
                box.set_margin_start(10)
                box.set_margin_end(10)
                label = Gtk.Label(label=name)
                label.set_xalign(0.0)
                label.set_hexpand(True)
                code = Gtk.Label(label=layout)
                code.add_css_class("row-subtitle")
                box.append(label)
                box.append(code)
                if layout == current:
                    box.append(widgets.Badge("Current", "accent"))
                row.set_child(box)
                row.layout = layout
                listbox.append(row)

        fill()
        search.connect("search-changed", lambda entry: fill(entry.get_text()))

        def activated(_list, row) -> None:
            layout = getattr(row, "layout", None)
            if not layout:
                return
            dialog.close()
            run_async(
                lambda: keyboard.set_layout(layout),
                lambda _result: self.reload(),
                self._failed,
            )

        listbox.connect("row-activated", activated)
        dialog.add_response("close", "Cancel")
        dialog.present()

    def _failed(self, err: BaseException) -> None:
        self.show_error(err)
