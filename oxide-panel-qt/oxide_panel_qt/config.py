"""Where the panel's own settings live.

Two files, both under ``$XDG_CONFIG_HOME/oxide-desktop`` (or the home config
directory):

* ``settings.conf`` belongs to the compositor and the settings app. The panel
  only reads two keys from it: which edge the bar is on, and the accent colour.
* ``panel.conf`` belongs to the panel: the remembered order of the bar and the
  apps that were pinned to it. It is written back on every reorder and pin, so
  a session's layout survives without the compositor knowing anything about it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PANEL_HEIGHT = 40

# Last parse of each settings file, keyed by path: (mtime_ns, size) plus the
# values. `read_values` is called on a timer by the clock, so it must not hit
# the disk when nothing has changed.
_values_cache: dict[Path, tuple[tuple[int, int] | None, dict[str, str]]] = {}

# The same accent the compositor falls back to when the desktop has none.
DEFAULT_ACCENT = "#d8d8d8"


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "oxide-desktop"


def settings_path() -> Path:
    return config_dir() / "settings.conf"


def panel_conf_path() -> Path:
    return config_dir() / "panel.conf"


def read_values(path: Path) -> dict[str, str]:
    """A settings file as key/value pairs; broken lines are skipped.

    The parse is cached until the file changes on disk: the clock checks its
    format every second, and that must not mean a read every second.
    """
    try:
        stat = path.stat()
        stamp: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = None
    cached = _values_cache.get(path)
    if cached is not None and cached[0] == stamp:
        return dict(cached[1])
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator:
            values[key.strip()] = value.strip()
    _values_cache[path] = (stamp, values)
    return dict(values)


def panel_position() -> str:
    """``"top"`` or ``"bottom"`` — where the bar and its menus hang."""
    value = read_values(settings_path()).get("panel-position", "top").lower()
    return "bottom" if value == "bottom" else "top"


def clock_format() -> tuple[bool, bool]:
    """``(24-hour, show seconds)`` from the settings app.

    Defaults are a 12-hour clock with no seconds, the way the panel reads in
    a locale that has never configured either key.
    """
    values = read_values(settings_path())

    def enabled(key: str) -> bool:
        return values.get(key, "").strip().lower() in ("true", "1", "yes", "on")

    return enabled("clock-24h"), enabled("clock-seconds")


def accent_hex() -> str:
    value = read_values(settings_path()).get("accent", "")
    if parse_hex(value) is not None:
        return value if value.startswith("#") else f"#{value}"
    # The settings file may not have an accent yet; the session's portal is
    # what the old panel read next, before its own neutral fallback.
    portal = portal_accent()
    if portal is not None and parse_hex(portal) is not None:
        return portal
    return DEFAULT_ACCENT


def parse_hex(value: str) -> tuple[int, int, int] | None:
    text = value.strip().lstrip("#")
    if len(text) != 6:
        return None
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError:
        return None


def portal_accent() -> str | None:
    """The desktop's accent from the settings portal, when the file has none.

    Through Gio, like the compositor and the settings app; a machine without the
    portal simply has no answer here.
    """
    try:
        from gi.repository import Gio, GLib
    except Exception:  # noqa: BLE001 - no PyGObject is no portal
        return None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Settings",
            "ReadOne",
            GLib.Variant("(ss)", ("org.freedesktop.appearance", "accent-color")),
            GLib.VariantType.new("(v)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        inner = reply.unpack()[0]
        red, green, blue = (max(0.0, min(1.0, c)) for c in inner)
        return f"#{round(red * 255):02x}{round(green * 255):02x}{round(blue * 255):02x}"
    except Exception:  # noqa: BLE001 - a missing portal is not an error here
        return None


def _encode(value: str) -> str:
    out: list[str] = []
    for char in value:
        if char.isascii() and (char.isalnum() or char in "._-"):
            out.append(char)
        else:
            for byte in char.encode("utf-8"):
                out.append(f"%{byte:02X}")
    return "".join(out)


def _decode(value: str) -> str:
    out = bytearray()
    index = 0
    while index < len(value):
        char = value[index]
        if char == "%":
            pair = value[index + 1 : index + 3]
            if len(pair) != 2:
                raise ValueError("short escape")
            out.append(int(pair, 16))
            index += 3
        else:
            out.extend(char.encode("utf-8"))
            index += 1
    return out.decode("utf-8")


@dataclass
class Layout:
    """The bar's remembered order and its pinned apps."""

    order: list[str] = field(default_factory=list)
    pinned: set[str] = field(default_factory=set)
    tray_order: list[str] = field(default_factory=list)
    tray_hidden: set[str] = field(default_factory=set)
    path: Path = field(default_factory=panel_conf_path)

    @classmethod
    def load(cls, path: Path | None = None) -> "Layout":
        layout = cls(path=path or panel_conf_path())
        try:
            text = layout.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return layout
        seen: set[str] = set()
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            verb, _, rest = line.partition(" ")
            try:
                value = _decode(rest.strip())
            except ValueError:
                continue
            if not value:
                continue
            if verb == "order":
                if value not in seen:
                    seen.add(value)
                    layout.order.append(value)
            elif verb == "pin":
                layout.pinned.add(value)
            elif verb == "tray-order":
                if value not in seen:
                    seen.add(value)
                    layout.tray_order.append(value)
            elif verb == "tray-hidden":
                layout.tray_hidden.add(value)
        return layout

    def save(self) -> None:
        lines = ["# Written by the panel. Safe to edit."]
        lines.extend(f"order {_encode(app)}" for app in self.order)
        lines.extend(f"pin {_encode(app)}" for app in sorted(self.pinned))
        lines.extend(f"tray-order {_encode(item)}" for item in self.tray_order)
        lines.extend(f"tray-hidden {_encode(item)}" for item in sorted(self.tray_hidden))
        text = "\n".join(lines) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".new")
            temporary.write_text(text, encoding="utf-8")
            temporary.replace(self.path)
        except OSError:
            pass

    def remember(self, app_id: str) -> None:
        """Put a newly seen app at the end of the order, and keep it there."""
        if app_id.startswith("#") or app_id in self.order:
            return
        self.order.append(app_id)
        self.save()

    def arrange(self, app_ids: list[str]) -> list[str]:
        """The bar's order: remembered apps first, new ones after.

        Apps that are no longer installed stay in the file — a package that is
        reinstalled belongs where the person put it.
        """
        known = [app for app in self.order if app in app_ids]
        # Newly seen apps keep the snapshot's order until the user moves them.
        # Sorting them here made the first frame after a launch alphabetical
        # instead of the order the old panel showed.
        fresh = [app for app in app_ids if app not in self.order]
        # A `#id` key belongs to one window in this session only; panel ids
        # start again at one in the next run, so writing them down would hand
        # an unrelated window this session's place.
        remembered = [app for app in fresh if not app.startswith("#")]
        if remembered:
            self.order.extend(remembered)
            self.save()
        return known + fresh

    def set_order(self, app_ids: list[str]) -> None:
        self.order = [app for app in app_ids if not app.startswith("#")]
        self.save()

    def arrange_tray(self, ids: list[str]) -> list[str]:
        """Remembered tray order first, newly seen items after."""
        known = [item for item in self.tray_order if item in ids]
        fresh = [item for item in ids if item not in self.tray_order]
        if fresh:
            self.tray_order.extend(fresh)
            self.save()
        return known + fresh

    def set_tray_order(self, order: list[str]) -> None:
        self.tray_order = list(order)
        self.save()

    def set_tray_hidden(self, hidden: set[str]) -> None:
        self.tray_hidden = set(hidden)
        self.save()

    def is_pinned(self, app_id: str) -> bool:
        return app_id in self.pinned

    def toggle_pin(self, app_id: str) -> None:
        if app_id in self.pinned:
            self.pinned.discard(app_id)
        else:
            self.pinned.add(app_id)
        self.save()

    def pinned_without_windows(self, running: list[str]) -> list[str]:
        """Pinned apps that are not open, in the order they have on the bar."""
        missing = [app for app in self.pinned if app not in running]
        ordered = [app for app in self.order if app in missing]
        rest = sorted(app for app in missing if app not in self.order)
        return ordered + rest
