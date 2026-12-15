"""Pictures: window previews from the compositor, app icons, and the avatar.

Previews arrive as raw RGBA bytes and must become a QImage without a copy per
frame beyond the one that owns the buffer. Icons come from the freedesktop icon
theme when their entry names one, and from a file when it names a path. The
small glyphs the panel draws itself (pin, apps, person, log out, power) are SVG
assets compiled into the old panel; they are read from ``assets/`` here.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPainterPath, QPixmap

_ASSETS = Path(__file__).resolve().parent.parent.parent / "assets"

# Icons and glyphs are static; rasterising them per repaint is both slow and
# the source of Qt's "buffer size too big" warnings (a render without a target
# rect asks the SVG for its own idea of a size).
_icon_cache: dict[tuple[str, int], QPixmap] = {}
_asset_cache: dict[tuple[str, int], QPixmap] = {}
_avatar_cache: tuple[object, QPixmap] | None = None


def rgba_image(width: int, height: int, pixels: bytes) -> QImage:
    """A window preview as an image the painter can draw.

    The bytes are RGBA, must stay RGBA, and QImage would otherwise share a
    buffer the socket is about to reuse.
    """
    image = QImage(pixels, width, height, width * 4, QImage.Format.Format_RGBA8888)
    return image.copy()


def icon_pixmap(icon: str, size: int) -> QPixmap:
    """An app icon at `size`, from a file path or the icon theme."""
    key = (icon, size)
    cached = _icon_cache.get(key)
    if cached is not None:
        return cached
    pixmap = _icon_uncached(icon, size)
    _icon_cache[key] = pixmap
    return pixmap


def _pixmap_dirs() -> list[Path]:
    """The directories freedesktop apps commonly leave unthemed icons in."""
    dirs: list[Path] = []
    home = os.environ.get("XDG_DATA_HOME")
    dirs.append((Path(home) if home else Path.home() / ".local" / "share") / "pixmaps")
    data_dirs = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    for entry in data_dirs.split(":"):
        if entry:
            dirs.append(Path(entry) / "pixmaps")
    return dirs


def _from_pixmap_dir(name: str, size: int) -> QPixmap | None:
    """An icon stored as a plain file rather than installed in a theme.

    Alacritty is the common case: its desktop entry says ``Icon=Alacritty`` and
    it ships ``/usr/share/pixmaps/Alacritty.svg``, which Qt's theme lookup does
    not see. Falling back here is the difference between its real icon and a
    generic missing-icon mark.
    """
    if not name or "/" in name:
        return None
    for candidate in dict.fromkeys((name, name.lower())):
        for directory in _pixmap_dirs():
            for suffix in (".svg", ".png", ".xpm", ".jpg", ".jpeg", ".webp"):
                path = directory / f"{candidate}{suffix}"
                if not path.is_file():
                    continue
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    return _scaled(pixmap, size)
    return None


def _icon_uncached(icon: str, size: int) -> QPixmap:
    if icon:
        candidate = Path(icon)
        if candidate.is_absolute() and candidate.is_file():
            pixmap = QPixmap(str(candidate))
            if not pixmap.isNull():
                return _scaled(pixmap, size)
        theme = QIcon.fromTheme(icon)
        if not theme.isNull():
            return _scaled(theme.pixmap(size, size), size)
        from_file = _from_pixmap_dir(icon, size)
        if from_file is not None:
            return from_file
        # Reverse-DNS ids are common: org.gnome.Nautilus may install an icon
        # called nautilus.
        if "." in icon:
            short = icon.rsplit(".", 1)[-1]
            theme = QIcon.fromTheme(short)
            if not theme.isNull():
                return _scaled(theme.pixmap(size, size), size)
            from_file = _from_pixmap_dir(short, size)
            if from_file is not None:
                return from_file
    # The freedesktop missing-icon mark, not the launcher's own grid: an app
    # with no icon should look unknown, not like another applications menu.
    fallback = QIcon.fromTheme("image-missing")
    if not fallback.isNull():
        return _scaled(fallback.pixmap(size, size), size)
    return _placeholder(size)


def _scaled(pixmap: QPixmap, size: int) -> QPixmap:
    if pixmap.isNull():
        return pixmap
    return pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _placeholder(size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(Qt.GlobalColor.gray)
    margin = size * 0.2
    painter.drawRect(QRectF(margin, margin, size - 2 * margin, size - 2 * margin))
    painter.end()
    return pixmap


def status_pixmap(
    size: int = 18,
    battery: bool = True,
    wifi: str = "wifi.svg",
    volume: str = "volume.svg",
) -> QPixmap:
    """The status icons in one row for the bar's quick-settings button.

    A glyph whose hardware is missing is passed as `None` and left out: the
    bar does not advertise a radio the machine does not have.
    """
    key = ("status", size, battery, wifi, volume)
    cached = _asset_cache.get(key)
    if cached is not None:
        return cached
    names = tuple(
        name
        for name in (wifi, volume, "battery.svg" if battery else None)
        if name is not None
    )
    # A little air between glyphs keeps them from reading as one smeared blob
    # at bar size.
    spacing = max(3, size // 6)
    # No hardware at all still leaves a strip the width of one glyph, so the
    # button keeps its shape and stays a target.
    width = (
        size
        if not names
        else size * len(names) + spacing * (len(names) - 1)
    )
    result = QPixmap(width, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    for index, name in enumerate(names):
        painter.drawPixmap(index * (size + spacing), 0, asset_pixmap(name, size))
    painter.end()
    _asset_cache[key] = result
    return result


def asset_pixmap(name: str, size: int) -> QPixmap:
    """One of the panel's own glyphs, at `size`."""
    key = (name, size)
    cached = _asset_cache.get(key)
    if cached is not None:
        return cached
    path = _ASSETS / name
    if path.suffix == ".svg" and path.is_file():
        from PySide6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(str(path))
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # The target rect is the whole fix for "requested buffer size is too
        # big": without it the renderer draws at the document's own size.
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
    elif path.is_file():
        pixmap = _scaled(QPixmap(str(path)), size)
    else:
        pixmap = _placeholder(size)
    _asset_cache[key] = pixmap
    return pixmap


def avatar_pixmap(size: int = 24) -> QPixmap:
    """The user's face, cropped to a circle; a stand-in when there is none."""
    global _avatar_cache
    path = _face_path()
    try:
        stamp = path.stat().st_mtime_ns if path is not None else 0
    except OSError:
        stamp = 0
    key = (str(path), stamp, size)
    if _avatar_cache is not None and _avatar_cache[0] == key:
        return _avatar_cache[1]
    if path is not None:
        image = QImage(str(path))
        if not image.isNull():
            pixmap = _circle(_cover(image, size), size)
            _avatar_cache = (key, pixmap)
            return pixmap
    pixmap = _circle(asset_pixmap("person.svg", size), size)
    _avatar_cache = (key, pixmap)
    return pixmap


def _face_path() -> Path | None:
    base = os.environ.get("XDG_CONFIG_HOME")
    config = Path(base) if base else Path.home() / ".config"
    data = os.environ.get("XDG_DATA_HOME")
    share = Path(data) if data else Path.home() / ".local" / "share"
    for name in ("face.png", "face.jpg", "face.jpeg", "face.webp"):
        candidate = config / "oxide-desktop" / name
        if candidate.is_file():
            return candidate
    home = Path.home() / ".face"
    if home.is_file():
        return home
    accounts = share / "accounts" / "user" / "face"
    if accounts.is_file():
        return accounts
    return None


def _cover(image: QImage, size: int) -> QPixmap:
    """Centre-crop to a square, then scale: a face is not squeezed to fit."""
    side = min(image.width(), image.height())
    x = (image.width() - side) // 2
    y = (image.height() - side) // 2
    square = image.copy(x, y, side, side)
    scaled = square.scaled(
        size,
        size,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return QPixmap.fromImage(scaled)


def _circle(pixmap: QPixmap, size: int) -> QPixmap:
    result = QPixmap(size, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addEllipse(0, 0, size, size)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return result
