"""The look: theme, icons, accent and wallpaper.

The accent is the interesting one, because there are two truths. The panel
reads it from the XDG portal, which is what the session is actually using
today; the settings file under `~/.config/oxide-desktop` is where this
prototype writes a change. `source` says which one was used, and the GUI shows
that the file is the contract for the next desktop release rather than
something the running session has already picked up.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import dbus, oxide

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_SETTINGS = "org.freedesktop.portal.Settings"
DEFAULT_ACCENT = "#d8d8d8"


@dataclass(frozen=True)
class Appearance:
    theme: str
    icon_theme: str
    dark: bool
    accent: str
    accent_source: str
    wallpaper: str | None


def _gtk_settings():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        return Gtk.Settings.get_default()
    except Exception:
        return None


def _portal_accent() -> str | None:
    try:
        connection = dbus.bus(system=False)
        reply = dbus.call(
            connection,
            PORTAL,
            PORTAL_PATH,
            PORTAL_SETTINGS,
            "ReadOne",
            "(ss)",
            ("org.freedesktop.appearance", "accent-color"),
            "(v)",
            timeout=800,
        )
        value = reply.unpack()[0]
        # The portal hands back a `(ddd)`; depending on the portal version it
        # arrives already unpacked as the triple or as a variant holding it.
        while isinstance(value, tuple) and len(value) == 1 and isinstance(value[0], tuple):
            value = value[0]
        if isinstance(value, (tuple, list)) and len(value) == 3:
            red, green, blue = (float(component) for component in value)
            to_byte = lambda component: round(max(0.0, min(1.0, component)) * 255)
            return f"#{to_byte(red):02x}{to_byte(green):02x}{to_byte(blue):02x}"
    except (dbus.DBusError, ValueError, TypeError):
        pass
    return None


def _gnome_wallpaper() -> str | None:
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio

        source = Gio.Settings.new("org.gnome.desktop.background")
        for key in ("picture-uri-dark", "picture-uri"):
            value = source.get_string(key)
            if value:
                return value.removeprefix("file://")
    except Exception:
        pass
    return None


def current() -> Appearance:
    settings = _gtk_settings()
    theme = ""
    icons = ""
    dark = False
    if settings is not None:
        theme = str(settings.get_property("gtk-theme-name") or "")
        icons = str(settings.get_property("gtk-icon-theme-name") or "")
        dark = bool(settings.get_property("gtk-application-prefer-dark-theme"))
    configured = oxide.accent()
    from_portal = _portal_accent()
    wallpaper = oxide.wallpaper() or _gnome_wallpaper()
    return Appearance(
        theme=theme,
        icon_theme=icons,
        dark=dark,
        accent=configured or from_portal or DEFAULT_ACCENT,
        accent_source="settings file" if configured else "portal" if from_portal else "default",
        wallpaper=wallpaper,
    )


def set_accent(value: str) -> str:
    """Remember the accent for oxide-desktop and return it in `#rrggbb`."""
    return oxide.set_accent(value)


def set_wallpaper(path: str | Path) -> str:
    return oxide.set_wallpaper(path)
