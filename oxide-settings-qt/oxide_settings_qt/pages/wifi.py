from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QLineEdit, QPushButton

from oxide_settings import network

from .. import widgets
from ..tasks import run_async
from .base import Page

SCAN_INTERVAL = 6000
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


def wifi_icon_name(enabled: bool, strength: int = 0, active: bool = False) -> str:
    """One icon for the radio, whether connected or not.

    A connected network can report zero strength and still be connected, so
    ``active`` wins over the signal number.
    """
    if not enabled:
        return "wifi-off"
    if strength >= 67:
        return "wifi"
    if strength >= 34:
        return "wifi-2"
    if strength > 0 or active:
        return "wifi-1"
    return "wifi-off"


class WifiPage(Page):
    @classmethod
    def available(cls) -> bool:
        return network.wifi_available()

    def __init__(self) -> None:
        super().__init__(
            "Wi-Fi",
            "wifi",
            keywords=("wifi", "wireless", "network", "internet", "ssid", "radio"),
        )
        self._busy = False
        # A scan can rebuild the rows while a join or disconnect is still in
        # flight; the buttons are recreated from these so the spinner stays.
        self._joining: str | None = None
        self._disconnecting: str | None = None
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
        self.wifi = widgets.SwitchRow("Wi-Fi", "Reading the radio…", "wifi")
        self.wifi.connect_toggled(self._wifi_toggled)
        wireless.add(self.wifi)
        self.add(wireless)

        self.networks = widgets.Group("Networks")
        self.add(self.networks)

        self.timer = QTimer(self)
        self.timer.setInterval(SCAN_INTERVAL)
        self.timer.timeout.connect(self._scan)

    def on_shown(self) -> None:
        self.reload()
        self.timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.timer.stop()
        super().hideEvent(event)

    def reload(self) -> None:
        if self._busy:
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

    def _scan(self) -> None:
        if self._busy:
            return
        self._busy = True

        def scan():
            network.scan()
            time.sleep(1.2)
            return (
                network.wifi_enabled(),
                network.wifi_networks(),
                network.airplane_mode(),
            )

        run_async(scan, self._loaded, self._failed)

    def _loaded(self, result) -> None:
        self._busy = False
        enabled, networks, airplane = result
        self.networks.setVisible(True)
        self.airplane_group.setVisible(airplane is not None)
        if airplane is not None:
            self.airplane.set_active(airplane)
        self.wifi.set_active(enabled)
        connected = next((found for found in networks if found.active), None)
        self.wifi.set_icon(
            wifi_icon_name(
                enabled,
                connected.strength if connected else 0,
                connected is not None,
            )
        )
        if not enabled:
            subtitle = "Off"
        elif connected:
            subtitle = f"Connected to {connected.ssid}"
        elif networks:
            subtitle = f"{len(networks)} in range"
        else:
            subtitle = "No networks in range"
        self.wifi.set_subtitle(subtitle)

        self.networks.clear()
        if not networks:
            self.networks.add(widgets.EmptyState("No networks in range", "wifi"))
            return
        for found in networks:
            row = widgets.Row(
                found.ssid,
                f"{security_label(found.security)}",
                "wifi",
            )
            row.set_icon(wifi_icon_name(enabled, found.strength, found.active))
            row.add_suffix(widgets.SignalMeter(found.strength))
            if found.active:
                row.add_suffix(widgets.Badge("Connected", "accent"))
                button = self._button(
                    "Disconnect", lambda b, f=found: self._disconnect(f, b)
                )
                button.set_busy(found.device == self._disconnecting)
            else:
                if not found.secure:
                    row.add_suffix(widgets.Badge("Open", "warning"))
                button = self._button(
                    "Connect", lambda b, f=found: self._connect(f, b)
                )
                button.set_busy(found.ssid == self._joining)
            row.add_suffix(button)
            if found.active:
                row.add_suffix(
                    self._button(
                        "Forget", lambda b, f=found: self._forget(f), destructive=True
                    )
                )
            row.set_action(button)
            self.networks.add(row)

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        self.networks.clear()
        self.networks.setVisible(False)
        self.wifi.set_subtitle("Wi-Fi is unavailable")
        self.show_error(err)

    @staticmethod
    def _button(label: str, action, destructive: bool = False) -> QPushButton:
        button = widgets.BusyButton(label)
        button.setProperty("flat", True)
        if destructive:
            button.setProperty("kind", "destructive")
        button.clicked.connect(lambda _checked=False, b=button: action(b))
        return button

    def _wifi_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        run_async(
            lambda: network.set_wifi_enabled(enabled),
            lambda _result: self.reload(),
            self._wifi_failed,
        )

    def _wifi_failed(self, err: BaseException) -> None:
        self.show_error(err)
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
            self.window(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("forget", "Forget", "destructive")
        dialog.set_default_response("cancel")
        dialog.response.connect(
            lambda response: self._forget_answer(found, response)
        )
        dialog.present()

    def _forget_answer(self, found: network.WifiNetwork, response: str) -> None:
        if response == "forget":
            run_async(
                lambda: network.forget(found.ssid),
                lambda _result: self.reload(),
                self._wifi_failed,
            )

    def _connect(self, found: network.WifiNetwork, button: QPushButton) -> None:
        if not found.supported:
            dialog = widgets.Dialog(
                f"Cannot join {found.ssid}",
                (
                    "Enterprise Wi-Fi needs a username, certificate and EAP method, "
                    "and WEP networks are not supported."
                    if found.security == "wpa-eap"
                    else "This settings app cannot configure WEP networks."
                ),
                self.window(),
            )
            dialog.add_response("close", "Close")
            dialog.set_default_response("close")
            dialog.present()
            return
        if not found.needs_password:
            self._join(found, None, button)
            return

        dialog = widgets.Dialog(
            f"Connect to {found.ssid}", "", self.window()
        )
        entry = QLineEdit()
        entry.setEchoMode(QLineEdit.Password)
        entry.setPlaceholderText("Password")
        dialog.add(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("connect", "Connect", "suggested")
        dialog.set_default_response("connect")

        def answered(response: str) -> None:
            if response == "connect":
                self._join(found, entry.text(), button)

        dialog.response.connect(answered)
        entry.returnPressed.connect(lambda: dialog._respond("connect"))
        dialog.present()
        entry.setFocus()

    def _join(
        self,
        found: network.WifiNetwork,
        password: str | None,
        button: QPushButton,
    ) -> None:
        self._joining = found.ssid
        try:
            button.set_busy(True)
        except RuntimeError:
            # The row was rebuilt while the password dialog was open. The
            # fresh row picks the spinner up from `_joining`.
            self.reload()
        run_async(
            lambda: network.connect_wifi(found.ssid, password),
            self._joined,
            self._join_failed,
        )

    def _joined(self, found: network.WifiNetwork) -> None:
        # NetworkManager accepts the join and reports a rejected secret as a
        # failed device a moment later, so the answer is watched for: a wrong
        # password would otherwise look like a successful join.
        deadline = time.monotonic() + 4

        def probe() -> bool:
            try:
                networks = network.wifi_networks()
            except Exception:  # noqa: BLE001 - the state comes with the next scan
                return False
            return any(net.ssid == found.ssid and net.active for net in networks)

        def step(active: bool) -> None:
            if active:
                self._joining = None
                self.reload()
                return
            if time.monotonic() >= deadline:
                self._join_failed(
                    RuntimeError(
                        "The password was not accepted, or the network refused the join."
                    )
                )
                return
            QTimer.singleShot(500, check)

        def check() -> None:
            # Poll off the GUI thread: NetworkManager is a blocking D-Bus call
            # and must not hold up the window while the user waits to see
            # whether the join worked.
            run_async(probe, step, lambda _err: step(False))

        check()

    def _join_failed(self, err: BaseException) -> None:
        self._joining = None
        self._disconnecting = None
        self.show_error(err)
        self.reload()

    def _disconnect(self, found: network.WifiNetwork, button: QPushButton) -> None:
        self._disconnecting = found.device
        button.set_busy(True)

        def done(_result) -> None:
            self._disconnecting = None
            self.reload()

        run_async(
            lambda: network.disconnect(found.device),
            done,
            self._join_failed,
        )
