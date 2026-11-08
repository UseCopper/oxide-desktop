"""Display: the monitors the session is drawing on.

Mode changes belong to the compositor; what a settings app can honestly show
here is the outputs that exist and how each one is currently configured.
"""

from __future__ import annotations

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk

from .. import widgets
from .base import Page


def _monitor_name(monitor: Gdk.Monitor, index: int) -> str:
    model = (monitor.get_model() or "").strip()
    manufacturer = (monitor.get_manufacturer() or "").strip()
    if model:
        return f"{manufacturer} {model}".strip()
    description = (monitor.get_description() or "").strip()
    return description or f"Display {index + 1}"


class DisplayPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Display",
            "display",
            keywords=("display", "monitor", "resolution", "refresh", "scaling"),
        )
        self.group = widgets.Group("Monitors")
        self.add(self.group)
        self.add(
            widgets.Notice(
                "Display modes",
                "Resolution and refresh rate are chosen by the compositor. "
                "This page reports what each connected display is using.",
                "info",
                "info",
            )
        )

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        display = Gdk.Display.get_default()
        monitors = display.get_monitors() if display is not None else None
        self.group.clear()
        if monitors is None or monitors.get_n_items() == 0:
            self.group.add_row(self._empty("No displays", "display"))
            return

        current = None
        root = self.get_root()
        surface = root.get_surface() if root is not None else None
        if display is not None and surface is not None:
            current = display.get_monitor_at_surface(surface)

        for index in range(monitors.get_n_items()):
            monitor = monitors.get_item(index)
            if monitor is None:
                continue
            geometry = monitor.get_geometry()
            refresh = monitor.get_refresh_rate()
            scale = monitor.get_scale()
            details = [f"{geometry.width} × {geometry.height}"]
            if refresh:
                details.append(f"{refresh / 1000:g} Hz")
            details.append(f"{scale * 100:.0f}%")

            row = widgets.Row(
                _monitor_name(monitor, index),
                " · ".join(details),
                "display",
            )
            if monitor == current:
                row.add_suffix(widgets.Badge("This display", "accent"))
            self.group.add(row)

    @staticmethod
    def _empty(title: str, icon: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(widgets.EmptyState(title, icon))
        return row
