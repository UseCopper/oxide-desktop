"""The panel's quick settings and the calendar behind the clock.

The quick plate is one frame with pages that slide sideways over the whole
frame, the way the settings window moves between categories. Tiles have two
answers: the main button changes the setting here, and the arrow opens a page
inside this panel for the details.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCalendarWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QRadioButton,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import config, images
from .surfaces import ShieldedSurface

WIDTH = 360
MENU_GAP = 6
HEIGHT = 292


def _safe(call, default=None):
    try:
        return call()
    except Exception:  # noqa: BLE001 - a missing daemon is not a broken panel
        return default


def _pref(key: str, default: str = "") -> str:
    path = config.config_dir() / "quick.conf"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip() == key:
                return value.strip()
    except OSError:
        pass
    return default


def _set_pref(key: str, value: str) -> None:
    path = config.config_dir() / "quick.conf"
    values: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            name, separator, item = line.partition("=")
            if separator:
                values[name.strip()] = item.strip()
    except OSError:
        pass
    values[key] = value
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "".join(f"{name}={item}\n" for name, item in sorted(values.items())),
            encoding="utf-8",
        )
    except OSError:
        pass


def _icon(name: str, size: int = 18) -> QLabel:
    label = QLabel()
    label.setPixmap(images.asset_pixmap(name, size))
    label.setFixedSize(size, size)
    return label


class QuickSettings(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("QuickSettings")
        self.plate.setFixedWidth(WIDTH)
        self.set_content(self.plate)
        self._current = "main"
        self._tiles: dict[str, QToolButton] = {}
        self._tile_arrows: dict[str, QPushButton] = {}
        self._animations: list = []
        self._build()

    # ------------------------------------------------------------- structure

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(5)
        outer.addWidget(self._top_row())

        self.viewport = QWidget(self.plate)
        self.viewport.setObjectName("QuickViewport")
        self.viewport.setFixedHeight(HEIGHT - 72)
        outer.addWidget(self.viewport)

        self.pages: dict[str, QWidget] = {
            "main": self._main_page(),
            "wifi": self._wifi_page(),
            "bluetooth": self._bluetooth_page(),
            "power": self._power_page(),
            "sound": self._sound_page(),
            "session": self._session_page(),
        }
        for name, page in self.pages.items():
            page.setGeometry(0, 0, WIDTH - 24, self.viewport.height())
            page.hide()
        self.pages["main"].show()

    def _top_row(self) -> QWidget:
        row = QWidget(self.plate)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        avatar = QLabel(row)
        avatar.setObjectName("QuickUserAvatar")
        avatar.setPixmap(images.asset_pixmap("person.svg", 16))
        avatar.setFixedSize(16, 16)
        layout.addWidget(avatar)
        self.user_label = QLabel(self._user_name(), row)
        self.user_label.setObjectName("QuickUser")
        layout.addWidget(self.user_label, 1)
        layout.addStretch(1)

        self.battery = QPushButton(row)
        self.battery.setObjectName("QuickBattery")
        self.battery.clicked.connect(lambda: self._show_page("session"))
        layout.addWidget(self.battery)

        for name, icon, tip, action in (
            ("settings", "settings.svg", "All settings", self._open_settings),
            ("lock", "lock.svg", "Lock", self._lock),
            ("session", "power.svg", "Session", lambda: self._show_page("session")),
        ):
            button = QPushButton(row)
            button.setObjectName("QuickTopButton")
            button.setIcon(images.asset_pixmap(icon, 14))
            button.setIconSize(QSize(14, 14))
            button.setToolTip(tip)
            button.clicked.connect(action)
            layout.addWidget(button)
        return row

    @staticmethod
    def _user_name() -> str:
        import os

        return os.environ.get("USER") or os.environ.get("LOGNAME") or "user"

    def _main_page(self) -> QWidget:
        page = QWidget(self.viewport)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        volume_row = QWidget(page)
        volume_layout = QHBoxLayout(volume_row)
        volume_layout.setContentsMargins(0, 0, 0, 0)
        volume_layout.setSpacing(4)
        volume_layout.addWidget(_icon("volume.svg", 14))
        self.volume = self._slider()
        self.volume.sliderReleased.connect(self._set_volume)
        volume_layout.addWidget(self.volume, 1)
        volume_arrow = self._arrow()
        volume_arrow.clicked.connect(lambda: self._show_page("sound"))
        volume_layout.addWidget(volume_arrow)
        layout.addWidget(volume_row)

        self.second_row = QWidget(page)
        second_layout = QHBoxLayout(self.second_row)
        second_layout.setContentsMargins(0, 0, 0, 0)
        second_layout.setSpacing(4)
        self.second_icon = _icon("sun.svg", 14)
        second_layout.addWidget(self.second_icon)
        self.second_slider = self._slider()
        self.second_slider.sliderReleased.connect(self._set_second)
        second_layout.addWidget(self.second_slider, 1)
        self.second_kind = "brightness"
        layout.addWidget(self.second_row)

        tiles = QVBoxLayout()
        tiles.setSpacing(4)
        for pair in (
            (
                ("wifi", "Wi-Fi", "wifi.svg", self._toggle_wifi, "wifi"),
                ("bluetooth", "Bluetooth", "bluetooth.svg", self._toggle_bluetooth, "bluetooth"),
            ),
            (
                ("power", "Balanced", "bolt.svg", self._cycle_profile, "power"),
                ("night", "Night Light", "moon.svg", self._toggle_night, None),
            ),
            (
                ("dark", "Dark Mode", "contrast.svg", self._toggle_dark, None),
                ("airplane", "Airplane", "airplane.svg", self._toggle_airplane, None),
            ),
        ):
            line = QHBoxLayout()
            line.setSpacing(6)
            for key, text, icon, action, page_name in pair:
                line.addWidget(self._tile(key, text, icon, action, page_name))
            line.addStretch(1)
            tiles.addLayout(line)
        layout.addLayout(tiles)
        return page

    @staticmethod
    def _slider() -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName("QuickSlider")
        slider.setRange(0, 100)
        return slider

    @staticmethod
    def _arrow() -> QPushButton:
        button = QPushButton()
        button.setObjectName("QuickTileArrow")
        button.setIcon(images.asset_pixmap("chevron-right.svg", 16))
        button.setFlat(True)
        return button

    def _tile(
        self,
        key: str,
        text: str,
        icon_name: str,
        main_action,
        page: str | None,
    ) -> QWidget:
        item = QFrame()
        item.setObjectName("QuickTile")
        item.setFixedSize(82, 64)
        line = QHBoxLayout(item)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(0)
        main = QToolButton(item)
        main.setText(text)
        main.setObjectName("QuickTileMain")
        main.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        main.setIcon(images.asset_pixmap(icon_name, 16))
        main.setIconSize(QSize(16, 16))
        main.setFixedSize(64, 64)
        main.setCheckable(True)
        main.clicked.connect(main_action)
        line.addWidget(main)
        self._tiles[key] = main
        if page is not None:
            arrow = self._arrow()
            arrow.setProperty("active", "false")
            arrow.setFixedSize(18, 64)
            arrow.clicked.connect(lambda: self._show_page(page))
            self._tile_arrows[key] = arrow
            line.addWidget(arrow)
        return item

    def _subpage(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget(self.viewport)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        back = QPushButton(title)
        back.setObjectName("QuickBack")
        back.setIcon(images.asset_pixmap("chevron-left.svg", 16))
        back.clicked.connect(self._back)
        layout.addWidget(back)
        return page, layout

    def _wifi_page(self) -> QWidget:
        page, layout = self._subpage("Wi-Fi")
        toggle = QPushButton("Wi-Fi")
        toggle.setObjectName("QuickPageToggle")
        toggle.setCheckable(True)
        toggle.clicked.connect(self._toggle_wifi)
        self._wifi_toggle = toggle
        layout.addWidget(toggle)
        networks = QListWidget()
        networks.setObjectName("QuickList")
        networks.itemClicked.connect(
            lambda item: _safe(
                lambda: __import__(
                    "oxide_settings.network", fromlist=["connect_wifi"]
                ).connect_wifi(item.text())
            )
        )
        self._wifi_networks = networks
        layout.addWidget(networks)
        return page

    def _bluetooth_page(self) -> QWidget:
        page, layout = self._subpage("Bluetooth")
        toggle = QPushButton("Bluetooth")
        toggle.setObjectName("QuickPageToggle")
        toggle.setCheckable(True)
        toggle.clicked.connect(self._toggle_bluetooth)
        self._bluetooth_toggle = toggle
        layout.addWidget(toggle)
        devices = QListWidget()
        devices.setObjectName("QuickList")
        devices.itemClicked.connect(
            lambda item: self._toggle_device(item.text())
        )
        self._bluetooth_devices = devices
        layout.addWidget(devices)
        return page

    def _power_page(self) -> QWidget:
        page, layout = self._subpage("Power Mode")
        group = QButtonGroup(page)
        self._profile_buttons: dict[str, QRadioButton] = {}
        for name, label in (
            ("power-saver", "Power Saver"),
            ("balanced", "Balanced"),
            ("performance", "Performance"),
        ):
            button = QRadioButton(label)
            button.setObjectName("QuickPageToggle")
            button.clicked.connect(lambda _checked=False, mode=name: self._set_profile(mode))
            group.addButton(button)
            self._profile_buttons[name] = button
            layout.addWidget(button)
        return page

    def _sound_page(self) -> QWidget:
        page, layout = self._subpage("Sound")
        layout.addWidget(QLabel("Output"))
        self._output_slider = self._slider()
        self._output_slider.sliderReleased.connect(self._set_volume)
        layout.addWidget(self._output_slider)
        layout.addWidget(QLabel("Microphone"))
        self._input_slider = self._slider()
        self._input_slider.sliderReleased.connect(self._set_input_volume)
        layout.addWidget(self._input_slider)
        return page

    def _session_page(self) -> QWidget:
        page, layout = self._subpage("Session")
        for text, action in (
            ("Lock", self._lock),
            ("Log out", lambda: self._session("logout")),
            ("Shut down", lambda: self._session("shutdown")),
            ("Cancel", self.dismissed),
        ):
            button = QPushButton(text)
            button.setObjectName("QuickPageToggle")
            button.clicked.connect(action)
            layout.addWidget(button)
        return page

    # ------------------------------------------------------------ transitions

    def _show_page(self, name: str) -> None:
        if name == self._current or name not in self.pages:
            return
        forward = name != "main"
        old = self.pages[self._current]
        new = self.pages[name]
        width = self.viewport.width()
        step = width if forward else -width

        self._refresh_page(name)
        new.setGeometry(step, 0, width, self.viewport.height())
        new.show()
        old.raise_()
        old.show()

        outgoing = QPropertyAnimation(old, b"pos", self.plate)
        outgoing.setStartValue(QPoint(0, 0))
        outgoing.setEndValue(QPoint(-step, 0))
        outgoing.setDuration(220)
        outgoing.setEasingCurve(QEasingCurve.Type.InOutQuad)
        incoming = QPropertyAnimation(new, b"pos", self.plate)
        incoming.setStartValue(QPoint(step, 0))
        incoming.setEndValue(QPoint(0, 0))
        incoming.setDuration(220)
        incoming.setEasingCurve(QEasingCurve.Type.InOutQuad)
        incoming.finished.connect(
            lambda: (old.hide(), setattr(self, "_current", name), new.raise_())
        )
        self._animations = [outgoing, incoming]
        outgoing.start()
        incoming.start()

    def _back(self) -> None:
        self._show_page("main")

    # ---------------------------------------------------------------- state

    def open_at(self) -> None:
        self._refresh_page("main")
        if self._current != "main":
            self.pages[self._current].hide()
            self.pages["main"].show()
            self._current = "main"
        self.plate.adjustSize()
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        if self.panel.panel_position == "bottom":
            y = bar.top() - self.plate.height() - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.place(QPoint(window.width() - WIDTH - 10, y))
        super().open_at()

    def _set_tile(self, key: str, checked: bool, text: str | None = None) -> None:
        self._tiles[key].setChecked(checked)
        if text is not None:
            self._tiles[key].setText(text)
        arrow = self._tile_arrows.get(key)
        if arrow is not None:
            arrow.setProperty("active", "true" if checked else "false")
            size = 28 if checked else 20
            arrow.setFixedSize(size, 64)
            arrow.setIconSize(QSize(size - 6, size - 6))
            arrow.style().unpolish(arrow)
            arrow.style().polish(arrow)
            arrow.update()

    def _refresh_page(self, name: str) -> None:
        from oxide_settings import bluetooth, display, network, power, sound

        if name in ("main", "wifi"):
            enabled = _safe(network.wifi_enabled, False)
            self._set_tile(
                "wifi", enabled, f"Wi-Fi\n{_safe(self._wifi_name, '') or 'None'}"
            )
            if name == "wifi":
                self._wifi_toggle.setChecked(enabled)
                self._wifi_networks.clear()
                for item in _safe(lambda: network.wifi_networks(False), []) or []:
                    label = getattr(item, "ssid", "")
                    if label:
                        self._wifi_networks.addItem(str(label))
        if name in ("main", "bluetooth"):
            adapters = _safe(bluetooth.adapters, []) or []
            powered = bool(adapters) and bool(adapters[0].powered)
            self._set_tile(
                "bluetooth",
                powered,
                f"Bluetooth\n{_safe(self._device_name, '') or 'None'}",
            )
            if name == "bluetooth":
                self._bluetooth_toggle.setChecked(powered)
                self._bluetooth_devices.clear()
                for device in _safe(bluetooth.devices, []) or []:
                    self._bluetooth_devices.addItem(device.name or device.address)
        if name in ("main", "power"):
            profiles, active = _safe(power.profiles, ([], None)) or ([], None)
            label = {
                "power-saver": "Saver",
                "balanced": "Balanced",
                "performance": "Perf.",
            }.get(active or "", active or "Balanced")
            self._set_tile("power", active not in (None, "balanced"), label)
            if name == "power":
                for key, button in self._profile_buttons.items():
                    button.setChecked(key == active)
        if name in ("main", "sound"):
            snapshot = _safe(sound.snapshot)
            output = snapshot.default_output if snapshot is not None else None
            percent = next(
                (device.volume for device in snapshot.outputs if device.name == output),
                0,
            ) if snapshot is not None else 0
            self.volume.setValue(percent)
            self._output_slider.setValue(percent)
            if name == "sound" and snapshot is not None:
                input_name = snapshot.default_input
                input_percent = next(
                    (device.volume for device in snapshot.inputs if device.name == input_name),
                    0,
                )
                self._input_slider.setValue(input_percent)
        has_brightness = _safe(display.brightness) is not None
        snapshot = _safe(sound.snapshot)
        has_mic = snapshot is not None and snapshot.default_input is not None
        if not has_brightness and not has_mic:
            self.second_row.hide()
        else:
            self.second_row.show()
            if has_brightness:
                self.second_kind = "brightness"
                self.second_icon.setPixmap(images.asset_pixmap("sun.svg", 14))
                self.second_slider.setValue(_safe(display.brightness, 0) or 0)
            else:
                self.second_kind = "microphone"
                self.second_icon.setPixmap(images.asset_pixmap("volume.svg", 14))
                self.second_slider.setValue(
                    next(
                        (
                            device.volume
                            for device in snapshot.inputs
                            if device.name == snapshot.default_input
                        ),
                        0,
                    )
                )
        if name == "main":
            battery = _safe(_battery)
            self.battery.setVisible(battery is not None)
            if battery is not None:
                self.battery.setText(f" {battery.percent}%")
                self.battery.setIcon(images.asset_pixmap("battery.svg", 18))
            self._set_tile("night", _pref("night-light") == "on")
            self._set_tile("dark", _pref("dark-mode") == "on")

    @staticmethod
    def _wifi_name() -> str:
        from oxide_settings import network

        for item in network.wifi_networks(False):
            if getattr(item, "active", False):
                return str(getattr(item, "ssid", ""))
        return ""

    @staticmethod
    def _device_name() -> str:
        from oxide_settings import bluetooth

        devices = bluetooth.devices()
        for device in devices:
            if device.connected:
                return device.name or device.address
        return devices[0].name if devices else ""

    # --------------------------------------------------------------- actions

    def _toggle_wifi(self, _checked: bool = False) -> None:
        from oxide_settings import network

        value = not _safe(network.wifi_enabled, False)
        _safe(lambda: network.set_wifi_enabled(value))
        self._refresh_page("main")

    def _toggle_bluetooth(self, _checked: bool = False) -> None:
        from oxide_settings import bluetooth

        adapters = _safe(bluetooth.adapters, []) or []
        if not adapters:
            return
        _safe(
            lambda: bluetooth.set_powered(
                adapters[0].path, not bool(adapters[0].powered)
            )
        )
        self._refresh_page("main")

    def _toggle_device(self, text: str) -> None:
        from oxide_settings import bluetooth

        for device in _safe(bluetooth.devices, []) or []:
            if (device.name or device.address) == text:
                _safe(
                    lambda: (
                        bluetooth.disconnect(device.path)
                        if device.connected
                        else bluetooth.connect(device.path)
                    )
                )
                break

    def _cycle_profile(self, _checked: bool = False) -> None:
        self._show_page("power")

    def _set_profile(self, mode: str) -> None:
        from oxide_settings import power

        _safe(lambda: power.set_profile(mode))
        self._refresh_page("main")

    def _toggle_night(self, _checked: bool = False) -> None:
        _set_pref("night-light", "off" if _pref("night-light") == "on" else "on")
        self._refresh_page("main")

    def _toggle_dark(self, _checked: bool = False) -> None:
        _set_pref("dark-mode", "off" if _pref("dark-mode") == "on" else "on")
        self._refresh_page("main")

    def _toggle_airplane(self, _checked: bool = False) -> None:
        from oxide_settings import network

        enabled = bool(_safe(network.airplane_mode, False))
        _safe(lambda: network.set_airplane_mode(not enabled))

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

    def _set_input_volume(self) -> None:
        from oxide_settings import sound

        snapshot = _safe(sound.snapshot)
        if snapshot is None or snapshot.default_input is None:
            return
        _safe(
            lambda: sound.set_volume(
                sound.INPUT, snapshot.default_input, self._input_slider.value()
            )
        )

    def _set_second(self) -> None:
        from oxide_settings import display, sound

        if self.second_kind == "brightness":
            _safe(lambda: display.set_brightness(self.second_slider.value()))
            return
        snapshot = _safe(sound.snapshot)
        if snapshot is None or snapshot.default_input is None:
            return
        _safe(
            lambda: sound.set_volume(
                sound.INPUT, snapshot.default_input, self.second_slider.value()
            )
        )

    def _lock(self) -> None:
        import subprocess

        try:
            subprocess.Popen(["loginctl", "lock-session"])
        except OSError:
            pass
        self.dismissed()

    def _session(self, what: str) -> None:
        self.dismissed()
        self.panel.session.ask(what, None)

    def _open_settings(self) -> None:
        import subprocess

        try:
            subprocess.Popen(["oxide-settings-qt"])
        except OSError:
            pass
        self.dismissed()

    def dismissed(self) -> None:
        self.close_surface()


def _battery():
    from oxide_settings import power

    return power.battery()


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
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(5)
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
                    self.notifications.addItem(" - ".join(labels[:2]))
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
