"""The panel's quick settings and the calendar behind the clock.

Both are ordinary shield surfaces: the bar keeps its strip, the new plate adds
its own rectangle to the window's input mask, and the compositor keeps the dim
behind the panel while they are up.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QCalendarWidget,
    QFrame,
    QGridLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from .surfaces import ShieldedSurface

WIDTH = 360
MENU_GAP = 6


def _safe(call, default=None):
    try:
        return call()
    except Exception:  # noqa: BLE001 - a missing daemon is not a broken panel
        return default


class QuickSettings(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("QuickSettings")
        self.plate.setFixedWidth(WIDTH)
        self.set_content(self.plate)
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        tiles = QGridLayout()
        tiles.setSpacing(6)
        self.wifi = self._tile("Wi-Fi", 0, 0, tiles)
        self.bluetooth = self._tile("Bluetooth", 0, 1, tiles)
        self.airplane = self._tile("Airplane", 0, 2, tiles)
        self.wifi.clicked.connect(self._toggle_wifi)
        self.bluetooth.clicked.connect(self._toggle_bluetooth)
        self.airplane.clicked.connect(self._toggle_airplane)
        outer.addLayout(tiles)

        outer.addWidget(self._label("Volume"))
        self.volume = self._slider()
        self.volume.sliderReleased.connect(self._set_volume)
        outer.addWidget(self.volume)

        outer.addWidget(self._label("Brightness"))
        self.brightness = self._slider()
        self.brightness.sliderReleased.connect(self._set_brightness)
        outer.addWidget(self.brightness)

        settings = QPushButton("All settings", self.plate)
        settings.setObjectName("QuickSettingsButton")
        settings.clicked.connect(self._open_settings)
        outer.addWidget(settings)

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("QuickLabel")
        return label

    @staticmethod
    def _slider() -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName("QuickSlider")
        slider.setRange(0, 100)
        return slider

    @staticmethod
    def _tile(text: str, row: int, column: int, layout: QGridLayout) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("QuickTile")
        button.setCheckable(True)
        layout.addWidget(button, row, column)
        return button

    def open_at(self) -> None:
        from oxide_settings import bluetooth, display, network, sound

        self.wifi.setChecked(_safe(network.wifi_enabled, False))
        adapters = _safe(bluetooth.adapters, []) or []
        self.bluetooth.setChecked(
            bool(adapters) and bool(adapters[0].powered)
        )
        self.bluetooth.setEnabled(bool(adapters))
        self.airplane.setChecked(_safe(network.airplane_mode, False) or False)

        snapshot = _safe(sound.snapshot)
        output = snapshot.default_output if snapshot is not None else None
        percent = next(
            (device.volume for device in snapshot.outputs if device.name == output),
            0,
        ) if snapshot is not None else 0
        self.volume.setValue(percent)
        self.brightness.setValue(_safe(display.brightness, 0) or 0)

        self.plate.adjustSize()
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        if self.panel.panel_position == "bottom":
            y = bar.top() - self.plate.height() - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.place(QPoint(window.width() - WIDTH - 10, y))
        super().open_at()

    def _toggle_wifi(self, _checked: bool) -> None:
        from oxide_settings import network

        _safe(lambda: network.set_wifi_enabled(self.wifi.isChecked()))

    def _toggle_bluetooth(self, _checked: bool) -> None:
        from oxide_settings import bluetooth

        adapters = _safe(bluetooth.adapters, []) or []
        if adapters:
            _safe(
                lambda: bluetooth.set_powered(
                    adapters[0].path, self.bluetooth.isChecked()
                )
            )

    def _toggle_airplane(self, _checked: bool) -> None:
        from oxide_settings import network

        _safe(lambda: network.set_airplane_mode(self.airplane.isChecked()))

    def _set_volume(self) -> None:
        from oxide_settings import sound

        snapshot = _safe(sound.snapshot)
        if snapshot is None or snapshot.default_output is None:
            return
        _safe(
            lambda: sound.set_volume(
                sound.OUTPUT, snapshot.default_output, self.volume.value()
            )
        )

    def _set_brightness(self) -> None:
        from oxide_settings import display

        _safe(lambda: display.set_brightness(self.brightness.value()))

    def _open_settings(self) -> None:
        import subprocess

        try:
            subprocess.Popen(["oxide-settings-qt"])
        except OSError:
            pass
        self.dismissed()

    def dismissed(self) -> None:
        self.close_surface()


class Calendar(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("CalendarPlate")
        self.plate.setFixedWidth(WIDTH)
        self.set_content(self.plate)
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)
        self.grid = QCalendarWidget(self.plate)
        self.grid.setObjectName("CalendarGrid")
        self.grid.setVerticalHeaderFormat(
            QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader
        )
        outer.addWidget(self.grid)
        self.notifications = QListWidget(self.plate)
        self.notifications.setObjectName("CalendarNotifications")
        outer.addWidget(self.notifications)

    def open_at(self) -> None:
        self.notifications.clear()
        stack = getattr(self.panel, "notification_stack", None)
        if stack is not None:
            for index in range(stack.column.count()):
                card = stack.column.itemAt(index).widget()
                if card is None:
                    continue
                labels = [
                    label.text()
                    for label in card.findChildren(QLabel)
                    if label.text()
                ]
                if labels:
                    self.notifications.addItem(" · ".join(labels[:2]))
        self.plate.adjustSize()
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        if self.panel.panel_position == "bottom":
            y = bar.top() - self.plate.height() - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.place(QPoint(window.width() - WIDTH - 10, y))
        super().open_at()

    def dismissed(self) -> None:
        self.close_surface()
