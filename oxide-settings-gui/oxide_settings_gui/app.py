"""The application object and the entry point."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, GLib, Gtk

from oxide_settings import appearance

from .polkit import PolkitAgent
from .theme import Theme
from .window import SettingsWindow


class SettingsApplication(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id="org.oxide.Settings",
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self.theme: Theme | None = None
        self.polkit: PolkitAgent | None = None
        self._accent_connection: Gio.DBusConnection | None = None
        self._subscriptions: list[int] = []

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)

        # Oxide is a dark desktop. Prefer the dark variant so the window never
        # flashes white when run outside its own session.
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", True)

        self.theme = Theme()
        self._install_accent()

        # Privileged changes (accounts, time) ask the session's polkit agent.
        # If this session already has one, registration is refused and that
        # agent keeps the job; neither case is fatal.
        try:
            self.polkit = PolkitAgent(self)
        except Exception:  # noqa: BLE001 - no agent is not a startup failure
            self.polkit = None

    def do_shutdown(self) -> None:
        if self.polkit is not None:
            self.polkit.close()
            self.polkit = None
        if self._accent_connection is not None:
            for subscription in self._subscriptions:
                self._accent_connection.signal_unsubscribe(subscription)
        self._subscriptions.clear()
        Gtk.Application.do_shutdown(self)

    def do_activate(self) -> None:
        window = self.get_active_window()
        if window is None:
            window = SettingsWindow(application=self)
        window.present()

    # ---------------------------------------------------------------- accent

    def _install_accent(self) -> None:
        self._reload_accent()
        try:
            connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            return
        self._accent_connection = connection
        self._subscriptions.append(
            connection.signal_subscribe(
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
        self._subscriptions.append(
            connection.signal_subscribe(
                "org.freedesktop.portal.Desktop",
                "org.freedesktop.portal.Settings",
                "SettingChanged",
                "/org/freedesktop/portal/desktop",
                None,
                Gio.DBusSignalFlags.NONE,
                self._portal_settings_changed,
                None,
            )
        )

    def _reload_accent(self) -> None:
        try:
            current = appearance.current()
        except Exception:  # noqa: BLE001 - no session is not a startup failure
            return
        self.apply_accent(current.accent, current.accent_source)

    def apply_accent(self, value: str, source: str = "oxide") -> None:
        rgba = Gdk.RGBA()
        if not isinstance(value, str) or not rgba.parse(value):
            return
        if self.theme is not None:
            self.theme.apply(value)
        window = self.get_active_window()
        if isinstance(window, SettingsWindow):
            window.accent_changed(value, source)

    def _appearance_changed(
        self,
        _connection,
        _sender,
        _path,
        _interface,
        _signal,
        parameters,
        _data,
    ) -> None:
        try:
            accent, _wallpaper, _mode = parameters.unpack()
        except Exception:  # noqa: BLE001 - a malformed signal is ignored
            return
        if accent:
            self.apply_accent(accent, "oxide")
        else:
            self._reload_accent()

    def _portal_settings_changed(
        self,
        _connection,
        _sender,
        _path,
        _interface,
        _signal,
        parameters,
        _data,
    ) -> None:
        try:
            namespace, key, _value = parameters.unpack()
        except Exception:  # noqa: BLE001 - a malformed signal is ignored
            return
        if namespace == "org.freedesktop.appearance" and key == "accent-color":
            self._reload_accent()


def main(argv: list[str] | None = None) -> int:
    application = SettingsApplication()
    return application.run(argv)
