"""Bluetooth adapters and devices, through BlueZ."""

from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk

from oxide_settings import bluetooth

from ..util import add, clear, empty_row
from .base import Page


class BluetoothPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Bluetooth")
        self.set_icon_name("bluetooth-active-symbolic")

        self.adapter_group = Adw.PreferencesGroup(title="Adapter")
        self.scan_button = Gtk.Button(icon_name="view-refresh-symbolic")
        self.scan_button.set_tooltip_text("Scan for devices")
        self.scan_button.add_css_class("flat")
        self.scan_button.connect("clicked", self._scan)
        self.adapter_group.set_header_suffix(self.scan_button)
        self.add(self.adapter_group)

        self.device_group = Adw.PreferencesGroup(title="Devices")
        self.add(self.device_group)

        self.reload()

    def reload(self) -> None:
        self.load(lambda: (bluetooth.adapters(), bluetooth.devices()), self._loaded)

    def _loaded(self, result) -> None:
        adapters, devices = result
        clear(self.adapter_group)
        powered = [adapter for adapter in adapters if adapter.powered]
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
        self.scan_button.set_sensitive(bool(powered))
        self._fill_devices(devices)

    def _fill_devices(self, devices) -> None:
        clear(self.device_group)
        if not devices:
            add(self.device_group, empty_row("No devices", "bluetooth-symbolic"))
            return
        for device in devices:
            state = "connected" if device.connected else "paired" if device.paired else "nearby"
            action = Adw.ActionRow(title=device.name, subtitle=f"{device.address} · {state}")
            action.add_prefix(Gtk.Image.new_from_icon_name(device.icon or "bluetooth-symbolic"))
            if device.connected:
                action.add_suffix(self._button("Disconnect", lambda d=device: bluetooth.disconnect(d.path), f"Disconnected from {device.name}"))
            elif device.paired:
                action.add_suffix(self._button("Connect", lambda d=device: bluetooth.connect(d.path), f"Connected to {device.name}"))
            else:
                action.add_suffix(self._button("Pair", lambda d=device: bluetooth.pair(d.path), f"Paired with {device.name}"))
            add(self.device_group, action)

    def _button(self, label: str, action, done_text: str) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.add_css_class("flat")

        def clicked(_button) -> None:
            self.load(
                action,
                lambda _: (self.toast(done_text), self.reload()),
                self.failed_action,
            )

        button.connect("clicked", clicked)
        return button

    def _toggled(self, switch: Adw.SwitchRow, _pspec, adapter: bluetooth.Adapter) -> None:
        enabled = switch.get_active()
        self.load(
            lambda: bluetooth.set_powered(adapter.path, enabled),
            lambda _: (self.toast(f"Bluetooth {'on' if enabled else 'off'}"), self.reload()),
            self.failed_action,
        )

    def _scan(self, _button: Gtk.Button) -> None:
        powered = [adapter for adapter in bluetooth.adapters() if adapter.powered]
        if not powered:
            self.toast("Turn Bluetooth on first")
            return
        self.scan_button.set_sensitive(False)
        self.toast("Scanning for devices…")

        def scan():
            started = []
            try:
                for adapter in powered:
                    bluetooth.start_discovery(adapter.path)
                    started.append(adapter)
                time.sleep(8.0)
            finally:
                for adapter in started:
                    try:
                        bluetooth.stop_discovery(adapter.path)
                    except Exception:
                        pass
            return bluetooth.devices()

        def done(_devices):
            self.scan_button.set_sensitive(True)
            self.reload()

        def failed(err):
            self.scan_button.set_sensitive(True)
            self.failed_action(err)

        self.load(scan, done, failed)
