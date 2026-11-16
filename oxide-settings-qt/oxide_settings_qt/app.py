"""The Qt settings application."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QTimer

from PySide6.QtWidgets import QApplication

from oxide_settings import appearance

from .polkit import PolkitAgent
from .theme import Theme
from .window import SettingsWindow


def _install_crash_log() -> None:
    """Keep the app alive through an unhandled exception, and keep the answer.

    A raise inside a callback used to end the whole app with nothing left
    behind but an ABRT notice with no traceback. The exception is still
    reported on the console, and the traceback is appended to a file under the
    state directory, so what happened is answerable later.
    """

    def hook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            base = os.environ.get("XDG_STATE_HOME")
            root = Path(base) if base else Path.home() / ".local" / "state"
            directory = root / "oxide-desktop"
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / "crashes.log").open("a", encoding="utf-8") as handle:
                handle.write(text)
        except OSError:
            pass
        sys.stderr.write(text)
        sys.stderr.flush()

    sys.excepthook = hook


class SettingsApplication(QApplication):
    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        self.setApplicationName("Settings")
        # Do not set an application display name. Qt appends it to every
        # window title with an em dash on Wayland, which turned the account
        # dialog into "Account — Settings".
        self.setOrganizationName("Oxide")
        self.setDesktopFileName("org.oxide.Settings")
        _install_crash_log()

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
        self._accent_session = None
        self._accent_subscriptions: list[int] = []
        self._install_accent()
        self.aboutToQuit.connect(self._shutdown)

    def _install_accent(self) -> None:
        try:
            from gi.repository import Gio
        except Exception:  # noqa: BLE001 - a build without PyGObject
            return
        try:
            session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception:  # noqa: BLE001 - no session bus is not a startup failure
            return
        self._accent_session = session
        self._accent_subscriptions.append(
            session.signal_subscribe(
                "org.oxide.Desktop",
                "org.oxide.Desktop",
                "AppearanceChanged",
                "/org/oxide/Desktop",
                None,
                Gio.DBusSignalFlags.NONE,
                self._appearance_changed,
                None,
            )
        )
        self._accent_subscriptions.append(
            session.signal_subscribe(
                "org.freedesktop.portal.Desktop",
                "org.freedesktop.portal.Settings",
                "SettingChanged",
                "/org/freedesktop/portal/desktop",
                None,
                Gio.DBusSignalFlags.NONE,
                self._portal_changed,
                None,
            )
        )

    def _appearance_changed(
        self, _connection, _sender, _path, _interface, _signal, parameters, _data
    ) -> None:
        try:
            accent, _wallpaper, _mode = parameters.unpack()
        except Exception:  # noqa: BLE001 - a malformed signal is ignored
            return
        if accent:
            self.apply_accent(accent)

    def _portal_changed(
        self, _connection, _sender, _path, _interface, _signal, parameters, _data
    ) -> None:
        try:
            namespace, key, _value = parameters.unpack()
        except Exception:  # noqa: BLE001 - a malformed signal is ignored
            return
        if namespace == "org.freedesktop.appearance" and key == "accent-color":
            try:
                self.apply_accent(appearance.current(include_gtk=False).accent)
            except Exception:  # noqa: BLE001 - keep the current accent
                pass

    def _shutdown(self) -> None:
        if self._accent_session is not None:
            for subscription in self._accent_subscriptions:
                self._accent_session.signal_unsubscribe(subscription)
        self._accent_subscriptions.clear()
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
