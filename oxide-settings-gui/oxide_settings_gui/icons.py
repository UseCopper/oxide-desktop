"""Icon lookup that prefers Material names, then falls back to the theme.

The panel draws Google Material Symbols. A desktop icon theme may not carry
those names, so each semantic name has a Material candidate and an Adwaita
fallback; whichever the current theme actually has is the one used.
"""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk

FALLBACK = "application-x-executable-symbolic"
_BUNDLED = Path(__file__).with_name("material-icons")
_registered = False

# semantic name -> (Material name, Adwaita fallback)
ALIASES: dict[str, tuple[str, str]] = {
    "appearance": ("palette", "applications-graphics-symbolic"),
    "wifi": ("wifi", "network-wireless-symbolic"),
    "ethernet": ("lan", "network-wired-symbolic"),
    "network": ("lan", "network-wired-symbolic"),
    "bluetooth": ("bluetooth", "bluetooth-active-symbolic"),
    "display": ("monitor", "video-display-symbolic"),
    "sound": ("volume_up", "audio-volume-high-symbolic"),
    "microphone": ("mic", "audio-input-microphone-symbolic"),
    "headphones": ("headphones", "audio-headphones-symbolic"),
    "speaker": ("speaker", "audio-speakers-symbolic"),
    "laptop": ("laptop", "computer-symbolic"),
    "mouse": ("mouse", "input-mouse-symbolic"),
    "keyboard": ("keyboard", "input-keyboard-symbolic"),
    "users": ("group", "system-users-symbolic"),
    "power": ("bolt", "system-shutdown-symbolic"),
    "updates": ("update", "software-update-available-symbolic"),
    "date-time": ("schedule", "preferences-system-time-symbolic"),
    "printers": ("print", "printer-symbolic"),
    "drivers": ("developer_board", "video-display-symbolic"),
    "about": ("info", "help-about-symbolic"),
    "add": ("add", "list-add-symbolic"),
    "copy": ("content_copy", "edit-copy-symbolic"),
    "check": ("check_circle", "emblem-ok-symbolic"),
    "warning": ("warning", "dialog-warning-symbolic"),
    "error": ("error", "dialog-error-symbolic"),
    "info": ("info", "dialog-information-symbolic"),
    "computer": ("computer", "computer-symbolic"),
    "memory": ("memory", "memory-symbolic"),
    "cpu": ("developer_board", "cpu-symbolic"),
    "gpu": ("developer_board", "video-display-symbolic"),
    "kernel": ("terminal", "application-x-executable-symbolic"),
    "session": ("desktop_windows", "preferences-desktop-symbolic"),
    "avatar": ("account_circle", "avatar-default-symbolic"),
    "settings": ("settings", "preferences-system-symbolic"),
    # BlueZ reports these as device icons; map the common ones to Material.
    "audio-headphones": ("headset", "audio-headphones-symbolic"),
    "audio-headset": ("headset", "audio-headset-symbolic"),
    "audio-card": ("speaker", "audio-speakers-symbolic"),
    "input-mouse": ("mouse", "input-mouse-symbolic"),
    "input-keyboard": ("keyboard", "input-keyboard-symbolic"),
    "phone": ("smartphone", "phone-symbolic"),
}


def _candidates(name: str | None, fallback: str | None) -> list[str]:
    if not name:
        return [fallback or FALLBACK]
    alias = ALIASES.get(name)
    if alias is None:
        return [f"{name}-symbolic", name, fallback or FALLBACK]
    material, default_fallback = alias
    return [
        f"{material}-symbolic",
        material,
        material.replace("_", "-"),
        fallback or default_fallback,
    ]


def _theme(display: Gdk.Display) -> Gtk.IconTheme:
    global _registered
    theme = Gtk.IconTheme.get_for_display(display)
    if not _registered:
        try:
            theme.add_search_path(str(_BUNDLED))
        except Exception:  # noqa: BLE001 - the theme is still usable
            pass
        _registered = True
    return theme


def resolve(name: str | None, fallback: str | None = None) -> str:
    display = Gdk.Display.get_default()
    candidates = _candidates(name, fallback)
    if display is not None:
        theme = _theme(display)
        for candidate in candidates:
            if candidate and theme.has_icon(candidate):
                return candidate
    for candidate in candidates:
        if candidate:
            return candidate
    return FALLBACK


def _bundled_file(name: str | None, fallback: str | None = None) -> Path | None:
    alias = ALIASES.get(name or "")
    material = alias[0] if alias is not None else (name or "")
    if not material:
        return None
    for candidate in (
        f"{material}-symbolic.svg",
        f"{material.replace('_', '-')}-symbolic.svg",
    ):
        path = _BUNDLED / candidate
        if path.is_file():
            return path
    return None


def apply(image: Gtk.Image, name: str | None, size: int = 16, fallback: str | None = None) -> None:
    """Point an existing image at a semantic icon.

    Used by list-item factories, which set up the widget once and rebind it as
    the list scrolls instead of building a new image per row.
    """
    display = Gdk.Display.get_default()
    resolved = resolve(name, fallback)
    if display is not None and _theme(display).has_icon(resolved):
        image.set_from_icon_name(resolved)
    else:
        bundled = _bundled_file(name, fallback)
        if bundled is not None:
            image.set_from_file(str(bundled))
        else:
            image.set_from_icon_name(resolved)
    image.set_pixel_size(size)
    image.set_halign(Gtk.Align.CENTER)
    image.set_valign(Gtk.Align.CENTER)
    image.add_css_class("symbolic-icon")


def image(name: str | None, size: int = 16, fallback: str | None = None) -> Gtk.Image:
    icon = Gtk.Image()
    apply(icon, name, size, fallback)
    return icon
