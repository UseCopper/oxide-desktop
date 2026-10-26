"""Wi-Fi and wired networks, through NetworkManager."""

from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk

from oxide_settings import network

from ..util import add, clear, empty_row, row
from .base import Page

SIGNAL_ICONS = {
    "excellent": "network-wireless-signal-excellent-symbolic",
    "good": "network-wireless-signal-good-symbolic",
    "ok": "network-wireless-signal-ok-symbolic",
    "weak": "network-wireless-signal-weak-symbolic",
    "none": "network-wireless-signal-none-symbolic",
}


def signal_icon(strength: int) -> str:
    if strength >= 80:
        return SIGNAL_ICONS["excellent"]
    if strength >= 60:
        return SIGNAL_ICONS["good"]
    if strength >= 40:
        return SIGNAL_ICONS["ok"]
    if strength > 0:
        return SIGNAL_ICONS["weak"]
    return SIGNAL_ICONS["none"]


class NetworkPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Network")
        self.set_icon_name("network-wireless-symbolic")

        wireless = Adw.PreferencesGroup(title="Wireless")
        self.wifi = Adw.SwitchRow(title="Wi-Fi", subtitle="Reading the radio…")
        self._wifi_handler = self.wifi.connect("notify::active", self._wifi_toggled)
        wireless.add(self.wifi)

        self.scan_row = Adw.ActionRow(
            title="Scan",
            subtitle="Ask NetworkManager for a fresh list of networks",
        )
        self.scan_button = Gtk.Button(label="Scan")
        self.scan_button.add_css_class("flat")
        self.scan_button.connect("clicked", self._scan)
        self.scan_row.add_suffix(self.scan_button)
        wireless.add(self.scan_row)
        self.add(wireless)

        self.networks_group = Adw.PreferencesGroup(title="Networks")
        self.add(self.networks_group)

        self.wired_group = Adw.PreferencesGroup(title="Wired")
        self.add(self.wired_group)

        self.reload()

    def reload(self) -> None:
        self.load(
            lambda: (network.wifi_enabled(), network.devices(), network.wifi_networks()),
            self._loaded,
        )

    def _loaded(self, result) -> None:
        enabled, devices, networks = result
        self._set_wifi(enabled)
        self.wifi.set_subtitle(f"{len(networks)} in range" if networks else "No networks in range")
        self._fill_networks(networks)
        wired = [device for device in devices if device.kind == "ethernet"]
        clear(self.wired_group)
        if not wired:
            add(self.wired_group, empty_row("No wired devices", "network-wired-symbolic"))
        for device in wired:
            detail = device.state
            if device.connection:
                detail += f" · {device.connection}"
            add(self.wired_group, row(device.name, detail, "network-wired-symbolic"))

    def _set_wifi(self, enabled: bool) -> None:
        self.wifi.handler_block(self._wifi_handler)
        self.wifi.set_active(enabled)
        self.wifi.handler_unblock(self._wifi_handler)

    def _wifi_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        enabled = row.get_active()
        self.load(
            lambda: network.set_wifi_enabled(enabled),
            lambda _: (self.toast("Wi-Fi on" if enabled else "Wi-Fi off"), self.reload()),
            self.failed_action,
        )

    def _scan(self, _button: Gtk.Button) -> None:
        self.scan_button.set_sensitive(False)
        self.scan_button.set_label("Scanning…")

        def scan():
            network.scan()
            # RequestScan returns before the scan has happened; the access point
            # list is what it found last time until it has. Give it a moment.
            time.sleep(2.0)
            return network.wifi_networks()

        def done(networks):
            self.scan_button.set_sensitive(True)
            self.scan_button.set_label("Scan")
            self._fill_networks(networks)
            self.toast(f"{len(networks)} networks in range")

        def failed(err):
            self.scan_button.set_sensitive(True)
            self.scan_button.set_label("Scan")
            self.failed_action(err)

        self.load(scan, done, failed)

    def _fill_networks(self, networks) -> None:
        clear(self.networks_group)
        if not networks:
            add(self.networks_group, empty_row("No networks in range", "network-wireless-symbolic"))
            return
        for found in networks:
            state = "connected" if found.active else "secured" if found.secure else "open"
            action = Adw.ActionRow(
                title=found.ssid,
                subtitle=f"{found.strength}% · {state}",
            )
            action.add_prefix(Gtk.Image.new_from_icon_name(signal_icon(found.strength)))
            if found.active:
                button = Gtk.Button(label="Disconnect")
                button.add_css_class("flat")
                button.connect("clicked", lambda _b, found=found: self._disconnect(found))
            else:
                button = Gtk.Button(label="Connect")
                button.add_css_class("flat")
                button.connect("clicked", lambda _b, found=found: self._connect(found))
            action.add_suffix(button)
            add(self.networks_group, action)

    def _connect(self, found: network.WifiNetwork) -> None:
        if not found.secure:
            self._join(found, None)
            return
        dialog = Adw.AlertDialog(
            heading=f"Connect to {found.ssid}",
            body="Enter the network's password.",
        )
        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        entry.set_activates_default(True)
        entry.set_placeholder_text("Password")
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("connect", "Connect")
        dialog.set_default_response("connect")
        dialog.set_response_appearance("connect", Adw.ResponseAppearance.SUGGESTED)

        def answered(_dialog, response: str) -> None:
            if response == "connect":
                self._join(found, entry.get_text())

        def enter(_entry) -> None:
            dialog.close()
            self._join(found, entry.get_text())

        entry.connect("activate", enter)
        dialog.connect("response", answered)
        dialog.present(self.get_root())

    def _join(self, found: network.WifiNetwork, password: str | None) -> None:
        self.toast(f"Connecting to {found.ssid}…")
        self.load(
            lambda: network.connect_wifi(found.ssid, password),
            lambda _active: (self.toast(f"Connected to {found.ssid}"), self.reload()),
            self.failed_action,
        )

    def _disconnect(self, found: network.WifiNetwork) -> None:
        self.load(
            lambda: network.disconnect(found.device),
            lambda _: (self.toast(f"Disconnected from {found.ssid}"), self.reload()),
            self.failed_action,
        )
