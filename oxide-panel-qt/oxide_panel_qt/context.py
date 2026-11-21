"""The menu a right click on a square opens.

Something to do with the app, not a chooser between its windows: quitting (one
window or all of them), pinning it to the bar, and starting another instance.
The rows are real buttons so the keyboard can reach them; the plate is measured
from them before it is shown, which is also what lets it sit under the square
without a frame of the wrong size.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFrame, QPushButton, QVBoxLayout

from . import images
from .surfaces import ShieldedSurface

MENU_GAP = 6
ICON_SIZE = 18


class ContextMenu(ShieldedSurface):
    def __init__(self, panel, parent=None) -> None:
        super().__init__(panel, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("ContextMenu")
        self.set_content(self.plate)
        self.rows = QVBoxLayout(self.plate)
        self.rows.setContentsMargins(5, 5, 5, 5)
        self.rows.setSpacing(2)
        self._square = None

    # ------------------------------------------------------------- lifecycle

    def open_for(self, square, at: QPoint) -> None:
        if self.is_open():
            self.close_now()
        self._square = square
        self._fill(square)
        self.plate.adjustSize()
        width = self.plate.sizeHint().width()
        height = self.plate.sizeHint().height()
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        x = at.x() - width // 2
        x = max(8, min(x, window.width() - width - 8))
        if self.panel.panel_position == "bottom":
            y = bar.top() - height - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.plate.resize(width, height)
        self.place(QPoint(x, y))
        self.open_at()

    def close_now(self) -> None:
        self.hide()
        self._effect.setOpacity(1.0)
        self.panel.update_mask()

    def dismissed(self) -> None:
        self.panel.close_context()

    # ----------------------------------------------------------------- rows

    def _fill(self, square) -> None:
        while self.rows.count():
            item = self.rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for action, label, icon, asset in self.panel.bar.context_rows(square):
            button = QPushButton(self.plate)
            button.setObjectName("ContextRow")
            button.setFlat(True)
            button.setCursor(Qt.CursorShape.ArrowCursor)
            button.setText(label)
            if asset:
                button.setIcon(QIcon(images.asset_pixmap(icon, ICON_SIZE)))
            else:
                button.setIcon(QIcon(images.icon_pixmap(icon, ICON_SIZE)))
            button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
            button.clicked.connect(
                lambda _checked=False, a=action, s=square: self._acted(a, s)
            )
            self.rows.addWidget(button)

    def _acted(self, action: str, square) -> None:
        if action == "quit":
            for window in square.windows:
                self.panel.channel.send(f"close\t{window.id}")
        elif action in ("pin", "unpin"):
            self.panel.layout_conf.toggle_pin(square.key)
            self.panel.bar.sync(self.panel.windows)
        elif action == "launch":
            self.panel.channel.send(f"launch\t{square.key}")
        self.panel.close_context()
