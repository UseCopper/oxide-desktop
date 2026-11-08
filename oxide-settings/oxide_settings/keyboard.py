"""Keyboard layouts: the list the system knows, and the one in use.

The running compositor owns the keymap, so the change is asked for over
`org.oxide.Desktop`; the desktop applies it to the seat and writes the layout
to its settings file. A machine with no session falls back to writing the file,
which is what the next session will start with.
"""

from __future__ import annotations

import subprocess

from . import oxide

COMMON = [
    "us",
    "gb",
    "de",
    "fr",
    "es",
    "it",
    "pt",
    "nl",
    "se",
    "no",
    "dk",
    "fi",
    "pl",
    "cz",
    "ru",
    "ua",
    "tr",
    "gr",
    "il",
    "jp",
    "kr",
    "cn",
    "tw",
    "br",
    "ca",
    "ch",
    "at",
    "be",
    "ie",
    "in",
    "au",
    "nz",
]

NAMES = {
    "us": "English (US)",
    "gb": "English (UK)",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "se": "Swedish",
    "no": "Norwegian",
    "dk": "Danish",
    "fi": "Finnish",
    "pl": "Polish",
    "cz": "Czech",
    "ru": "Russian",
    "ua": "Ukrainian",
    "tr": "Turkish",
    "gr": "Greek",
    "il": "Hebrew",
    "jp": "Japanese",
    "kr": "Korean",
    "cn": "Chinese",
    "tw": "Chinese (Taiwan)",
    "br": "Portuguese (Brazil)",
    "ca": "English (Canada)",
    "ch": "Swiss",
    "at": "German (Austria)",
    "be": "Belgian",
    "ie": "Irish",
    "in": "Indian",
    "au": "English (Australia)",
    "nz": "English (New Zealand)",
}


def layouts() -> list[str]:
    try:
        result = subprocess.run(
            ["localectl", "list-x11-keymap-layouts"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return list(COMMON)
    found = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return found or list(COMMON)


def label(layout: str) -> str:
    return NAMES.get(layout, layout)


def current() -> str:
    saved = oxide.read_settings().get("keyboard-layout")
    if saved:
        return saved.strip()
    try:
        result = subprocess.run(
            ["localectl", "status"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return "us"
    for line in result.stdout.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() == "X11 Layout":
            return value.strip() or "us"
    return "us"


def set_layout(layout: str) -> None:
    layout = layout.strip()
    if not layout:
        raise ValueError("Choose a layout.")
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except (ImportError, ValueError):
        oxide.write_setting("keyboard-layout", layout)
        return

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.oxide.Desktop",
            "/org/oxide/Desktop",
            "org.oxide.Desktop",
            "ChangeKeyboardLayout",
            GLib.Variant("(s)", (layout,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            3000,
            None,
        )
        accepted = reply.unpack()[0]
        if not accepted:
            raise RuntimeError("The desktop rejected that layout.")
    except Exception:
        # No session to ask: keep the choice for the next one.
        oxide.write_setting("keyboard-layout", layout)
