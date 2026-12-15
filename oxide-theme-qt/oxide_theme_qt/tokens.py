"""Design tokens for the Oxide Desktop Qt theme.

The names are the MeJ UI Style's: accent, surfaces, lines, status colours, and
the text and background. The reference values are the style's dark defaults;
the accent is the session's own and everything accent-derived is computed from
it (tint, hover, on-accent).

Qt has no CSS custom properties, so tokens are plain Python and are rendered
into QSS strings (`Tokens.css()`) and QColor (`Tokens.qcolor()`) as needed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DEFAULT_ACCENT = "#d8d8d8"
DEFAULT_BG = "#1c1c1c"
DEFAULT_FONT = '"Cantarell", "Inter", "Noto Sans", sans-serif'

# Reference status colours (dark defaults). The style uses them on labels and
# badges only, never on resting borders.
DANGER = "#ff8a80"
SUCCESS = "#8fd694"
WARNING = "#ffd166"
INFO = "#8ab4f8"

_HEX = re.compile(r"^#?(?P<hex>[0-9a-fA-F]{6})$")

Color = tuple[int, int, int, int]  # r, g, b, alpha (0..255)


def parse_hex(value: str | None, fallback: str = DEFAULT_ACCENT) -> tuple[int, int, int]:
    """A `#rrggbb` (or `rrggbb`) string as (r, g, b), or `fallback`."""
    match = _HEX.match((value or "").strip())
    if not match:
        match = _HEX.match(fallback)
        assert match is not None
    text = match.group("hex")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _alpha(alpha: float) -> int:
    return max(0, min(255, round(alpha * 255)))


def _css(color: Color) -> str:
    r, g, b, a = color
    if a >= 255:
        return _hex((r, g, b))
    return f"rgba({r}, {g}, {b}, {a})"


def _rgba(rgb: tuple[int, int, int], alpha: float) -> Color:
    return (rgb[0], rgb[1], rgb[2], _alpha(alpha))


def _mix(c1: Color, c2: Color, weight: float) -> Color:
    """CSS `color-mix(in srgb, c1 weight, c2 (1 - weight))`, premultiplied."""
    weight = max(0.0, min(1.0, weight))
    a1 = c1[3] / 255.0
    a2 = c2[3] / 255.0
    alpha = a1 * weight + a2 * (1.0 - weight)
    if alpha <= 0.0:
        return (0, 0, 0, 0)
    r = (c1[0] * a1 * weight + c2[0] * a2 * (1.0 - weight)) / alpha
    g = (c1[1] * a1 * weight + c2[1] * a2 * (1.0 - weight)) / alpha
    b = (c1[2] * a1 * weight + c2[2] * a2 * (1.0 - weight)) / alpha
    return (round(r), round(g), round(b), _alpha(alpha))


def _composite(fg: Color, bg: tuple[int, int, int]) -> tuple[int, int, int]:
    """`fg` drawn over an opaque `bg`, as an opaque colour."""
    alpha = fg[3] / 255.0
    return (
        round(fg[0] * alpha + bg[0] * (1.0 - alpha)),
        round(fg[1] * alpha + bg[1] * (1.0 - alpha)),
        round(fg[2] * alpha + bg[2] * (1.0 - alpha)),
    )


def _fade(color: Color, factor: float = 0.5) -> Color:
    return (color[0], color[1], color[2], _alpha((color[3] / 255.0) * factor))


def _foreground(rgb: tuple[int, int, int]) -> str:
    """Black or white, whichever reads on `rgb`."""
    luminance = (
        0.2126 * (rgb[0] / 255.0) ** 2.2
        + 0.7152 * (rgb[1] / 255.0) ** 2.2
        + 0.0722 * (rgb[2] / 255.0) ** 2.2
    )
    return "#000000" if luminance > 0.35 else "#ffffff"


@dataclass(frozen=True)
class Tokens:
    """One resolved palette. Build with `Tokens.dark(accent)`."""

    colors: dict[str, Color] = field(default_factory=dict)
    # Artwork colours rendered into the generated SVG assets.
    font_family: str = DEFAULT_FONT
    font_size_pt: float = 10.0

    @classmethod
    def dark(cls, accent: str = DEFAULT_ACCENT, bg: str = DEFAULT_BG) -> "Tokens":
        accent_rgb = parse_hex(accent, DEFAULT_ACCENT)
        bg_rgb = parse_hex(bg, DEFAULT_BG)
        accent_color: Color = (*accent_rgb, 255)
        bg_color: Color = (*bg_rgb, 255)
        text_rgb = (232, 232, 232)

        surface: Color = (6, 7, 10, _alpha(0.35))
        surface_2: Color = (255, 255, 255, _alpha(0.06))
        glass: Color = (6, 7, 10, _alpha(0.5))
        glass_strong: Color = (6, 7, 10, _alpha(0.68))
        line: Color = (255, 255, 255, _alpha(0.14))
        line_hover: Color = (255, 255, 255, _alpha(0.45))
        overlay: Color = (0, 0, 0, _alpha(0.4))
        text: Color = (text_rgb[0], text_rgb[1], text_rgb[2], 255)
        text_muted: Color = (text_rgb[0], text_rgb[1], text_rgb[2], _alpha(0.6))

        danger_rgb = parse_hex(DANGER, DANGER)
        danger_color: Color = (*danger_rgb, 255)
        white: Color = (255, 255, 255, 255)

        accent_tint = _mix(accent_color, surface_2, 0.38)
        accent_hover = _mix(accent_color, white, 0.65)
        glass_opaque = _composite(glass, bg_rgb)
        glass_strong_opaque = _composite(glass_strong, bg_rgb)
        surface_opaque = _composite(surface, bg_rgb)

        colors: dict[str, Color] = {
            "accent": accent_color,
            "on_accent": (*parse_hex(_foreground(accent_rgb)), 255),
            "accent_tint": accent_tint,
            "accent_hover": accent_hover,
            "bg": bg_color,
            "surface": surface,
            "surface_2": surface_2,
            "surface_opaque": (*surface_opaque, 255),
            "glass": glass,
            "glass_strong": glass_strong,
            "glass_opaque": (*glass_opaque, 255),
            "glass_strong_opaque": (*glass_strong_opaque, 255),
            "line": line,
            "line_hover": line_hover,
            "overlay": overlay,
            "text": text,
            "text_muted": text_muted,
            "danger": danger_color,
            "danger_hover": _mix(danger_color, white, 0.65),
            "success": (*parse_hex(SUCCESS, SUCCESS), 255),
            "warning": (*parse_hex(WARNING, WARNING), 255),
            "info": (*parse_hex(INFO, INFO), 255),
        }

        # Disabled is half opacity on every control: the same tokens, faded.
        for name in ("text", "accent", "danger", "line", "surface"):
            colors[f"{name}_disabled"] = _fade(colors[name])
        colors["surface_2_disabled"] = _fade(colors["surface_2"])
        colors["accent_tint_disabled"] = _fade(accent_tint)

        # Badge tints: a status colour at 14% on its own.
        for name in ("danger", "success", "warning", "info"):
            colors[f"{name}_tint"] = _fade(colors[name], 0.14)

        return cls(colors=colors)

    # ------------------------------------------------------------- output

    def css(self, name: str) -> str:
        """A token as a QSS colour string (`#rrggbb` or `rgba(r, g, b, a)`)."""
        try:
            return _css(self.colors[name])
        except KeyError as error:
            raise KeyError(f"unknown theme token: {name!r}") from error

    def table(self) -> dict[str, str]:
        """Every token as QSS strings, plus the font settings."""
        values = {name: self.css(name) for name in self.colors}
        values["font_family"] = self.font_family
        values["font_size"] = f"{self.font_size_pt:g}"
        return values

    def qcolor(self, name: str, alpha: float | None = None):
        """A token as a `QColor` (for custom-painted widgets)."""
        from PySide6.QtGui import QColor

        r, g, b, a = self.colors[name]
        if alpha is not None:
            a = _alpha(alpha)
        return QColor(r, g, b, a)

    def rgba(self, name: str, alpha: float) -> str:
        """A token at a different opacity, as QSS."""
        r, g, b, _ = self.colors[name]
        return _css((r, g, b, _alpha(alpha)))
