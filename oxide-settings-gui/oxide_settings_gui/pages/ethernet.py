"""Wired networks, through NetworkManager."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GLib

from oxide_settings import network

from ..util import add, clear, empty_row, run_async
from .base import Page

REFRESH_INTERVAL = 8


class EthernetPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Ethernet")
        self.set_icon_name("network-wired-symbolic")
        self._busy = False
        self.group = Adw.PreferencesGroup(
            title="Wired",
            description="Ports and the connection each one is carrying.",
        )
        self.add(self.group)
        self.reload()
        GLib.timeout_add_seconds(REFRESH_INTERVAL, self._tick)

    def reload(self) -> None:
        if self._busy:
            return
        self._busy = True
        run_async(self._devices, self._loaded, self._failed)

    @staticmethod
    def _devices():
        return [device for device in network.devices() if device.kind == "ethernet"]

    def _tick(self) -> bool:
        self.reload()
        return True

    def _loaded(self, devices) -> None:
        self._busy = False
        self.clear_error()
        clear(self.group)
        if not devices:
            add(self.group, empty_row("No wired devices", "network-wired-symbolic"))
            return
        for device in devices:
            detail = device.state
            if device.connection:
                detail += f" · {device.connection}"
            add(
                self.group,
                self._row(device.name, detail),
            )

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        self.show_error(err)

    @staticmethod
    def _row(name: str, detail: str) -> Adw.ActionRow:
        from gi.repository import Gtk

        action = Adw.ActionRow(title=name, subtitle=detail)
        action.add_prefix(Gtk.Image.new_from_icon_name("network-wired-symbolic"))
        return action
