"""Network devices, through NetworkManager."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk

from oxide_settings import network

from .. import widgets
from .base import Page

REFRESH_INTERVAL = 8


class NetworkPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Network",
            "network",
            keywords=("network", "wired", "ethernet", "lan", "modem", "vpn", "internet"),
        )
        self._busy = False
        self._closed = False
        self._timer = 0

        self.group = widgets.Group("Devices")
        self.add(self.group)

    # ------------------------------------------------------------ lifecycle

    def on_shown(self) -> None:
        self._closed = False
        self.reload()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(REFRESH_INTERVAL, self._tick)

    def on_hidden(self) -> None:
        self._stop_timer()

    def close(self) -> None:
        self._closed = True
        self._stop_timer()

    def _stop_timer(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    # -------------------------------------------------------------- loading

    def reload(self) -> None:
        if self._busy or self._closed:
            return
        self._busy = True
        self.load(self._devices, self._loaded, self._failed)

    @staticmethod
    def _devices():
        return [
            device
            for device in network.devices()
            if device.kind != "wifi" and device.name != "lo"
        ]

    def _tick(self) -> bool:
        if self._closed:
            self._timer = 0
            return GLib.SOURCE_REMOVE
        self.reload()
        return GLib.SOURCE_CONTINUE

    def _loaded(self, devices) -> None:
        self._busy = False
        if self._closed:
            return
        self.clear_error()
        self.group.set_visible(True)
        self.group.clear()
        if not devices:
            self.group.add_row(self._empty())
            return

        for device in devices:
            detail = device.state
            if device.connection:
                detail += f" · {device.connection}"
            if device.kind == "modem":
                detail += " · modem"
            row = widgets.Row(
                device.name,
                detail,
                "ethernet" if device.kind == "ethernet" else "network",
            )
            if device.connection:
                row.add_suffix(widgets.Badge("Connected", "accent"))
            self.group.add(row)

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        if not self._closed:
            self.group.clear()
            self.group.set_visible(False)
            self.show_error(err)

    @staticmethod
    def _empty() -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(widgets.EmptyState("No network devices", "network"))
        return row
