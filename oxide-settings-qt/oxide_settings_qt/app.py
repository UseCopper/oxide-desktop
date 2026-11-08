"""The Qt settings application."""

from __future__ import annotations

import sys

from PySide6.QtCore import QTimer

from PySide6.QtWidgets import QApplication

from .polkit import PolkitAgent
from .theme import Theme
from .window import SettingsWindow


class SettingsApplication(QApplication):
    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        self.setApplicationName("Settings")
        self.setApplicationDisplayName("Settings")
        self.setOrganizationName("Oxide")
        self.setDesktopFileName("org.oxide.Settings")

        self.theme = Theme()
        self.window = SettingsWindow(self)
        self.window.show()

        # The model uses Gio for PackageKit signals and some settings. Iterate
        # the default GLib context alongside Qt so those callbacks still run.
        self._glib_timer = QTimer(self)
        self._glib_timer.setInterval(10)
        self._glib_timer.timeout.connect(self._pump_glib)
        self._glib_timer.start()

        try:
            self.polkit = PolkitAgent(self)
        except Exception:  # noqa: BLE001 - no agent is not a startup failure
            self.polkit = None
        self.aboutToQuit.connect(self._shutdown)

    def _shutdown(self) -> None:
        if self.polkit is not None:
            self.polkit.close()
            self.polkit = None

    def _pump_glib(self) -> None:
        try:
            from gi.repository import GLib
        except Exception:  # noqa: BLE001 - a build without PyGObject
            return
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def apply_accent(self, value: str) -> None:
        self.theme.apply(value)
        self.window.accent_changed(value)


def main(argv: list[str] | None = None) -> int:
    application = SettingsApplication(argv or sys.argv)
    return application.exec()
