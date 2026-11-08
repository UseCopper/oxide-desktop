"""Bluetooth adapters and devices, through BlueZ.

Discovery runs while the page is open.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk

from oxide_settings import bluetooth

from .. import widgets
from ..tasks import error_text, run_async
from .base import Page

REFRESH_INTERVAL = 3


class BluetoothPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Bluetooth",
            "bluetooth",
            keywords=("bluetooth", "wireless", "device", "pair", "headset", "mouse"),
        )
        self._busy = False
        self._closed = False
        self._timer = 0

        self.adapter_group = widgets.Group("Adapter")
        self.add(self.adapter_group)

        self.device_group = widgets.Group("Devices")
        self.add(self.device_group)

    # ------------------------------------------------------------ lifecycle

    def on_shown(self) -> None:
        self._closed = False
        self.reload()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(REFRESH_INTERVAL, self._tick)

    def on_hidden(self) -> None:
        self._stop_timer()
        self._stop_discovery_async()

    def close(self) -> None:
        self._closed = True
        self._stop_timer()
        self._stop_discovery_async()

    def _stop_timer(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    # -------------------------------------------------------------- loading

    def reload(self) -> None:
        if self._busy or self._closed:
            return
        self._busy = True
        self.load(self._load, self._loaded, self._failed)

    @staticmethod
    def _load():
        adapters = bluetooth.adapters()
        for adapter in adapters:
            if adapter.powered and not adapter.discovering:
                try:
                    bluetooth.start_discovery(adapter.path)
                except Exception:  # noqa: BLE001 - discovery is best effort
                    pass
        return adapters, bluetooth.devices()

    def _tick(self) -> bool:
        if self._closed:
            self._timer = 0
            return GLib.SOURCE_REMOVE
        self.reload()
        return GLib.SOURCE_CONTINUE

    def _loaded(self, result) -> None:
        self._busy = False
        if self._closed:
            return
        self.clear_error()
        self.adapter_group.set_visible(True)
        self.device_group.set_visible(True)
        adapters, devices = result
        self._adapters(adapters)
        self._devices(devices)

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        if not self._closed:
            self.adapter_group.clear()
            self.device_group.clear()
            self.adapter_group.set_visible(False)
            self.device_group.set_visible(False)
            self.show_error(err)

    # --------------------------------------------------------------- render

    def _adapters(self, adapters) -> None:
        self.adapter_group.clear()
        if not adapters:
            self.adapter_group.add_row(
                self._empty("No Bluetooth adapter", "bluetooth")
            )
            return

        for adapter in adapters:
            row = widgets.SwitchRow(
                adapter.name or "Bluetooth",
                adapter.address,
                "bluetooth",
            )
            row.set_active(adapter.powered)
            row.connect_toggled(
                lambda switch, active, path=adapter.path: self._toggle(path, active)
            )
            if adapter.discovering:
                row.add_suffix(widgets.Badge("Scanning", "accent"))
            self.adapter_group.add(row)

    def _devices(self, devices) -> None:
        self.device_group.clear()
        if not devices:
            self.device_group.add_row(self._empty("No devices", "bluetooth"))
            return

        for device in devices:
            state = (
                "connected"
                if device.connected
                else "paired"
                if device.paired
                else "nearby"
            )
            subtitle = device.address if state != "nearby" else f"{device.address} · nearby"
            row = widgets.Row(
                device.name,
                subtitle,
                device.icon or "bluetooth",
            )
            if device.connected:
                row.add_suffix(widgets.Badge("Connected", "accent"))
                button = self._button(
                    "Disconnect",
                    lambda path=device.path: bluetooth.disconnect(path),
                    f"Disconnected from {device.name}",
                )
            elif device.paired:
                row.add_suffix(widgets.Badge("Paired", "accent"))
                button = self._button(
                    "Connect",
                    lambda path=device.path: bluetooth.connect(path),
                    f"Connected to {device.name}",
                )
            else:
                button = self._button(
                    "Pair",
                    lambda path=device.path: bluetooth.pair(path),
                    f"Paired with {device.name}",
                )
            row.add_suffix(button)
            row.set_action(button)
            self.device_group.add(row)

    @staticmethod
    def _empty(title: str, icon: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(widgets.EmptyState(title, icon))
        return row

    # -------------------------------------------------------------- actions

    def _button(self, label: str, action, done_text: str) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.add_css_class("flat")

        def clicked(_button: Gtk.Button) -> None:
            run_async(
                action,
                lambda _result: self._done(done_text),
                self._action_failed,
            )

        button.connect("clicked", clicked)
        return button

    def _done(self, _text: str) -> None:
        self.reload()

    def _action_failed(self, err: BaseException) -> None:
        self.toast(error_text(err))
        self.reload()

    def _toggle(self, path: str, enabled: bool) -> None:
        run_async(
            lambda: bluetooth.set_powered(path, enabled),
            lambda _result: self._toggled(enabled),
            self._toggle_failed,
        )

    def _toggled(self, enabled: bool) -> None:
        self.reload()

    def _toggle_failed(self, err: BaseException) -> None:
        self.toast(error_text(err))
        self.reload()

    def _stop_discovery_async(self) -> None:
        run_async(self._stop_discovery, lambda _result: None, lambda _err: None)

    @staticmethod
    def _stop_discovery():
        try:
            for adapter in bluetooth.adapters():
                if adapter.powered:
                    try:
                        bluetooth.stop_discovery(adapter.path)
                    except Exception:  # noqa: BLE001 - already stopped is fine
                        pass
        except Exception:  # noqa: BLE001 - leaving a page is not an error
            pass
