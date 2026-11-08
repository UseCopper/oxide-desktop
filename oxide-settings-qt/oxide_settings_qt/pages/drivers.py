from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import drivers

from .. import icons, widgets
from ..tasks import error_text, run_async
from .base import Page


class DriversPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Updates & Drivers",
            "updates",
            keywords=(
                "updates",
                "drivers",
                "graphics",
                "gpu",
                "nvidia",
                "amd",
                "intel",
                "mesa",
            ),
        )
        self.cards = QWidget()
        self.cards_layout = QVBoxLayout(self.cards)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(14)
        self.add(self.cards)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(
            lambda: (drivers.report(), drivers.packagekit_available()),
            self._loaded,
            self.show_error,
        )

    def _clear(self) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _loaded(self, result) -> None:
        report, packagekit = result
        self._clear()
        if not packagekit:
            self.cards_layout.addWidget(
                widgets.Notice(
                    "Driver updates need the software manager",
                    "PackageKit is not running or not installed.",
                    "warning",
                )
            )
        if not report:
            self.cards_layout.addWidget(
                widgets.EmptyState("No graphics card found", "drivers")
            )
            return
        for item in report:
            card = DriverCard(self, item, packagekit)
            self.cards_layout.addWidget(card)
            if packagekit:
                card.check()


class DriverCard(QFrame):
    def __init__(self, page: DriversPage, item: drivers.GpuDriver, packagekit: bool) -> None:
        super().__init__()
        self.setObjectName("GroupCard")
        self.page = page
        self.item = item
        self.packagekit = packagekit
        self._loaded = False
        self._running = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(12)
        image = QLabel()
        image.setPixmap(icons.icon("gpu", 28).pixmap(28, 28))
        image.setAlignment(Qt.AlignTop)
        header.addWidget(image, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(3)
        name = QLabel(item.gpu.display_name)
        name.setStyleSheet("font-size: 11pt; font-weight: 600;")
        name.setWordWrap(True)
        meta = QLabel(self._meta_text())
        meta.setStyleSheet("color: rgba(232,232,232,0.60);")
        meta.setWordWrap(True)
        text.addWidget(name)
        text.addWidget(meta)
        header.addLayout(text, 1)
        self.check_button = QPushButton("Check for updates")
        self.check_button.setProperty("flat", True)
        self.check_button.setEnabled(packagekit)
        self.check_button.clicked.connect(self.check)
        header.addWidget(self.check_button, 0, Qt.AlignTop)
        layout.addLayout(header)

        self.updates = QVBoxLayout()
        self.updates.setSpacing(8)
        layout.addLayout(self.updates)

    def _meta_text(self) -> str:
        module = self.item.gpu.module or self.item.gpu.driver or "no kernel module"
        parts = [module]
        if self.item.version:
            parts.append(f"version {self.item.version}")
        parts.append("loaded" if self.item.loaded else "not loaded")
        return " · ".join(parts)

    def _clear_updates(self) -> None:
        while self.updates.count():
            item = self.updates.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def check(self) -> None:
        if not self.packagekit or self._running or self._loaded:
            return
        self._running = True
        self.check_button.setEnabled(False)
        self.check_button.setText("Checking…")
        self._clear_updates()
        self.updates.addWidget(
            widgets.Notice(
                "Checking for updates…", "Reading the package database.", "info"
            )
        )
        try:
            drivers.search_driver_packages(
                self.item.gpu.vendor, self._filled, self._failed
            )
        except Exception as err:  # noqa: BLE001 - shown in the card
            self._failed(err)

    def _filled(self, packages) -> None:
        self._loaded = True
        self._running = False
        self.check_button.setEnabled(True)
        self.check_button.setText("Check again")
        self._clear_updates()
        update = drivers.update_summary(packages)
        if update.installed_version is None:
            self.updates.addWidget(
                widgets.Notice(
                    "No driver update is available",
                    "This card is using the driver built into the system.",
                    "info",
                )
            )
            return
        if not update.available:
            self.updates.addWidget(
                widgets.Notice(
                    "Your driver is up to date",
                    f"Version {update.installed_version} is installed.",
                    "info",
                )
            )
            return
        row = widgets.Row(
            "Update available",
            f"Version {update.target_version} is ready to install.",
        )
        button = QPushButton("Update")
        button.setProperty("kind", "suggested")
        button.clicked.connect(lambda: self._confirm(update))
        row.add_suffix(button)
        self.updates.addWidget(row)
        installed = QLabel(f"Installed version {update.installed_version}")
        installed.setStyleSheet("color: rgba(232,232,232,0.50);")
        self.updates.addWidget(installed)

    def _failed(self, err: BaseException) -> None:
        self._loaded = False
        self._running = False
        self.check_button.setEnabled(True)
        self.check_button.setText("Check again")
        self._clear_updates()
        self.updates.addWidget(
            widgets.Notice("Could not check for updates", error_text(err), "warning")
        )

    def _confirm(self, update: drivers.DriverUpdate) -> None:
        dialog = widgets.Dialog(
            "Update graphics driver?",
            f"Install version {update.target_version}? This can take a few "
            "minutes, and the screen may flicker while it is applied.",
            self.window(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("update", "Update", "suggested")
        dialog.set_default_response("update")

        def answered(response: str) -> None:
            if response == "update":
                self._install(update)

        dialog.response.connect(answered)
        dialog.present()

    def _install(self, update: drivers.DriverUpdate) -> None:
        self.check_button.setEnabled(False)
        self.check_button.setText("Installing…")
        drivers.install_packages(update.package_ids, self._installed, self._failed)

    def _installed(self, _ok: bool) -> None:
        self.page.reload()
