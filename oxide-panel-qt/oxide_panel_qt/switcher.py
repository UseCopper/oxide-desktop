"""The Alt+Tab grid.

One card per open window, in the order the compositor stepped to them: the
newest first, the one already focused under the first Tab. The cards are
pictures of the windows with their titles, and the selected one is outlined in
the accent. The keyboard belongs to the compositor here — this surface never
takes it — so Alt+Tab and letting Alt go are what step and settle the choice.
The pointer is a second way to pick: a card focuses it, the square in a card's
titlebar closes it, and nothing else does anything.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import easings, images, theme
from .menu import CLOSE_SIZE, TITLEBAR_HEIGHT, _cell_path, window_title
from .surfaces import ShieldedSurface

SWITCH_PREVIEW_HEIGHT = 124
SWITCH_MIN_WIDTH = 140
SWITCH_MAX_WIDTH = 340
SWITCH_GAP = 10
SWITCH_PAD = 12
SWITCH_EDGE = 64
SWITCH_FADE_MS = 120
PREVIEW_REFRESH_MS = 33
CELL_BORDER = 1
TITLE_INSET = 7


class SwitchCard:
    def __init__(self, identifier: int, width: int, height: int) -> None:
        self.id = identifier
        self.window_width = max(1, width)
        self.window_height = max(1, height)
        self.title = ""
        self.image: QImage | None = None
        self.rect = QRect()


class _Canvas(QWidget):
    """The whole-output sheet the cards are painted on."""

    def __init__(self, switcher: "Switcher") -> None:
        super().__init__(switcher)
        self.switcher = switcher
        self.setMouseTracking(True)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        # Qt already has a painter open on this widget. Hand that painter to
        # the switcher; opening a second QPainter on the same device silently
        # fails and leaves the cards unpainted.
        painter = QPainter(self)
        self.switcher.paint(painter)


class Switcher(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.canvas = _Canvas(self)
        self.set_content(self.canvas)
        self.cards: list[SwitchCard] = []
        self.selected = 0
        self._plate = QRect()
        self._hover: int = -1
        self._hover_close = False
        self._shown = False
        self._image_wanted: set[int] = set()
        self._refresh = QTimer(self)
        self._refresh.setInterval(PREVIEW_REFRESH_MS)
        self._refresh.timeout.connect(self._ask_images)

    def wants_keyboard(self) -> bool:
        return False

    # ------------------------------------------------------------- lifecycle

    def is_shown(self) -> bool:
        return self._shown

    def show_switch(self, event) -> None:
        window = self.panel.window_size()
        self.setGeometry(0, 0, window.width(), window.height())
        self.canvas.setGeometry(0, 0, window.width(), window.height())
        existing = {card.id: card for card in self.cards}
        cards: list[SwitchCard] = []
        for incoming in event.switch.cards:
            card = existing.get(incoming.id) or SwitchCard(
                incoming.id, incoming.width, incoming.height
            )
            card.window_width = max(1, incoming.width)
            card.window_height = max(1, incoming.height)
            cards.append(card)
        self.cards = cards
        self.set_titles(self.panel.windows)
        from .app import debug
        debug(f"switch cards={len(cards)} selected={event.switch.selected} out={event.switch.width}x{event.switch.height}")
        self.selected = event.switch.selected
        self._image_wanted = {card.id for card in cards if card.image is None}
        self._layout()
        if not self._shown:
            self._shown = True
            self._refresh_effect()
            if not self.isVisible():
                # A grid caught on its way out turns around from where it is
                # rather than blinking back to nothing first.
                self._effect.setOpacity(0.0)
            self.show()
            self.raise_()
            self.panel.update_mask()
            self._fade(self._effect.opacity(), 1.0, SWITCH_FADE_MS, lambda t: t)
        self._ask_images(wanted=True)
        self._refresh.start()
        self.canvas.update()

    def hide_switch(self) -> None:
        if not self._shown:
            return
        self._shown = False
        self._refresh.stop()
        self._hover = -1
        self._closing = True
        # The old panel's switcher faded linearly, over everything, on its own
        # short clock; nothing else about it eases.
        self._fade(
            self._effect.opacity(),
            0.0,
            SWITCH_FADE_MS,
            lambda t: t,
            on_done=self._hidden,
        )
        # The cards stay until the fade lands: clearing them here made the grid
        # vanish on the first frame while only the empty plate faded out. They
        # also keep their pictures for the next time the grid opens.

    def set_titles(self, windows: list) -> None:
        titles = {window.id: window_title(window) for window in windows}
        for card in self.cards:
            if card.id in titles:
                card.title = titles[card.id]

    def set_image(self, identifier: int, image: QImage) -> None:
        for card in self.cards:
            if card.id == identifier:
                card.image = image
                self._image_wanted.discard(identifier)
                self.canvas.update()
                return

    def _ask_images(self, wanted: bool = False) -> None:
        if not self._shown:
            return
        for card in self.cards:
            width = max(1, self._card_width(card) - 2 * CELL_BORDER)
            flag = 1 if wanted or card.image is None else 0
            self.panel.channel.send(
                f"preview\t{card.id}\t{width}\t{SWITCH_PREVIEW_HEIGHT}\t{flag}"
            )

    # ---------------------------------------------------------------- layout

    @staticmethod
    def _card_width(card: SwitchCard) -> int:
        width = round(SWITCH_PREVIEW_HEIGHT * card.window_width / card.window_height)
        return max(SWITCH_MIN_WIDTH, min(SWITCH_MAX_WIDTH, width))

    @staticmethod
    def _card_height() -> int:
        return TITLEBAR_HEIGHT + CELL_BORDER + SWITCH_PREVIEW_HEIGHT

    def _layout(self) -> None:
        output = self.panel.window_size()
        room = max(320, output.width() - 2 * SWITCH_EDGE)
        card_height = self._card_height()
        rows: list[list[SwitchCard]] = []
        row: list[SwitchCard] = []
        width = 0
        for card in self.cards:
            card_width = self._card_width(card)
            extra = card_width if not row else card_width + SWITCH_GAP
            if row and width + extra > room - 2 * SWITCH_PAD:
                rows.append(row)
                row = []
                width = 0
            width += card_width if not row else card_width + SWITCH_GAP
            row.append(card)
        if row:
            rows.append(row)
        if not rows:
            return
        row_widths = [
            sum(self._card_width(card) for card in row) + SWITCH_GAP * (len(row) - 1)
            for row in rows
        ]
        plate_width = max(row_widths) + 2 * SWITCH_PAD
        plate_height = (
            len(rows) * card_height + SWITCH_GAP * (len(rows) - 1) + 2 * SWITCH_PAD
        )
        left = (output.width() - plate_width) // 2
        top = (output.height() - plate_height) // 2
        self._plate = QRect(left, top, plate_width, plate_height)
        y = top + SWITCH_PAD
        for row, row_width in zip(rows, row_widths):
            x = left + (plate_width - row_width) // 2
            for card in row:
                card.rect = QRect(x, y, self._card_width(card), card_height)
                x += card.rect.width() + SWITCH_GAP
            y += card_height + SWITCH_GAP

    # ---------------------------------------------------------------- events

    def _card_at(self, position) -> int:
        for index, card in enumerate(self.cards):
            if card.rect.contains(position):
                return index
        return -1

    @staticmethod
    def _close_rect(card: SwitchCard) -> QRect:
        width = min(TITLEBAR_HEIGHT, card.rect.width())
        return QRect(card.rect.right() - width + 1, card.rect.top(), width, TITLEBAR_HEIGHT)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        position = event.position().toPoint()
        index = self._card_at(position)
        close = index >= 0 and self._close_rect(self.cards[index]).contains(position)
        if (index, close) != (self._hover, self._hover_close):
            self._hover = index
            self._hover_close = close
            self.canvas.update()
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position().toPoint()
        index = self._card_at(position)
        if index >= 0:
            card = self.cards[index]
            if self._close_rect(card).contains(position):
                self.panel.channel.send(f"close\t{card.id}")
            else:
                self.panel.channel.send(f"focus\t{card.id}")
                self.hide_switch()
        event.accept()

    # -------------------------------------------------------------- painting

    def paint(self, painter: QPainter) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._plate.width() > 0:
            painter.setPen(QPen(theme.white(theme.MENU_EDGE_ALPHA), 1))
            painter.setBrush(theme.bar_colour())
            painter.drawRoundedRect(self._plate, theme.MENU_RADIUS, theme.MENU_RADIUS)
        for index, card in enumerate(self.cards):
            self._paint_card(painter, index, card)

    def _paint_card(self, painter: QPainter, index: int, card: SwitchCard) -> None:
        cell = card.rect
        selected = card.id == self.selected
        hover = index == self._hover
        painter.save()
        painter.setClipPath(_cell_path(cell))
        painter.fillPath(_cell_path(cell), theme.white(theme.CELL_FILL_ALPHA))
        preview = QRect(
            cell.left() + CELL_BORDER,
            cell.top() + TITLEBAR_HEIGHT + CELL_BORDER,
            cell.width() - 2 * CELL_BORDER,
            cell.height() - TITLEBAR_HEIGHT - 2 * CELL_BORDER,
        )
        if card.image is not None and not card.image.isNull():
            image = card.image
            scale = min(
                preview.width() / max(1, image.width()),
                preview.height() / max(1, image.height()),
            )
            width = max(1, round(image.width() * scale))
            height = max(1, round(image.height() * scale))
            painter.drawImage(
                QRect(
                    preview.center().x() - width // 2,
                    preview.center().y() - height // 2,
                    width,
                    height,
                ),
                image,
            )
        painter.restore()

        strip = QRect(cell.left(), cell.top(), cell.width(), TITLEBAR_HEIGHT)
        painter.save()
        painter.setClipRect(cell)
        font = QFont()
        font.setPixelSize(10)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        close_width = min(TITLEBAR_HEIGHT, cell.width())
        budget = max(1, strip.width() - TITLE_INSET - close_width - 4)
        title = metrics.elidedText(card.title or "", Qt.TextElideMode.ElideRight, budget)
        painter.setPen(QColor.fromRgbF(*theme.TITLE_COLOUR, 1.0))
        painter.drawText(
            QRect(strip.left() + TITLE_INSET, strip.top(), budget, strip.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            title,
        )
        if hover:
            close = self._close_rect(card)
            if self._hover_close and index == self._hover:
                painter.fillRect(close, theme.white(theme.CLOSE_HOVER_FILL_ALPHA))
            close_hover = self._hover_close and index == self._hover
            icon = images.asset_pixmap("close.svg", CLOSE_SIZE)
            if not icon.isNull():
                painter.setOpacity(1.0 if close_hover else 0.72)
                painter.drawPixmap(
                    close.center().x() - icon.width() // 2,
                    close.center().y() - icon.height() // 2,
                    icon,
                )
                painter.setOpacity(1.0)
            else:
                colour = theme.CLOSE_HOVER if close_hover else theme.CLOSE_IDLE
                painter.setPen(QPen(QColor.fromRgbF(*colour, 1.0), 1.4))
                painter.drawLine(close.left() + 5, close.top() + 5, close.right() - 4, close.bottom() - 4)
                painter.drawLine(close.right() - 4, close.top() + 5, close.left() + 5, close.bottom() - 4)
        painter.restore()

        if selected:
            pen = QPen(self.panel.accent.rgba(1.0), 2)
        elif hover:
            pen = QPen(theme.white(theme.CELL_EDGE_HOVER_ALPHA), 1)
        else:
            pen = QPen(theme.white(theme.CELL_EDGE_ALPHA), 1)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(_cell_path(cell))
