"""The look: theme, icons, accent and wallpaper.

Two truths, and the split matters.

The **compositor** owns the accent, the wallpaper and how it is fitted. It
serves them on `org.oxide.Desktop` and applies a change to the running session
before it writes its own configuration. This module asks it to change and reads
back what it says; it does not write the desktop's file behind its back.

The **theme and icon theme** are GTK's, read here for display only. Changing
them is not part of the desktop's own appearance.

When no oxide desktop is running — the settings app on GNOME, for instance —
the current values still have to be shown. They are read from the settings file
and the XDG portal for display, and changes say that they need the desktop
rather than silently writing a file nothing will read.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import dbus, oxide

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
PORTAL_SETTINGS = "org.freedesktop.portal.Settings"
DEFAULT_ACCENT = "#d8d8d8"

OXIDE = "org.oxide.Desktop"
OXIDE_PATH = "/org/oxide/Desktop"
OXIDE_INTERFACE = "org.oxide.Desktop"

# The names the compositor and the settings file use, with the words a person
# reads. The order is the order of the picker.
MODES = (
    ("fill", "Fill"),
    ("fit", "Fit"),
    ("stretch", "Stretch"),
    ("center", "Center"),
)
MODE_NAMES = dict(MODES)


@dataclass(frozen=True)
class Appearance:
    theme: str
    icon_theme: str
    dark: bool
    accent: str
    accent_source: str
    wallpaper: str | None
    mode: str
    live: bool


def _session():
    return dbus.bus(system=False)


def desktop_available() -> bool:
    """Whether an oxide compositor is there to change."""
    try:
        return dbus.has_owner(_session(), OXIDE)
    except dbus.DBusError:
        return False


def _call(method: str, signature: str | None, args=(), reply: str | None = None):
    return dbus.call(_session(), OXIDE, OXIDE_PATH, OXIDE_INTERFACE, method, signature, args, reply)


def desktop_appearance() -> tuple[str, str, str] | None:
    """`(accent, wallpaper, mode)` as the compositor has them, or None."""
    try:
        reply = _call("GetAppearance", None, (), "(sss)")
        return reply.unpack()
    except dbus.DBusError:
        return None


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
        reply = dbus.call(
            _session(),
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
            if not value:
                continue
            parsed = urlparse(value)
            if parsed.scheme == "file":
                # A `file://` URI percent-encodes spaces and non-ASCII bytes;
                # the path Gtk.Picture wants is the decoded one.
                path = unquote(parsed.path)
                return path if Path(path).is_file() else None
            return value
    except Exception:
        pass
    return None


def current(*, include_gtk: bool = True) -> Appearance:
    settings = _gtk_settings() if include_gtk else None
    theme = ""
    icons = ""
    dark = False
    if settings is not None:
        theme = str(settings.get_property("gtk-theme-name") or "")
        icons = str(settings.get_property("gtk-icon-theme-name") or "")
        dark = bool(settings.get_property("gtk-application-prefer-dark-theme"))

    live = False
    accent = None
    wallpaper = None
    mode = oxide.read_settings().get("wallpaper-mode", "fill")
    remote = desktop_appearance() if desktop_available() else None
    if remote is not None:
        remote_accent, remote_wallpaper, remote_mode = remote
        live = True
        accent = remote_accent or None
        wallpaper = remote_wallpaper or None
        mode = remote_mode or mode
    if accent is None:
        accent = oxide.accent()
        source = "settings file" if accent else None
    else:
        source = "oxide"
    if accent is None:
        accent = _portal_accent()
        source = "portal" if accent else None
    if accent is None:
        accent = DEFAULT_ACCENT
        source = "default"
    if wallpaper is None:
        wallpaper = oxide.wallpaper() or _gnome_wallpaper()
    return Appearance(
        theme=theme,
        icon_theme=icons,
        dark=dark,
        accent=accent,
        accent_source=source,
        wallpaper=wallpaper,
        mode=mode if mode in MODE_NAMES else "fill",
        live=live,
    )


def set_accent(value: str) -> str:
    """Ask the compositor to change the accent and remember it."""
    normalized = oxide.normalize_hex(value)
    if not desktop_available():
        raise dbus.ServiceUnavailable("Oxide Desktop is not running")
    reply = _call("ChangeAccent", "(s)", (normalized,), "(b)")
    if not reply.unpack()[0]:
        raise ValueError("Oxide Desktop refused that color")
    return normalized


def set_wallpaper(path: str | Path, mode: str) -> str:
    """Ask the compositor to change the wallpaper and how it is fitted."""
    if mode not in MODE_NAMES:
        raise ValueError(f"{mode!r} is not a wallpaper mode")
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    if not desktop_available():
        raise dbus.ServiceUnavailable("Oxide Desktop is not running")
    reply = _call("ChangeWallpaper", "(ss)", (str(path), mode), "(b)")
    if not reply.unpack()[0]:
        raise ValueError("Oxide Desktop refused that wallpaper")
    return str(path)


def mode_name(mode: str) -> str:
    return MODE_NAMES.get(mode, mode.title())
