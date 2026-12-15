"""The system tray: a reorderable row with a Windows-style overflow.

Tray items arrive from the compositor as ``tray`` frames. Their order, and
which of them are hidden in the overflow, are remembered in panel.conf. Drag
an icon onto the chevron to hide it; drag one out of the overflow popup to put
it back on the bar.
"""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt
from PySide6.QtGui import QDrag, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import images
from .protocol import TrayItem
from .surfaces import ShieldedSurface

TRAY_SIZE = 26
DRAG_THRESHOLD = 12
MENU_GAP = 6


# Cached per (icon, size): a tray row rebuilds on every overflow open, and an
# uncached decode of each hidden icon was most of that open's cost.
_PIXMAP_CACHE: dict[tuple[str, int], QPixmap] = {}


def tray_pixmap(icon: str, size: int = TRAY_SIZE) -> QPixmap:
    """Load an SNI icon by path or by theme name, decoded once."""
    key = (icon, size)
    cached = _PIXMAP_CACHE.get(key)
    if cached is not None:
        return cached
    if icon.startswith("/"):
        pixmap = QPixmap(icon)
    else:
        pixmap = QIcon.fromTheme(icon).pixmap(size, size)
    if pixmap.isNull():
        pixmap = images.asset_pixmap("apps.svg", size)
    if pixmap.width() != size or pixmap.height() != size:
        pixmap = pixmap.scaled(
            size, size, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    _PIXMAP_CACHE[key] = pixmap
    return pixmap


class TrayGlyph(QWidget):
    """One tray icon, draggable and clickable."""

    def __init__(self, item: TrayItem, row: "TrayRow") -> None:
        super().__init__(row)
        self.setObjectName("TrayGlyph")
        self.item = item
        self.row = row
        self.setFixedSize(TRAY_SIZE + 4, TRAY_SIZE + 4)
        self.setToolTip(item.title or item.id)
        self.setPixmap(tray_pixmap(item.icon))
        self._press: QPoint | None = None

    def setPixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        painter = QPainter(self)
        painter.drawPixmap(
            (self.width() - self._pixmap.width()) // 2,
            (self.height() - self._pixmap.height()) // 2,
            self._pixmap,
        )
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._press is None:
            return
        distance = (event.position().toPoint() - self._press).manhattanLength()
        if distance < DRAG_THRESHOLD:
            return
        self._press = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setText(self.item.id)
        drag.setMimeData(mime)
        drag.setPixmap(self._pixmap)
        drag.exec(Qt.DropAction.MoveAction)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._press is not None and event.button() == Qt.MouseButton.LeftButton:
            self.row.activate(self.item.id)
        self._press = None
        event.accept()


class TrayOverflowRow(QWidget):
    """A row in the popup; dropping on it restores an icon to the bar."""

    def __init__(self, item: TrayItem, unhide) -> None:
        super().__init__()
        self.item = item
        self.unhide = unhide
        self.setAcceptDrops(True)
        self.setObjectName("TrayOverflowRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(tray_pixmap(item.icon, 18))
        layout.addWidget(icon)
        label = QLabel(item.title or item.id)
        label.setObjectName("TrayOverflowLabel")
        layout.addWidget(label, 1)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        identifier = event.mimeData().text()
        if identifier:
            self.unhide(identifier)
        event.acceptProposedAction()


class TrayOverflow(ShieldedSurface):
    """The expandable list of hidden tray icons."""

    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("TrayOverflow")
        self.set_content(self.plate)
        self.rows = QVBoxLayout(self.plate)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self.on_unhide = None
        self._anchor: QWidget | None = None
        self._items: list[TrayItem] = []

    def open_for(self, anchor: QWidget, items: list[TrayItem]) -> None:
        self._anchor = anchor
        self._items = list(items)
        while self.rows.count():
            item = self.rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for tray in items:
            self.rows.addWidget(TrayOverflowRow(tray, self._unhide))
        self.plate.adjustSize()
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        global_pos = anchor.mapToGlobal(QPoint(0, 0))
        x = max(8, min(global_pos.x() - self.plate.width() + anchor.width(),
                       window.width() - self.plate.width() - 8))
        if self.panel.panel_position == "bottom":
            y = bar.top() - self.plate.height() - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.place(QPoint(x, y))
        super().open_at()

    def reposition(self) -> None:
        if self.is_open() and self._anchor is not None:
            self.open_for(self._anchor, self._items)

    def _unhide(self, identifier: str) -> None:
        if self.on_unhide is not None:
            self.on_unhide(identifier)

    def dismissed(self) -> None:
        self.close_surface()


class TrayRow(QWidget):
    """The tray on the bar: visible icons, then the overflow arrow."""

    def __init__(self, panel, parent=None) -> None:
        super().__init__(parent)
        self.panel = panel
        self.setObjectName("TrayRow")
        self.setAcceptDrops(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.row = layout
        self.glyphs: list[TrayGlyph] = []
        self.items: list[TrayItem] = []
        self.arrow = QPushButton(self)
        self.arrow.setObjectName("TrayArrow")
        self.arrow.setIcon(images.asset_pixmap("chevron-down.svg", 14))
        self.arrow.setIconSize(QSize(14, 14))
        self.arrow.setFixedSize(TRAY_SIZE, TRAY_SIZE)
        self.arrow.setToolTip("Show hidden tray icons")
        self.arrow.clicked.connect(self._toggle_overflow)
        # The arrow is the last slot; glyphs are inserted before it.
        layout.addWidget(self.arrow)
        self._overflow: TrayOverflow | None = None

    @property
    def overflow(self) -> TrayOverflow:
        if self._overflow is None:
            self._overflow = TrayOverflow(
                self.panel, getattr(self.panel, "driver", None), self.panel
            )
        return self._overflow

    def set_items(self, trays: list[TrayItem]) -> None:
        layout_conf = getattr(self.panel, "layout_conf", None)
        if layout_conf is not None:
            ids = layout_conf.arrange_tray([item.id for item in trays])
            by_id = {item.id: item for item in trays}
            self.items = [by_id[identifier] for identifier in ids if identifier in by_id]
        else:
            self.items = list(trays)
        self.rebuild()

    def rebuild(self) -> None:
        for glyph in self.glyphs:
            glyph.setParent(None)
            glyph.deleteLater()
        self.glyphs.clear()
        hidden = getattr(self.panel.layout_conf, "tray_hidden", set()) if hasattr(self.panel, "layout_conf") else set()
        for item in self.items:
            if item.id in hidden:
                continue
            glyph = TrayGlyph(item, self)
            self.glyphs.append(glyph)
            self.row.insertWidget(self.row.count() - 1, glyph)
        self.arrow.setVisible(bool(hidden) or bool(self.items))

    def activate(self, identifier: str) -> None:
        channel = getattr(self.panel, "channel", None)
        if channel is not None:
            channel.send(f"tray-activate\t{identifier}")

    def _toggle_overflow(self) -> None:
        if self.overflow.isVisible():
            self.overflow.close_surface()
            return
        hidden = [
            item for item in self.items
            if item.id in getattr(self.panel.layout_conf, "tray_hidden", set())
        ]
        if not hidden:
            return
        self.overflow.on_unhide = self.unhide
        self.overflow.open_for(self.arrow, hidden)

    def unhide(self, identifier: str) -> None:
        hidden = set(getattr(self.panel.layout_conf, "tray_hidden", set()))
        hidden.discard(identifier)
        self.panel.layout_conf.set_tray_hidden(hidden)
        self.rebuild()
        self.overflow.close_surface()

    def _drop_index(self, x: float, order: list[str]) -> int:
        """Where in ``order`` an icon dropped at ``x`` belongs.

        ``order`` holds every item, hidden ones included, while only visible
        ones have a glyph, so a glyph is mapped back to its item instead of
        using its position in the row.
        """
        index = 0
        for glyph in self.glyphs:
            identifier = glyph.item.id
            if identifier not in order:
                continue  # the icon being dragged: it left the order already
            position = order.index(identifier)
            geometry = glyph.geometry()
            if x <= geometry.center().x():
                return position
            index = position + 1
        return index

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.mimeData().hasText():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        identifier = event.mimeData().text()
        if not identifier or not hasattr(self.panel, "layout_conf"):
            return
        hidden = set(self.panel.layout_conf.tray_hidden)
        x = event.position().x()
        if self.arrow.geometry().left() <= x <= self.arrow.geometry().right():
            hidden.add(identifier)
        else:
            hidden.discard(identifier)
            order = [item.id for item in self.items]
            if identifier in order:
                order.remove(identifier)
            order.insert(self._drop_index(x, order), identifier)
            self.panel.layout_conf.set_tray_order(order)
        self.panel.layout_conf.set_tray_hidden(hidden)
        self.rebuild()
        event.acceptProposedAction()
