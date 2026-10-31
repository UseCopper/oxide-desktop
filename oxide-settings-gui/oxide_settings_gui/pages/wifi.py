"""Wi-Fi: the radio, the networks in range, and joining one.

The list scans on its own while the page is open. A Scan button was a button
that only did what the page should be doing anyway; a settings app that shows
the networks from five minutes ago is a settings app that lies.
"""

from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GLib, Gtk

from oxide_settings import network

from ..util import add, clear, empty_row, run_async
from .base import Page

SIGNAL_ICONS = {
    "excellent": "network-wireless-signal-excellent-symbolic",
    "good": "network-wireless-signal-good-symbolic",
    "ok": "network-wireless-signal-ok-symbolic",
    "weak": "network-wireless-signal-weak-symbolic",
    "none": "network-wireless-signal-none-symbolic",
}

SCAN_INTERVAL = 5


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


class WifiPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Wi-Fi")
        self.set_icon_name("network-wireless-symbolic")
        self._busy = False
        self._closed = False

        wireless = Adw.PreferencesGroup(title="Wireless")
        self.wifi = Adw.SwitchRow(title="Wi-Fi", subtitle="Reading the radio…")
        self._wifi_handler = self.wifi.connect("notify::active", self._wifi_toggled)
        wireless.add(self.wifi)
        self.add(wireless)

        self.networks = Adw.PreferencesGroup(title="Networks")
        self.add(self.networks)

        self.reload()
        self._timer = GLib.timeout_add_seconds(SCAN_INTERVAL, self._tick)

    def reload(self) -> None:
        if self._closed:
            return
        run_async(
            lambda: (network.wifi_enabled(), network.wifi_networks()),
            self._loaded,
            self._failed,
        )

    def _tick(self) -> bool:
        if self._closed:
            return GLib.SOURCE_REMOVE
        if not self._busy:
            self._busy = True
            run_async(self._scan, self._scanned, self._scan_failed)
        return GLib.SOURCE_CONTINUE

    @staticmethod
    def _scan():
        network.scan()
        # RequestScan answers before the scan has happened; the access point
        # list is what it found last time until it has.
        time.sleep(1.5)
        return network.wifi_enabled(), network.wifi_networks()

    def _scanned(self, result) -> None:
        self._busy = False
        if self._closed:
            return
        self._apply(result)

    def _scan_failed(self, err: BaseException) -> None:
        self._busy = False
        if self._closed:
            return
        self._failed(err)

    def _loaded(self, result) -> None:
        if self._closed:
            return
        self._apply(result)

    def _failed(self, err: BaseException) -> None:
        # The next timer tick tries again; the row says what is wrong now.
        self.show_error(err)

    def _apply(self, result) -> None:
        enabled, networks = result
        self.clear_error()
        self._set_wifi(enabled)
        self.wifi.set_subtitle(f"{len(networks)} in range" if networks else "No networks in range")
        clear(self.networks)
        if not networks:
            add(self.networks, empty_row("No networks in range", "network-wireless-symbolic"))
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
                button.connect("clicked", lambda _b, found=found: self._disconnect(found))
            else:
                button = Gtk.Button(label="Connect")
                button.connect("clicked", lambda _b, found=found: self._connect(found))
            button.add_css_class("flat")
            action.add_suffix(button)
            add(self.networks, action)

    def _set_wifi(self, enabled: bool) -> None:
        self.wifi.handler_block(self._wifi_handler)
        self.wifi.set_active(enabled)
        self.wifi.handler_unblock(self._wifi_handler)

    def _wifi_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        enabled = row.get_active()
        run_async(
            lambda: network.set_wifi_enabled(enabled),
            lambda _: (self.toast("Wi-Fi on" if enabled else "Wi-Fi off"), self.reload()),
            self._wifi_failed,
        )

    def _wifi_failed(self, err: BaseException) -> None:
        # The switch is a claim about the radio, so a refused change has to be
        # taken back rather than left saying something that is not true.
        self.failed_action(err)
        self.reload()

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
        run_async(
            lambda: network.connect_wifi(found.ssid, password),
            lambda _active: (self.toast(f"Connected to {found.ssid}"), self.reload()),
            self.failed_action,
        )

    def _disconnect(self, found: network.WifiNetwork) -> None:
        run_async(
            lambda: network.disconnect(found.device),
            lambda _: (self.toast(f"Disconnected from {found.ssid}"), self.reload()),
            self.failed_action,
        )

    def close(self) -> None:
        """Stop the scan timer when the window goes.

        The page outlives the window if the application is kept alive, and a
        timer that keeps asking NetworkManager for a scan is a radio left
        working for a page nobody is looking at.
        """
        self._closed = True
        timer = getattr(self, "_timer", 0)
        if timer:
            GLib.source_remove(timer)
            self._timer = 0
