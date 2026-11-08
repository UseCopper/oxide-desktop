"""Wi-Fi: the radio, the networks in range, and joining one.

The list scans on its own while the page is open.
"""

from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk

from oxide_settings import network

from .. import widgets
from ..tasks import error_text, run_async
from .base import Page

SCAN_INTERVAL = 6

SECURITY_LABELS = {
    "open": "Open",
    "owe": "Enhanced open",
    "wpa-psk": "WPA2",
    "sae": "WPA3",
    "wpa-eap": "Enterprise",
    "wep": "WEP",
}


def security_label(security: str) -> str:
    return SECURITY_LABELS.get(security, security.title())


class WifiPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Wi-Fi",
            "wifi",
            keywords=("wifi", "wireless", "network", "internet", "ssid", "radio"),
        )
        self._busy = False
        self._closed = False
        self._timer = 0

        self.airplane_group = widgets.Group("Airplane Mode")
        self.airplane = widgets.SwitchRow(
            "Airplane Mode",
            "Disables Wi-Fi, Bluetooth and mobile broadband.",
            "wifi",
        )
        self.airplane.connect_toggled(self._airplane_toggled)
        self.airplane_group.add(self.airplane)
        self.add(self.airplane_group)

        wireless = widgets.Group("Wireless")
        self.wifi = widgets.SwitchRow(
            "Wi-Fi",
            "Reading the radio…",
            "wifi",
        )
        self.wifi.connect_toggled(self._wifi_toggled)
        wireless.add(self.wifi)
        self.add(wireless)

        self.networks = widgets.Group("Networks")
        self.add(self.networks)

    # ------------------------------------------------------------ lifecycle

    def on_shown(self) -> None:
        self._closed = False
        self.reload()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(SCAN_INTERVAL, self._tick)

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
        if self._closed or self._busy:
            return
        self._busy = True
        self.load(
            lambda: (
                network.wifi_enabled(),
                network.wifi_networks(),
                network.airplane_mode(),
            ),
            self._loaded,
            self._failed,
        )

    def _tick(self) -> bool:
        if self._closed:
            self._timer = 0
            return GLib.SOURCE_REMOVE
        if not self._busy:
            self._busy = True
            run_async(self._scan, self._scanned, self._scan_failed)
        return GLib.SOURCE_CONTINUE

    @staticmethod
    def _scan():
        network.scan()
        time.sleep(1.2)
        return network.wifi_enabled(), network.wifi_networks(), network.airplane_mode()

    def _loaded(self, result) -> None:
        self._busy = False
        if self._closed:
            return
        self._apply(result)

    def _scanned(self, result) -> None:
        self._busy = False
        if self._closed:
            return
        self._apply(result)

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        if not self._closed:
            self.networks.clear()
            self.networks.set_visible(False)
            self.wifi.set_subtitle("Wi-Fi is unavailable")
            self.show_error(err)

    def _scan_failed(self, err: BaseException) -> None:
        self._busy = False
        if not self._closed:
            self.networks.clear()
            self.networks.set_visible(False)
            self.show_error(err)

    # --------------------------------------------------------------- render

    def _apply(self, result) -> None:
        enabled, networks, airplane = result
        self.clear_error()
        self.networks.set_visible(True)
        self.airplane_group.set_visible(airplane is not None)
        if airplane is not None:
            self.airplane.set_active(airplane)
        self.wifi.set_active(enabled)
        connected = next((found.ssid for found in networks if found.active), None)
        if not enabled:
            subtitle = "Off"
        elif connected:
            subtitle = f"Connected to {connected}"
        elif networks:
            subtitle = f"{len(networks)} in range"
        else:
            subtitle = "No networks in range"
        self.wifi.set_subtitle(subtitle)

        self.networks.clear()
        if not networks:
            self.networks.add_row(self._empty("No networks in range", "wifi"))
            return

        for found in networks:
            row = widgets.Row(
                found.ssid,
                f"{found.strength}% · {security_label(found.security)}",
                "wifi",
            )
            if found.active:
                row.add_suffix(widgets.Badge("Connected", "accent"))
                button = Gtk.Button(label="Disconnect")
                button.add_css_class("flat")
                button.connect(
                    "clicked", lambda _button, found=found: self._disconnect(found)
                )
                forget = Gtk.Button(label="Forget")
                forget.add_css_class("flat")
                forget.add_css_class("destructive")
                forget.connect(
                    "clicked", lambda _button, found=found: self._forget(found)
                )
            else:
                if not found.secure:
                    row.add_suffix(widgets.Badge("Open", "warning"))
                button = Gtk.Button(label="Connect")
                button.add_css_class("flat")
                button.connect(
                    "clicked", lambda _button, found=found: self._connect(found)
                )
            row.add_suffix(button)
            if found.active:
                row.add_suffix(forget)
            row.set_action(button)
            self.networks.add(row)

    @staticmethod
    def _empty(title: str, icon: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(widgets.EmptyState(title, icon))
        return row

    # -------------------------------------------------------------- actions

    def _wifi_toggled(self, row: widgets.SwitchRow, enabled: bool) -> None:
        run_async(
            lambda: network.set_wifi_enabled(enabled),
            lambda _result: self._wifi_changed(enabled),
            self._wifi_failed,
        )

    def _wifi_changed(self, enabled: bool) -> None:
        self.reload()

    def _wifi_failed(self, err: BaseException) -> None:
        self.toast(error_text(err))
        self.reload()

    def _airplane_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        run_async(
            lambda: network.set_airplane_mode(enabled),
            lambda _result: self.reload(),
            self._wifi_failed,
        )

    def _forget(self, found: network.WifiNetwork) -> None:
        dialog = widgets.Dialog(
            f"Forget {found.ssid}?",
            "The saved network will be removed. You can join it again later.",
            self.get_root(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("forget", "Forget", "destructive")
        dialog.set_default_response("cancel")

        def answered(_dialog, response: str) -> None:
            if response == "forget":
                run_async(
                    lambda: network.forget(found.ssid),
                    lambda _result: self.reload(),
                    self._wifi_failed,
                )

        dialog.connect("response", answered)
        dialog.present()

    def _connect(self, found: network.WifiNetwork) -> None:
        if not found.supported:
            dialog = widgets.Dialog(
                f"Cannot join {found.ssid}",
                (
                    "Enterprise Wi-Fi needs a username, certificate and EAP method, "
                    "and WEP networks are not supported."
                    if found.security == "wpa-eap"
                    else "This settings app cannot configure WEP networks."
                ),
                self.get_root(),
            )
            dialog.add_response("close", "Close")
            dialog.set_default_response("close")
            dialog.present()
            return

        if not found.needs_password:
            self._join(found, None)
            return

        dialog = widgets.Dialog(
            f"Connect to {found.ssid}",
            "",
            self.get_root(),
        )
        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        entry.set_placeholder_text("Password")
        dialog.add(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("connect", "Connect", "suggested")
        dialog.set_default_response("connect")

        def answered(_dialog, response: str) -> None:
            if response == "connect":
                self._join(found, entry.get_text())

        def entered(_entry) -> None:
            dialog.close()
            self._join(found, entry.get_text())

        entry.connect("activate", entered)
        dialog.connect("response", answered)
        dialog.present()
        entry.grab_focus()

    def _join(self, found: network.WifiNetwork, password: str | None) -> None:
        run_async(
            lambda: network.connect_wifi(found.ssid, password),
            lambda _active: self._joined(found),
            self._join_failed,
        )

    def _joined(self, _found: network.WifiNetwork) -> None:
        self.reload()

    def _join_failed(self, err: BaseException) -> None:
        self.toast(error_text(err))
        self.reload()

    def _disconnect(self, found: network.WifiNetwork) -> None:
        run_async(
            lambda: network.disconnect(found.device),
            lambda _result: self._disconnected(found),
            self._join_failed,
        )

    def _disconnected(self, _found: network.WifiNetwork) -> None:
        self.reload()
