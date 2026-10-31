"""Bluetooth adapters and devices, through BlueZ.

Discovery runs while the page is open. There is no scan button: the page is
what asks the adapter to look, every few seconds, and the list is what it has
found. Turning the adapter on starts it; closing the window stops it.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GLib, Gtk

from oxide_settings import bluetooth

from ..util import add, clear, empty_row, run_async
from .base import Page

REFRESH_INTERVAL = 3


class BluetoothPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Bluetooth")
        self.set_icon_name("bluetooth-active-symbolic")
        self._busy = False
        self._closed = False

        self.adapter_group = Adw.PreferencesGroup(title="Adapter")
        self.add(self.adapter_group)

        self.device_group = Adw.PreferencesGroup(title="Devices")
        self.add(self.device_group)

        self._busy = True
        run_async(self._load, self._loaded, self._failed)
        self._timer = GLib.timeout_add_seconds(REFRESH_INTERVAL, self._tick)

    def reload(self) -> None:
        if self._busy or self._closed:
            return
        self._busy = True
        run_async(self._load, self._loaded, self._failed)

    @staticmethod
    def _load():
        adapters = bluetooth.adapters()
        # A powered adapter that is not discovering is one nobody is looking
        # through. Ask it again; "already discovering" is not an error worth
        # showing and is caught here rather than reaching the page.
        for adapter in adapters:
            if adapter.powered and not adapter.discovering:
                try:
                    bluetooth.start_discovery(adapter.path)
                except Exception:
                    pass
        return adapters, bluetooth.devices()

    def _tick(self) -> bool:
        if self._closed:
            return GLib.SOURCE_REMOVE
        if not self._busy:
            self._busy = True
            run_async(self._load, self._loaded, self._failed)
        return GLib.SOURCE_CONTINUE

    def _loaded(self, result) -> None:
        self._busy = False
        if self._closed:
            return
        self.clear_error()
        adapters, devices = result
        clear(self.adapter_group)
        if not adapters:
            add(self.adapter_group, empty_row("No Bluetooth adapter", "bluetooth-disabled-symbolic"))
        for adapter in adapters:
            switch = Adw.SwitchRow(
                title=adapter.name or "Bluetooth",
                subtitle=f"{adapter.address}{' · discovering' if adapter.discovering else ''}",
            )
            switch.add_prefix(Gtk.Image.new_from_icon_name("bluetooth-active-symbolic"))
            switch.set_active(adapter.powered)
            switch.connect("notify::active", self._toggled, adapter)
            add(self.adapter_group, switch)
        self._devices(devices)

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        if self._closed:
            return
        # The timer retries; a missing BlueZ is shown as the page's error.
        self.show_error(err)

    def _devices(self, devices) -> None:
        clear(self.device_group)
        if not devices:
            add(self.device_group, empty_row("No devices", "bluetooth-symbolic"))
            return
        for device in devices:
            state = "connected" if device.connected else "paired" if device.paired else "nearby"
            action = Adw.ActionRow(title=device.name, subtitle=f"{device.address} · {state}")
            action.add_prefix(Gtk.Image.new_from_icon_name(device.icon or "bluetooth-symbolic"))
            if device.connected:
                action.add_suffix(
                    self._button("Disconnect", lambda path=device.path: bluetooth.disconnect(path), f"Disconnected from {device.name}")
                )
            elif device.paired:
                action.add_suffix(
                    self._button("Connect", lambda path=device.path: bluetooth.connect(path), f"Connected to {device.name}")
                )
            else:
                action.add_suffix(
                    self._button("Pair", lambda path=device.path: bluetooth.pair(path), f"Paired with {device.name}")
                )
            add(self.device_group, action)

    def _button(self, label: str, action, done_text: str) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.add_css_class("flat")

        def clicked(_button) -> None:
            run_async(
                action,
                lambda _: (self.toast(done_text), self.reload()),
                self.failed_action,
            )

        button.connect("clicked", clicked)
        return button

    def _toggled(self, switch: Adw.SwitchRow, _pspec, adapter: bluetooth.Adapter) -> None:
        enabled = switch.get_active()
        run_async(
            lambda: bluetooth.set_powered(adapter.path, enabled),
            lambda _: (self.toast(f"Bluetooth {'on' if enabled else 'off'}"), self.reload()),
            self._toggle_failed,
        )

    def _toggle_failed(self, err: BaseException) -> None:
        # Put the switch back to what the adapter is actually doing. A refused
        # power change that leaves the row saying "on" is a row that lies.
        self.failed_action(err)
        self.reload()

    def close(self) -> None:
        """Stop looking when the window goes; a radio left scanning is a battery
        left running for nobody."""
        self._closed = True
        timer = getattr(self, "_timer", 0)
        if timer:
            GLib.source_remove(timer)
            self._timer = 0
        try:
            for adapter in bluetooth.adapters():
                if adapter.powered:
                    try:
                        bluetooth.stop_discovery(adapter.path)
                    except Exception:
                        pass
        except Exception:
            pass
