from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import system

from .. import icons, widgets
from .base import Page


class AboutPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "About",
            "about",
            keywords=(
                "about",
                "system",
                "hardware",
                "kernel",
                "memory",
                "cpu",
                "gpu",
                "session",
                "version",
                "hostname",
                "network",
                "interfaces",
            ),
        )
        self._info: system.SystemInfo | None = None

        copy_button = QPushButton()
        copy_button.setIcon(icons.icon("copy", 16))
        copy_button.setToolTip("Copy system details")
        copy_button.setProperty("flat", True)
        copy_button.clicked.connect(self._copy)
        self.add_action(copy_button)

        self.cards = QWidget()
        self.cards_layout = QVBoxLayout(self.cards)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(18)
        self.add(self.cards)

    def on_shown(self) -> None:
        self.load(system.system_info, self._loaded, self.show_error)

    def _clear(self) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _row(self, title: str, detail: str, icon_name: str) -> widgets.Row:
        return widgets.Row(title, detail, icon_name)

    def _loaded(self, info: system.SystemInfo) -> None:
        self._info = info
        self._clear()
        self.cards_layout.addWidget(self._hero(info))

        machine = widgets.Group("System")
        machine.add(self._row("Host", info.hostname, "computer"))
        machine.add(self._row("Operating system", info.os_name, "settings"))
        machine.add(self._row("Kernel", info.kernel, "kernel"))
        self.cards_layout.addWidget(machine)

        hardware = widgets.Group("Hardware")
        hardware.add(self._row("Processor", info.cpu, "cpu"))
        hardware.add(self._row("Memory", info.memory, "memory"))
        for gpu in info.gpus:
            hardware.add(
                self._row(
                    gpu.display_name,
                    f"{gpu.card} · {gpu.driver or 'no driver'}",
                    "gpu",
                )
            )
        self.cards_layout.addWidget(hardware)

        network = widgets.Group("Interfaces")
        if not info.interfaces:
            network.add(self._row("No network interfaces", "", "network"))
        for interface in info.interfaces:
            detail = interface.state
            if interface.address:
                detail = f"{detail} · {interface.address}"
            if interface.wireless:
                detail += " · wireless"
            network.add(
                self._row(
                    interface.name,
                    detail,
                    "wifi" if interface.wireless else "ethernet",
                )
            )
        self.cards_layout.addWidget(network)

        session = widgets.Group("Session")
        session.add(self._row("Desktop", info.desktop, "session"))
        session.add(self._row("Session type", info.session_type, "kernel"))
        self.cards_layout.addWidget(session)

    def _hero(self, info: system.SystemInfo) -> QWidget:
        card = QFrame()
        card.setObjectName("GroupCard")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(18)
        image = QLabel()
        image.setPixmap(icons.icon("computer", 64).pixmap(64, 64))
        layout.addWidget(image, 0, Qt.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(4)
        title = QLabel(info.os_name)
        title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        host = QLabel(info.hostname)
        host.setStyleSheet("color: rgba(232,232,232,0.60);")
        text.addWidget(title)
        text.addWidget(host)
        layout.addLayout(text, 1)
        return card

    def _copy(self) -> None:
        if self._info is None:
            return
        info = self._info
        lines = [
            f"Host: {info.hostname}",
            f"Operating system: {info.os_name}",
            f"Kernel: {info.kernel}",
            f"Processor: {info.cpu}",
            f"Memory: {info.memory}",
            f"Desktop: {info.desktop}",
            f"Session: {info.session_type}",
        ]
        QApplication.clipboard().setText("\n".join(lines))
