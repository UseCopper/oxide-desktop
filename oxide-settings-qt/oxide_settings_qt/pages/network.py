from __future__ import annotations

from PySide6.QtCore import QTimer

from oxide_settings import network

from .. import widgets
from .base import Page

REFRESH_INTERVAL = 8000


class NetworkPage(Page):
    @classmethod
    def available(cls) -> bool:
        return network.available()

    def __init__(self) -> None:
        super().__init__(
            "Network",
            "network",
            keywords=(
                "network",
                "wired",
                "ethernet",
                "lan",
                "modem",
                "vpn",
                "internet",
            ),
        )
        self._busy = False
        self.group = widgets.Group("Devices")
        self.add(self.group)
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL)
        self._timer.timeout.connect(self.reload)

    def on_shown(self) -> None:
        self.reload()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._timer.stop()
        super().hideEvent(event)

    def reload(self) -> None:
        if self._busy:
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

    def _loaded(self, devices) -> None:
        self._busy = False
        self.group.set_visible(True)
        self.group.clear()
        if not devices:
            self.group.add(widgets.EmptyState("No network devices", "network"))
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
        self.group.clear()
        self.group.set_visible(False)
        self.show_error(err)
