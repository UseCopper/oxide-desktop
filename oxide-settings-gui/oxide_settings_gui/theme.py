"""The application's stylesheet and the session accent.

The desktop owns the accent. GTK does not know about it, so the application
defines the colours the stylesheet names and reloads the sheet whenever the
compositor reports a change. Everything accent-shaped -- selection, switches,
suggested buttons, focus rings -- follows from those definitions.
"""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk

DEFAULT_ACCENT = "#d8d8d8"


def _channels(value: str) -> tuple[int, int, int] | None:
    rgba = Gdk.RGBA()
    if not isinstance(value, str) or not rgba.parse(value):
        return None

    def channel(component: float) -> int:
        return round(max(0.0, min(1.0, component)) * 255)

    return channel(rgba.red), channel(rgba.green), channel(rgba.blue)


def _linear(component: int) -> float:
    value = component / 255.0
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def accent_css(value: str) -> str:
    """The named colours the base sheet refers to, for one accent."""
    channels = _channels(value) or _channels(DEFAULT_ACCENT)
    assert channels is not None
    red, green, blue = channels

    # Black or white on the accent, whichever has the greater contrast.
    luminance = (
        0.2126 * _linear(red) + 0.7152 * _linear(green) + 0.0722 * _linear(blue)
    )
    white = 1.05 / (luminance + 0.05)
    black = (luminance + 0.05) / 0.05
    foreground = "#000000" if black >= white else "#ffffff"

    colour = f"#{red:02x}{green:02x}{blue:02x}"
    return (
        f"@define-color accent_bg_color {colour};\n"
        f"@define-color accent_color {colour};\n"
        f"@define-color accent_fg_color {foreground};\n"
        f"@define-color accent_soft_color alpha({colour}, 0.22);\n"
        f"@define-color accent_faint_color alpha({colour}, 0.10);\n"
    )


class Theme:
    """One provider holding the accent definitions and the base stylesheet."""

    def __init__(self) -> None:
        self._provider = Gtk.CssProvider()
        self._base = ""
        try:
            self._base = Path(__file__).with_name("style.css").read_text(
                encoding="utf-8"
            )
        except OSError:
            pass

        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                self._provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        self.apply(DEFAULT_ACCENT)

    def apply(self, value: str) -> None:
        sheet = accent_css(value) + self._base
        try:
            self._provider.load_from_data(sheet, -1)
        except TypeError:
            self._provider.load_from_data(sheet.encode("utf-8"))
