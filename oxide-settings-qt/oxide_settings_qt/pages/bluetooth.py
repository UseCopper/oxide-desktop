from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QPushButton

from oxide_settings import bluetooth

from .. import widgets
from ..tasks import run_async
from .base import Page

REFRESH_INTERVAL = 3000


class BluetoothPage(Page):
    @classmethod
    def available(cls) -> bool:
        return bluetooth.available()

    def __init__(self) -> None:
        super().__init__(
            "Bluetooth",
            "bluetooth",
            keywords=("bluetooth", "wireless", "device", "pair", "headset", "mouse"),
        )
        self._busy = False
        self._action_text = ""
        # A refresh runs while an action does, and it rebuilds the rows. The
        # button under an action keeps its spinner across that rebuild.
        self._busy_action: tuple[str, str] | None = None
        self.adapter_group = widgets.Group("Adapter")
        self.add(self.adapter_group)
        self.device_group = widgets.Group("Devices")
        self.add(self.device_group)
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_INTERVAL)
        self.timer.timeout.connect(self.reload)

    def on_shown(self) -> None:
        self.reload()
        self.timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.timer.stop()
        self._stop_discovery()
        super().hideEvent(event)

    def reload(self) -> None:
        if self._busy:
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

    def _loaded(self, result) -> None:
        self._busy = False
        adapters, devices = result
        self.adapter_group.setVisible(True)
        self.device_group.setVisible(True)
        self._render_adapters(adapters)
        self._render_devices(devices)

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        self.adapter_group.clear()
        self.device_group.clear()
        self.adapter_group.setVisible(False)
        self.device_group.setVisible(False)
        self.show_error(err)

    def _render_adapters(self, adapters) -> None:
        self.adapter_group.clear()
        if not adapters:
            self.adapter_group.add(widgets.EmptyState("No Bluetooth adapter", "bluetooth"))
            return
        for adapter in adapters:
            row = widgets.SwitchRow(
                adapter.name or "Bluetooth", adapter.address, "bluetooth"
            )
            row.set_active(adapter.powered)
            row.connect_toggled(
                lambda _row, active, path=adapter.path: self._toggle(path, active)
            )
            if adapter.discovering:
                row.add_suffix(widgets.Badge("Scanning", "accent"))
            self.adapter_group.add(row)

    def _render_devices(self, devices) -> None:
        self.device_group.clear()
        if self._action_text:
            self.device_group.add(widgets.Notice(self._action_text, "", "info"))
        if not devices:
            self.device_group.add(widgets.EmptyState("No devices", "bluetooth"))
            return
        for device in devices:
            state = (
                "connected"
                if device.connected
                else "paired"
                if device.paired
                else "nearby"
            )
            subtitle = (
                device.address
                if state != "nearby"
                else f"{device.address} · nearby"
            )
            row = widgets.Row(device.name, subtitle, device.icon or "bluetooth")
            if device.connected:
                row.add_suffix(widgets.Badge("Connected", "accent"))
                button = self._button(
                    "Disconnect",
                    lambda b, d=device: self._act(
                        "Disconnecting…",
                        lambda: bluetooth.disconnect(d.path),
                        b,
                        d.path,
                    ),
                )
            elif device.paired:
                row.add_suffix(widgets.Badge("Paired", "accent"))
                button = self._button(
                    "Connect",
                    lambda b, d=device: self._act(
                        "Connecting…",
                        lambda: bluetooth.connect(d.path),
                        b,
                        d.path,
                    ),
                )
                remove = self._button(
                    "Remove",
                    lambda b, d=device: self._act(
                        "Removing…",
                        lambda: bluetooth.remove(d.adapter, d.path),
                        b,
                        d.path,
                    ),
                    destructive=True,
                )
                self._restore_busy(device, remove)
                row.add_suffix(remove)
            else:
                button = self._button(
                    "Pair",
                    lambda b, d=device: self._act(
                        f"Pairing with {d.name}…",
                        lambda: bluetooth.pair(d.path),
                        b,
                        d.path,
                    ),
                )
            self._restore_busy(device, button)
            row.add_suffix(button)
            row.set_action(button)
            self.device_group.add(row)

    def _button(self, label: str, action, destructive: bool = False) -> QPushButton:
        button = widgets.BusyButton(label)
        button.setProperty("flat", True)
        if destructive:
            button.setProperty("kind", "destructive")
        button.clicked.connect(lambda _checked=False, b=button: action(b))
        return button

    def _restore_busy(self, device, button: QPushButton) -> None:
        if self._busy_action == (device.path, button.text()):
            button.set_busy(True)

    def _act(self, note: str, action, button, device: str) -> None:
        self._busy_action = (device, button.text())
        button.set_busy(True)
        self._action_text = note
        # Show what is being attempted while it runs, not only once it is over.
        self.reload()
        run_async(action, self._acted, self._action_failed)

    def _acted(self, _result) -> None:
        self._action_text = ""
        self._busy_action = None
        self.reload()

    def _action_failed(self, err: BaseException) -> None:
        self._action_text = ""
        self._busy_action = None
        self.show_error(err)
        self.reload()

    def _toggle(self, path: str, enabled: bool) -> None:
        run_async(
            lambda: bluetooth.set_powered(path, enabled),
            lambda _result: self.reload(),
            self._action_failed,
        )

    @staticmethod
    def _stop_discovery() -> None:
        def stop() -> None:
            try:
                for adapter in bluetooth.adapters():
                    if adapter.powered:
                        try:
                            bluetooth.stop_discovery(adapter.path)
                        except Exception:  # noqa: BLE001 - already stopped
                            pass
            except Exception:  # noqa: BLE001 - leaving the page is not an error
                pass

        run_async(stop, lambda _result: None, lambda _err: None)
