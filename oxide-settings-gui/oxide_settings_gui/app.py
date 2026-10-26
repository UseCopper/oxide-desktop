"""The application object and the entry point."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, Gtk

from .window import SettingsWindow


class SettingsApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id="org.oxide.Settings",
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        stylesheet = Path(__file__).with_name("style.css")
        try:
            provider.load_from_data(stylesheet.read_text(encoding="utf-8"), -1)
        except OSError:
            pass
        else:
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display,
                    provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )

    def do_activate(self) -> None:
        window = self.get_active_window()
        if window is None:
            window = SettingsWindow(application=self)
        window.present()


def main(argv: list[str] | None = None) -> int:
    application = SettingsApplication()
    return application.run(argv)
