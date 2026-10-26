"""Theme, accent and wallpaper."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gdk, Gtk

from oxide_settings import appearance

from ..util import add, clear, row
from .base import Page


class AppearancePage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Appearance")
        self.set_icon_name("applications-graphics-symbolic")

        self.theme_group = Adw.PreferencesGroup(title="Theme")
        self.add(self.theme_group)

        self.accent_group = Adw.PreferencesGroup(
            title="Accent",
            description="The colour the panel uses for what is chosen.",
        )
        self.accent_row = Adw.ActionRow(
            title="Accent colour",
            subtitle="Remembered for oxide-desktop",
        )
        self.accent_button = Gtk.ColorButton()
        self.accent_button.set_title("Choose the accent colour")
        self.accent_button.connect("color-set", self._accent_chosen)
        self.accent_row.add_suffix(self.accent_button)
        self.accent_group.add(self.accent_row)
        self.add(self.accent_group)

        self.wallpaper_group = Adw.PreferencesGroup(title="Wallpaper")
        self.add(self.wallpaper_group)

        note = Adw.PreferencesGroup(title="Live changes")
        note.add(
            row(
                "Saved for the next session",
                "The accent is written to ~/.config/oxide-desktop/settings.conf. "
                "The running panel still reads the session's accent from the XDG portal; "
                "watching this file is the next desktop-side piece.",
                "dialog-information-symbolic",
            )
        )
        self.add(note)

        self.reload()

    def reload(self) -> None:
        current = appearance.current()
        clear(self.theme_group)
        add(self.theme_group, row("Theme", current.theme or "System default"))
        add(self.theme_group, row("Icons", current.icon_theme or "System default"))
        add(self.theme_group, row("Scheme", "Dark" if current.dark else "Light"))

        self.accent_row.set_subtitle(
            f"{current.accent} · from the {current.accent_source}"
        )
        rgba = Gdk.RGBA()
        if rgba.parse(current.accent):
            self.accent_button.set_rgba(rgba)

        clear(self.wallpaper_group)
        add(self.wallpaper_group, row("Picture", current.wallpaper or "System default"))
        add(self.wallpaper_group, 
            row(
                "Changing it",
                "Choosing a picture and having the desktop pick it up is the next step; "
                "this prototype reads the current one.",
                "dialog-information-symbolic",
            )
        )

    def _accent_chosen(self, button: Gtk.ColorButton) -> None:
        rgba = button.get_rgba()
        value = "#{:02x}{:02x}{:02x}".format(
            round(max(0.0, min(1.0, rgba.red)) * 255),
            round(max(0.0, min(1.0, rgba.green)) * 255),
            round(max(0.0, min(1.0, rgba.blue)) * 255),
        )
        try:
            saved = appearance.set_accent(value)
        except (ValueError, OSError) as err:
            self.toast(f"Could not save the accent: {err}")
            return
        self.accent_row.set_subtitle(f"{saved} · saved for the next session")
        self.toast("Accent saved for the next oxide-desktop session")
