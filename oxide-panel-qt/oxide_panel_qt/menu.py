"""The preview menu: one app's windows, as cards to pick from.

Hovering a square with more than one window opens this after a short dwell;
clicking such a square opens it immediately. A card is a miniature of the
window — the compositor sends the picture — with its title in a strip at the
top and a close square at the end of that strip.

The menu is painted rather than composed from widgets, because every edge that
matters is arithmetic: the card sizes come from the windows' own aspect ratios,
the menu is centred under its square and clamped to the output, and the pointer
has to hit the same rectangles that were drawn. A layout engine would own those
numbers.
"""

from __future__ import annotations

import time

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from . import easings, theme

PREVIEW_HEIGHT = 118
PREVIEW_MIN_WIDTH = 96
PREVIEW_MAX_CELL = 360
TITLEBAR_HEIGHT = 24
CELL_BORDER = 1
CELL_GAP = 6
MENU_GAP = 6
MENU_PAD = 6
MENU_EDGE_GAP = 8
TITLE_INSET = 7
MENU_FADE_MS = 180
CELL_MORPH_MS = 220
CELL_FADE_MS = 140
PREVIEW_REFRESH_MS = 33
REVEAL_FALLBACK_MS = 600
HOVER_GRACE_MS = 300
REQUEST_SIZE = (360, 118)

CLOSE_XBM = bytes(
    [
        0x03,
        0xFF,
        0x87,
        0xFF,
        0xCE,
        0xFD,
        0xFC,
        0xFC,
        0x78,
        0xFC,
        0x78,
        0xFC,
        0xFC,
        0xFC,
        0xCE,
        0xFD,
        0x87,
        0xFF,
        0x03,
        0xFF,
    ]
)
CLOSE_SIZE = 10
IS_WANTED = 1
IS_REFRESH = 0


def glyph_pixels(pattern: bytes, size: int) -> list[tuple[int, int]]:
    """The set pixels of a 1-bit XBM, bit 0 first — the compositor's own glyph."""
    bytes_per_row = (size + 7) // 8
    pixels: list[tuple[int, int]] = []
    for y in range(size):
        for x in range(size):
            index = y * bytes_per_row + x // 8
            if index < len(pattern) and pattern[index] >> (x % 8) & 1:
                pixels.append((x, y))
    return pixels


CLOSE_PIXELS = glyph_pixels(CLOSE_XBM, CLOSE_SIZE)


class Card:
    """One window's card in a menu or the switcher."""

    def __init__(self, window) -> None:
        self.id = window.id
        self.title = window.title
        self.focused = window.focused
        self.aspect = 1.6
        self.image: QImage | None = None
        self.image_size = (0, 0)
        self.rect = QRect()


class PreviewMenu(QWidget):
    def __init__(self, panel, parent: QWidget) -> None:
        super().__init__(parent)
        self.panel = panel
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()
        self.cards: list[Card] = []
        self.key: str | None = None
        self._hover_cell = -1
        self._hover_close = False
        self._pressed_cell = -1
        self._plate = QRect()
        self._cells: list[QRect] = []
        self._image_wanted: set[int] = set()
        self._fade = 1.0
        self._slide = 0
        self._morph_from_cells: list[QRect] = []
        self._morph_from_plate = QRect()
        self._morph_from_cards: list[Card] = []
        self._morph_started = 0.0
        self._morphing = False
        self._reveal = QTimer(self)
        self._reveal.setSingleShot(True)
        self._reveal.setInterval(REVEAL_FALLBACK_MS)
        self._reveal.timeout.connect(self._reveal_now)
        self._closed_at = 0.0
        self._refresh = QTimer(self)
        self._refresh.setInterval(PREVIEW_REFRESH_MS)
        self._refresh.timeout.connect(self._ask_images)
        self._fade_animation = QVariantAnimation(self)
        self._fade_animation.valueChanged.connect(self._fade_changed)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(1.0)
        self.setGraphicsEffect(self._effect)

    # ------------------------------------------------------------- open/close

    def is_open(self) -> bool:
        return self.isVisible()

    def open_for(self, square, windows: list, focused: bool) -> None:
        from .app import debug
        debug(f"menu open_for {square.key} cards={len(windows)}")
        key = square.key
        if self.is_open() and self.key == key:
            self.update_windows(windows)
            return
        self.key = key
        self._hover_cell = -1
        self._hover_close = False
        self._pressed_cell = -1
        new_cards = [Card(window) for window in windows]
        if self.is_open():
            # A different app on the same menu: morph rather than blip.
            self._morph_from_cards = self.cards
            self._morph_from_cells = list(self._cells)
            self._morph_from_plate = QRect(self._plate)
            self._morph_started = time.monotonic()
            self._morphing = True
        else:
            self._morphing = False
            self.cards = []
            self._fade = 0.0
            self._effect.setOpacity(0.0)
            self.show()
            self.raise_()
        self.cards = new_cards
        self._image_wanted = {card.id for card in new_cards if card.image is None}
        for card, window in zip(new_cards, windows):
            card.aspect = 1.6
        self._layout(square)
        debug(f"menu geometry {self.geometry()}")
        self._fade_in()
        self._ask_images(wanted=True)
        self._refresh.start()
        self._reveal.start()
        self.panel.update_mask()
        self.panel.tooltips_suppressed(True)

    def close(self, immediate: bool = False) -> None:
        if not self.isVisible():
            return
        self._refresh.stop()
        self._reveal.stop()
        self._closed_at = time.monotonic()
        self._hover_cell = -1
        if immediate:
            self.hide()
            self._fade = 1.0
            self._effect.setOpacity(1.0)
            self._morphing = False
            self.panel.update_mask()
            return
        self._fade_out()

    def update_windows(self, windows: list) -> None:
        existing = {card.id: card for card in self.cards}
        cards = []
        for window in windows:
            card = existing.get(window.id) or Card(window)
            card.title = window.title
            card.focused = window.focused
            cards.append(card)
        self.cards = cards
        self._image_wanted = {card.id for card in cards if card.image is None}
        self._layout(self.panel.square_for(self.key))
        self._ask_images()
        self.update()

    def prune(self, keys: set[str]) -> None:
        if self.key is not None and self.key not in keys:
            self.close()

    # ---------------------------------------------------------------- layout

    def _layout(self, square) -> None:
        count = len(self.cards)
        if count == 0:
            self.close()
            return
        output = self.panel.window_size()
        cells: list[QRect] = []
        widths: list[int] = []
        for card in self.cards:
            width = round(PREVIEW_HEIGHT * card.aspect) + 2 * CELL_BORDER
            width = max(PREVIEW_MIN_WIDTH, min(PREVIEW_MAX_CELL, width))
            widths.append(width)
        total = 2 * MENU_PAD + sum(widths) + CELL_GAP * (count - 1)
        max_width = output.width() - 2 * MENU_EDGE_GAP
        if total > max_width and count > 0:
            # Squeeze every card by the same share, never below the minimum.
            room = max_width - 2 * MENU_PAD - CELL_GAP * (count - 1)
            scale = max(0.0, room / max(1, sum(widths)))
            widths = [
                max(PREVIEW_MIN_WIDTH, int(width * scale)) if width * scale >= PREVIEW_MIN_WIDTH else width
                for width in widths
            ]
        total = 2 * MENU_PAD + sum(widths) + CELL_GAP * (count - 1)
        cell_height = TITLEBAR_HEIGHT + 2 * CELL_BORDER + PREVIEW_HEIGHT
        plate_height = 2 * MENU_PAD + cell_height
        bar = self.panel.bar_rect()
        centre = square.mapTo(self.panel, QPoint(square.width() // 2, 0)).x()
        left = centre - total // 2
        left = max(MENU_EDGE_GAP, min(left, output.width() - total - MENU_EDGE_GAP))
        above = self.panel.panel_position == "bottom"
        if above:
            top = bar.top() - MENU_GAP - plate_height
            plate_top = 0
        else:
            top = bar.bottom() + 1
            plate_top = MENU_GAP
        self._plate = QRect(left, plate_top, total, plate_height)
        self.setGeometry(left, top, total, plate_top + plate_height)
        # Widget-local coordinates for the cells.
        x = MENU_PAD
        y = MENU_PAD
        for width in widths:
            cells.append(QRect(x, y, width, cell_height))
            x += width + CELL_GAP
        self._cells = cells
        for card, rect in zip(self.cards, cells):
            card.rect = rect

    def _cell_at(self, position: QPoint) -> int:
        for index, rect in enumerate(self._cells):
            if rect.contains(position):
                return index
        return -1

    def _close_at(self, index: int, position: QPoint) -> bool:
        if index < 0:
            return False
        rect = self._cells[index]
        close = QRect(
            rect.right() - min(TITLEBAR_HEIGHT, rect.width()),
            rect.top(),
            min(TITLEBAR_HEIGHT, rect.width()),
            TITLEBAR_HEIGHT,
        )
        return close.contains(position)

    # --------------------------------------------------------------- images

    def set_image(self, identifier: int, image: QImage) -> None:
        for card in self.cards:
            if card.id == identifier:
                card.image = image
                card.image_size = (image.width(), image.height())
                self._image_wanted.discard(identifier)
                self.update()
                return
        # An image for a card that is no longer here: a morph that has moved
        # on. Not an error, just late.

    def _ask_images(self, wanted: bool = False) -> None:
        if not self.isVisible():
            return
        width, height = REQUEST_SIZE
        for card in self.cards:
            flag = IS_WANTED if wanted or card.image is None else IS_REFRESH
            self.panel.channel.send(
                f"preview\t{card.id}\t{width}\t{height}\t{flag}"
            )

    def _reveal_now(self) -> None:
        self.update()

    # ------------------------------------------------------------- animation

    def _fade_in(self) -> None:
        self._animate_fade(0.0, 1.0, MENU_FADE_MS)
        self._slide = 10 if self.panel.panel_position == "top" else -10
        animation = QVariantAnimation(self)
        animation.setDuration(MENU_FADE_MS)
        animation.setStartValue(self._slide)
        animation.setEndValue(0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.valueChanged.connect(self._slide_changed)
        animation.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def _fade_out(self) -> None:
        self._animate_fade(self._effect.opacity(), 0.0, MENU_FADE_MS)

    def _animate_fade(self, start: float, end: float, duration: int) -> None:
        self._fade_animation.stop()
        self._fade_animation.setDuration(duration)
        self._fade_animation.setStartValue(start)
        self._fade_animation.setEndValue(end)
        self._fade_animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._fade_animation.start()

    def _fade_changed(self, value) -> None:
        self._fade = float(value)
        self._effect.setOpacity(self._fade)
        # The first value of a fade-in is 0 too; only the end of a fade-out
        # leaves the menu down.
        ending = float(self._fade_animation.endValue() or 0.0) <= 0.01
        if self._fade <= 0.01 and ending and self.isVisible():
            self.hide()
            self.panel.update_mask()
            self.panel.tooltips_suppressed(False)
        self.update()

    def _slide_changed(self, value) -> None:
        self._slide = int(value)
        self.update()

    # ---------------------------------------------------------------- events

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        position = event.position().toPoint()
        cell = self._cell_at(position)
        close = self._close_at(cell, position)
        if cell != self._hover_cell or close != self._hover_close:
            self._hover_cell = cell
            self._hover_close = close
            self.update()
        event.accept()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._hover_cell = -1
        self._hover_close = False
        self.update()
        self.panel.preview_left()
        super().leaveEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.panel.preview_entered()
        super().enterEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position().toPoint()
        self._pressed_cell = self._cell_at(position)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position().toPoint()
        cell = self._cell_at(position)
        if cell >= 0 and cell == self._pressed_cell and cell < len(self.cards):
            card = self.cards[cell]
            if self._close_at(cell, position):
                self.panel.channel.send(f"close\t{card.id}")
            else:
                self.panel.channel.send(f"focus\t{card.id}")
                self.panel.preview_clicked()
        elif cell < 0:
            self.panel.preview_dismissed()
        self._pressed_cell = -1
        event.accept()

    # -------------------------------------------------------------- painting

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        offset = QPoint(0, self._slide)
        if self._morphing:
            self._paint_morph(painter, offset)
        else:
            self._paint_layout(
                painter,
                self._plate.translated(offset),
                self._cells,
                self.cards,
                self._hover_cell,
                self._hover_close,
            )
        painter.end()

    def _morph_progress(self) -> float:
        elapsed = (time.monotonic() - self._morph_started) * 1000.0
        if elapsed >= CELL_MORPH_MS:
            self._morphing = False
            return 1.0
        return easings.ease_in_out(easings.phase(elapsed / CELL_MORPH_MS))

    def _paint_morph(self, painter: QPainter, offset: QPoint) -> None:
        progress = self._morph_progress()
        painter.save()
        painter.setOpacity(1.0 - progress)
        self._paint_layout(
            painter,
            self._morph_from_plate.translated(offset),
            self._morph_from_cells,
            self._morph_from_cards,
            -1,
            False,
        )
        painter.restore()
        painter.setOpacity(progress)
        self._paint_layout(
            painter,
            self._plate.translated(offset),
            self._cells,
            self.cards,
            self._hover_cell,
            self._hover_close,
        )
        painter.setOpacity(1.0)

    def _paint_layout(
        self,
        painter: QPainter,
        plate: QRect,
        cells: list[QRect],
        cards: list[Card],
        hover_cell: int,
        hover_close: bool,
    ) -> None:
        if plate.width() <= 0:
            return
        above = self.panel.panel_position == "bottom"
        painter.fillPath(
            _rounded_plate(plate, above),
            theme.bar_colour(),
        )
        painter.setPen(QPen(theme.white(theme.MENU_EDGE_ALPHA), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(_rounded_plate(plate, above))

        for index, (rect, card) in enumerate(zip(cells, cards)):
            if not plate.intersects(rect):
                continue
            self._paint_card(
                painter,
                rect,
                card,
                hover=index == hover_cell,
                close_hover=index == hover_cell and hover_close,
            )

    def _paint_card(
        self,
        painter: QPainter,
        cell: QRect,
        card: Card,
        hover: bool,
        close_hover: bool,
    ) -> None:
        painter.save()
        path = _cell_path(cell)
        painter.setClipPath(path)
        painter.fillPath(path, theme.white(theme.CELL_FILL_ALPHA))
        preview = QRect(
            cell.left() + CELL_BORDER,
            cell.top() + TITLEBAR_HEIGHT + CELL_BORDER,
            cell.width() - 2 * CELL_BORDER,
            cell.height() - TITLEBAR_HEIGHT - 2 * CELL_BORDER,
        )
        if card.image is not None and not card.image.isNull():
            scaled = card.image.size()
            scale = min(
                preview.width() / scaled.width(), preview.height() / scaled.height()
            )
            width = max(1, round(scaled.width() * scale))
            height = max(1, round(scaled.height() * scale))
            painter.drawImage(
                QRect(
                    preview.center().x() - width // 2,
                    preview.center().y() - height // 2,
                    width,
                    height,
                ),
                card.image,
            )
        painter.restore()

        # The title strip, and the title in it.
        strip = QRect(cell.left(), cell.top(), cell.width(), TITLEBAR_HEIGHT)
        painter.save()
        painter.setClipRect(cell)
        font = QFont()
        font.setPixelSize(10)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        close_width = min(TITLEBAR_HEIGHT, cell.width())
        budget = strip.width() - TITLE_INSET - close_width - 4
        title = metrics.elidedText(card.title or "", Qt.TextElideMode.ElideRight, max(1, budget))
        painter.setPen(QColor.fromRgbF(*theme.TITLE_COLOUR, 1.0))
        painter.drawText(
            QRect(strip.left() + TITLE_INSET, strip.top(), budget, strip.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            title,
        )
        if hover:
            close = QRect(
                cell.right() - close_width + 1,
                cell.top(),
                close_width,
                TITLEBAR_HEIGHT,
            )
            if close_hover:
                painter.fillRect(
                    close, theme.white(theme.CLOSE_HOVER_FILL_ALPHA)
                )
            colour = theme.CLOSE_HOVER if close_hover else theme.CLOSE_IDLE
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor.fromRgbF(*colour, 1.0))
            glyph_x = close.center().x() - CLOSE_SIZE // 2 + 1
            glyph_y = close.center().y() - CLOSE_SIZE // 2
            for x, y in CLOSE_PIXELS:
                painter.drawRect(QRect(glyph_x + x, glyph_y + y, 1, 1))
        painter.restore()

        painter.setPen(
            QPen(
                self.panel.accent.rgba(0.9)
                if card.focused
                else theme.white(
                    theme.CELL_EDGE_HOVER_ALPHA if hover else theme.CELL_EDGE_ALPHA
                ),
                1,
            )
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(_cell_path(cell))


def _rounded_plate(rect: QRect, above: bool) -> QPainterPath:
    """A card hanging from the bar is rounded on the side away from it."""
    path = QPainterPath()
    radius = theme.MENU_RADIUS
    left = rect.left()
    right = rect.right() + 1
    top = rect.top()
    bottom = rect.bottom() + 1
    if above:
        path.moveTo(left, top)
        path.lineTo(right, top)
        path.lineTo(right, bottom - radius)
        path.quadTo(right, bottom, right - radius, bottom)
        path.lineTo(left + radius, bottom)
        path.quadTo(left, bottom, left, bottom - radius)
    else:
        path.moveTo(left + radius, top)
        path.quadTo(left, top, left, top + radius)
        path.lineTo(left, bottom)
        path.lineTo(right, bottom)
        path.lineTo(right, top + radius)
        path.quadTo(right, top, right - radius, top)
    path.closeSubpath()
    return path


def _cell_path(cell: QRect) -> QPainterPath:
    """The shape of a window in miniature: top corners rounded, bottom square."""
    path = QPainterPath()
    radius = theme.CELL_RADIUS
    left = cell.left()
    right = cell.right() + 1
    top = cell.top()
    bottom = cell.bottom() + 1
    path.moveTo(left + radius, top)
    path.lineTo(right - radius, top)
    path.quadTo(right, top, right, top + radius)
    path.lineTo(right, bottom)
    path.lineTo(left, bottom)
    path.lineTo(left, top + radius)
    path.quadTo(left, top, left + radius, top)
    path.closeSubpath()
    return path
