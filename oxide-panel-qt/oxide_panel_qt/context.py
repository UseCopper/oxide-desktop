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
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("ContextMenu")
        self.set_content(self.plate)
        self.rows = QVBoxLayout(self.plate)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self._square = None
        self._anchor_at: QPoint | None = None
        self._queued: tuple[object, QPoint] | None = None
        self._pin_button: QPushButton | None = None

    # ------------------------------------------------------------- lifecycle

    def prewarm(self) -> None:
        """Polish the plate and decode the row icons before the first fill."""
        self.ensurePolished()
        self.plate.ensurePolished()
        for name in ("pin.svg", "unpin.svg", "close.svg", "clear-all.svg"):
            images.asset_pixmap(name, 18)
        self.plate.adjustSize()
        self.plate.grab()

    def open_for(self, square, at: QPoint) -> None:
        self._queued = None
        if self.is_open():
            self.close_now()
        self._square = square
        self._anchor_at = at
        self._fill(square)
        self.plate.adjustSize()
        width = self.plate.sizeHint().width()
        height = self.plate.sizeHint().height()
        self.plate.resize(width, height)
        self._place_at()
        self.open_at()

    def _place_at(self) -> None:
        """Put the plate under its square, inside whatever the output is now."""
        at = self._anchor_at
        if at is None:
            return
        width = self.plate.width()
        height = self.plate.height()
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        x = at.x() - width // 2
        x = max(8, min(x, window.width() - width - 8))
        if self.panel.panel_position == "bottom":
            y = bar.top() - height - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.place(QPoint(x, y))

    def reposition(self) -> None:
        if self.is_open() or self._closing:
            self._place_at()

    def is_closing(self) -> bool:
        return self._closing

    def close_now(self) -> None:
        self._fade_serial += 1
        self._move_serial += 1
        self.hide()
        self._effect.setOpacity(1.0)
        self._slide = 0
        self.panel.update_mask()

    def open_after(self, square, at: QPoint) -> None:
        """A right click while the menu is closing: open once it has gone.

        Two surfaces in the same place in the same frame is a menu on top of a
        menu; the old panel let the departure play out first.
        """
        self._queued = (square, QPoint(at))
        self.close_surface()

    def dismissed(self) -> None:
        self.panel.close_context()

    def _hidden(self) -> None:
        super()._hidden()
        queued = self._queued
        self._queued = None
        if queued is not None:
            square, at = queued
            self.open_for(square, at)

    # ----------------------------------------------------------------- rows

    def _fill(self, square) -> None:
        while self.rows.count():
            item = self.rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._pin_button = None
        for index, (action, label, icon, asset) in enumerate(
            self.panel.bar.context_rows(square)
        ):
            if index:
                separator = QFrame(self.plate)
                separator.setObjectName("MenuSeparator")
                separator.setFixedHeight(1)
                self.rows.addWidget(separator)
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
            if action in ("pin", "unpin"):
                self._pin_button = button
            self.rows.addWidget(button)

    def _acted(self, action: str, square) -> None:
        if action == "quit":
            for window in square.windows:
                self.panel.channel.send(f"close\t{window.id}")
        elif action in ("pin", "unpin"):
            self.panel.layout_conf.toggle_pin(square.key)
            self.panel.bar.sync(self.panel.windows)
            # Update the row that was pressed instead of rebuilding the menu
            # from inside that button's own click handler. Replacing the sender
            # there is what tore the menu apart.
            pinned = self.panel.layout_conf.is_pinned(square.key)
            if self._pin_button is not None:
                self._pin_button.setText(
                    "Unpin from panel" if pinned else "Pin to panel"
                )
                self._pin_button.setIcon(
                    QIcon(
                        images.asset_pixmap(
                            "unpin.svg" if pinned else "pin.svg", ICON_SIZE
                        )
                    )
                )
                # "Pin to panel" and "Unpin from panel" are not the same
                # width; let the plate grow (or shrink) to the new row instead
                # of clipping the label.
                self.plate.layout().activate()
                hint = self.plate.sizeHint()
                self.plate.resize(
                    max(self.plate.width(), hint.width()), max(1, hint.height())
                )
            return
        elif action == "launch":
            self.panel.channel.send(f"launch\t{square.key}")
        self.panel.close_context()
