"""The bar: the launcher square, the task squares, and the clock.

A square is one app, not one window. Several windows of the same app share a
square and are told apart by the row of dots under the icon, which is also
where the square says whether one of them has the focus. Clicking a square
activates its app: one window is focused, several open the preview menu, none
starts the app.

Squares can be dragged along the bar to reorder it. A press is only a drag once
it has been held or moved far enough; anything shorter is a click, so picking
an app up from the bar is not a thing that happens by accident.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QLabel, QWidget

from . import desktop, images, theme

SQUARE_SIZE = 36
TASK_GAP = 2
ICON_SIZE = 26
INDICATOR_HEIGHT = 6
DOT_SIZE = 3.0
DOT_GAP = 2.0
BAR_PADDING = 10
TASK_MARGIN = 6

DRAG_HOLD_MS = 250
DRAG_MOVE_THRESHOLD = 16.0
TRADE_SLIDE_MS = 250
SLOT_FADE_MS = 140

LAUNCHER_GLYPH = "apps.svg"


@dataclass
class Group:
    """One app's windows, and what the bar tells the person about them."""

    key: str
    windows: list = field(default_factory=list)

    @property
    def focused(self) -> bool:
        return any(window.focused for window in self.windows)

    def tooltip(self) -> str:
        count = len(self.windows)
        if count == 0:
            return f"Start {desktop.label(self.key)}"
        if count == 1:
            title = self.windows[0].title.strip()
            return title or desktop.label(self.key)
        return f"{count} windows — {desktop.label(self.key)}"


class Square(QWidget):
    """One app on the bar: its icon, its window dots, and its clicks."""

    def __init__(self, bar: "Bar", key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.bar = bar
        self.key = key
        self.windows: list = []
        self._hover = False
        self._press_at: QPoint | None = None
        self._press_clock = 0.0
        self._dragging = False
        self._icon: QPixmap | None = None
        self._icon_key = ""
        self.setFixedSize(SQUARE_SIZE, SQUARE_SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    # ------------------------------------------------------------- contents

    def set_group(self, windows: list) -> None:
        self.windows = windows
        self.update_tooltip()
        self.update()

    def update_tooltip(self) -> None:
        if self.bar.panel.menus_are_open():
            self.setToolTip("")
        else:
            self.setToolTip(Group(self.key, self.windows).tooltip())

    def _ensure_icon(self) -> QPixmap:
        wanted = LAUNCHER_GLYPH if self.bar.is_launcher(self) else desktop.icon(self.key)
        if self._icon is None or self._icon_key != wanted:
            self._icon_key = wanted
            if wanted == LAUNCHER_GLYPH:
                self._icon = images.asset_pixmap(LAUNCHER_GLYPH, ICON_SIZE)
            else:
                self._icon = images.icon_pixmap(wanted, ICON_SIZE)
        return self._icon

    # -------------------------------------------------------------- painting

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)

        if self.windows and any(window.focused for window in self.windows):
            painter.fillPath(path, self.bar.panel.accent.rgba(theme.TASK_FOCUSED_ALPHA))
        elif self._hover or self._dragging:
            painter.fillPath(path, theme.white(theme.TASK_HOVER_ALPHA))
        painter.setPen(theme.white(0.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        icon = self._ensure_icon()
        if icon is not None and not icon.isNull():
            painter.drawPixmap(
                (self.width() - icon.width()) // 2,
                max(0, (self.height() - INDICATOR_HEIGHT - icon.height()) // 2),
                icon,
            )
        self._draw_dots(painter)
        painter.end()

    def _draw_dots(self, painter: QPainter) -> None:
        count = len(self.windows)
        if count == 0:
            return
        colour = (
            self.bar.panel.accent.rgba(1.0)
            if any(window.focused for window in self.windows)
            else QColor.fromRgbF(*theme.MUTED, 1.0)
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        y = self.height() - INDICATOR_HEIGHT + 2
        pitch = DOT_SIZE + DOT_GAP
        total = count * DOT_SIZE + (count - 1) * DOT_GAP
        if total > self.width() - 8:
            painter.drawRect(QRectF(8, y + 1, self.width() - 16, 2))
        else:
            x = (self.width() - total) / 2
            for _ in range(count):
                painter.drawEllipse(QRectF(x, y, DOT_SIZE, DOT_SIZE))
                x += pitch
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # ------------------------------------------------------------- pointing

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._hover = True
        self.update()
        self.bar.square_entered(self)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._hover = False
        self.update()
        self.bar.square_left(self)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        from .app import debug

        debug(f"square press {self.key}")
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.bar.is_launcher(self) and self.bar.panel.context_open():
                self.bar.panel.close_context()
                return
            self._press_at = event.globalPosition().toPoint()
            self._press_clock = _now()
            self._dragging = False
            self.bar.square_pressed(self)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton and not self.bar.is_launcher(self):
            self.bar.square_context(self, event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._press_at is None or self._dragging:
            super().mouseMoveEvent(event)
            return
        position = event.globalPosition().toPoint()
        travelled = (position - self._press_at).manhattanLength()
        if not self.bar.can_drag(self):
            return
        if _now() - self._press_clock >= DRAG_HOLD_MS or travelled >= DRAG_MOVE_THRESHOLD:
            self._dragging = True
            self.bar.begin_drag(self)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        was_dragging = self._dragging
        self._press_at = None
        self._dragging = False
        if was_dragging:
            self.bar.end_drag(self)
        else:
            self.bar.square_clicked(self)
        event.accept()

    def contextMenuEvent(self, event) -> None:  # noqa: N802 - Qt API
        event.accept()


def _now() -> float:
    import time

    return time.monotonic()


class Bar(QWidget):
    """The bar row, with squares laid out by hand.

    By hand because a square's position *is* the animation: arrivals open a
    slot and push the others along, a departure closes one, and a drag trades
    slots while the rest slide. A layout manager would own those positions.
    """

    def __init__(self, panel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.panel = panel
        self.setObjectName("Bar")
        # A plain QWidget does not paint a stylesheet background without this.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._groups: dict[str, Group] = {}
        self._squares: dict[str, Square] = {}
        self._order: list[str] = []
        self._launcher = Square(self, "launcher", self)
        self._launcher.setToolTip("Applications")
        self._clock = QLabel(self)
        self._clock.setObjectName("Clock")
        self._clock.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self._click_ready)
        self._press_square: Square | None = None
        self._drag_square: Square | None = None
        self._drag_origin = QPoint()
        self._drag_start_order: list[str] = []
        self._drag_offset = 0
        position = panel.panel_position
        self.setProperty("position", position)
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start()
        self._tick_clock()

    # -------------------------------------------------------------- helpers

    def is_launcher(self, square: Square) -> bool:
        return square is self._launcher

    def square_for(self, key: str) -> Square | None:
        return self._squares.get(key)

    # ---------------------------------------------------------------- clock

    def _tick_clock(self) -> None:
        from PySide6.QtCore import QDateTime

        self._clock.setText(QDateTime.currentDateTime().toString("ddd HH:mm:ss"))
        self._relayout()

    # ---------------------------------------------------------------- sync

    def sync(self, windows: list) -> None:
        """Bring the squares in line with the compositor's window list.

        A diff, not a rebuild: a square mid-click must not be replaced under
        the press, and squares that only changed their dots should stay put.
        """
        groups: dict[str, Group] = {}
        for window in windows:
            key = window.app_id.strip() if window.app_id and window.app_id.strip() else f"#{window.id}"
            group = groups.get(key)
            if group is None:
                group = Group(key)
                groups[key] = group
            group.windows.append(window)

        running = list(groups.keys())
        for key in self.panel.layout_conf.pinned_without_windows(running):
            groups.setdefault(key, Group(key))
        ordered = self.panel.layout_conf.arrange(running)
        ordered += [key for key in groups if key not in ordered]
        if self.panel.layout_conf.pinned_without_windows(running):
            ordered = self._merge_pinned(ordered, running)
        self._groups = groups
        self._order = ordered

        # Retire squares that are gone, and add the new ones. The square being
        # dragged stays: the hand is holding it.
        for key in list(self._squares):
            if key not in groups and self._squares[key] is not self._drag_square:
                square = self._squares.pop(key)
                square.hide()
                square.deleteLater()
        for key in ordered:
            square = self._squares.get(key)
            if square is None:
                square = Square(self, key, self)
                self._squares[key] = square
                square.show()
                square.setWindowOpacity(0.0)
                animation = QPropertyAnimation(square, b"windowOpacity", square)
                animation.setDuration(SLOT_FADE_MS)
                animation.setStartValue(0.0)
                animation.setEndValue(1.0)
                animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
            square.set_group(list(groups[key].windows))
        self._relayout(animate=True)

    def _merge_pinned(self, ordered: list[str], running: list[str]) -> list[str]:
        """Keep pinned-but-closed apps where their order says, not at the end."""
        pinned = self.panel.layout_conf.pinned_without_windows(running)
        if not pinned:
            return ordered
        result = [key for key in ordered if key not in pinned]
        remembered = [key for key in self.panel.layout_conf.order if key in pinned]
        missing = [key for key in pinned if key not in remembered]
        result.extend(remembered + missing)
        return result

    # -------------------------------------------------------------- geometry

    def _relayout(self, animate: bool = False) -> None:
        launcher_size = self._launcher.size()
        bar_height = self.height()
        self._launcher.move(
            BAR_PADDING, max(0, (bar_height - launcher_size.height()) // 2)
        )
        x = BAR_PADDING + launcher_size.width() + 8 + TASK_MARGIN
        available = self.width() - BAR_PADDING
        clock_width = self._clock.sizeHint().width()
        for key in self._order:
            square = self._squares.get(key)
            if square is None:
                continue
            if square is self._drag_square:
                continue
            target = QPoint(x, max(0, (bar_height - SQUARE_SIZE) // 2))
            if x + SQUARE_SIZE > available - clock_width - 8:
                square.hide()
                continue
            square.show()
            self._move(square, target, animate)
            x += SQUARE_SIZE + TASK_GAP
        self._clock.setGeometry(
            self.width() - BAR_PADDING - clock_width,
            0,
            clock_width,
            bar_height,
        )

    def _move(self, square: Square, target: QPoint, animate: bool) -> None:
        if square.pos() == target:
            return
        if not animate:
            square.move(target)
            return
        animation = QPropertyAnimation(square, b"pos", square)
        animation.setDuration(TRADE_SLIDE_MS)
        animation.setEndValue(target)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._relayout()

    # ------------------------------------------------------------ hovering

    def square_entered(self, square: Square) -> None:
        self.panel.square_entered(square)

    def square_left(self, square: Square) -> None:
        self.panel.square_left(square)

    # ------------------------------------------------------------- clicking

    def square_pressed(self, square: Square) -> None:
        self._press_square = square
        self.panel.square_pressed(square)

    def _click_ready(self) -> None:
        self._press_square = None

    def square_clicked(self, square: Square) -> None:
        self.panel.square_clicked(square)

    def square_context(self, square: Square, at: QPoint) -> None:
        self.panel.square_context(square, at)

    # --------------------------------------------------------------- dragging

    def can_drag(self, square: Square) -> bool:
        if self.is_launcher(square) or self._drag_square is not None:
            return False
        return desktop.is_app_id(square.key)

    def begin_drag(self, square: Square) -> None:
        if self._drag_square is not None:
            return
        self._drag_square = square
        self._drag_start_order = list(self._order)
        self._drag_origin = square.pos()
        square.raise_()
        self.panel.drag_started(square)

    def drag_moved(self, global_pos: QPoint) -> None:
        square = self._drag_square
        if square is None:
            return
        local = self.mapFromGlobal(global_pos)
        x = max(BAR_PADDING, min(local.x() - SQUARE_SIZE // 2, self.width() - SQUARE_SIZE))
        square.move(x, max(0, (self.height() - SQUARE_SIZE) // 2))
        self._trade_at(x + SQUARE_SIZE // 2)

    def _trade_at(self, centre: int) -> None:
        square = self._drag_square
        if square is None:
            return
        others = [
            key
            for key in self._order
            if key != square.key and key in self._squares
        ]
        if not others:
            return
        position = 0
        for key in others:
            other = self._squares[key]
            if centre > other.x() + SQUARE_SIZE // 2:
                position += 1
        current = self._order.index(square.key)
        target = position if current > position else position - 1 if current < position else current
        if target == current:
            return
        order = [key for key in self._order if key != square.key]
        order.insert(target, square.key)
        self._order = order
        self._relayout(animate=True)

    def end_drag(self, square: Square) -> None:
        self._drag_square = None
        self._relayout(animate=True)
        if self._order != self._drag_start_order:
            self.panel.layout_conf.set_order(self._order)
        self.panel.drag_ended(square)

    def drag_release(self) -> None:
        """A release that happened over the bar rather than over a square."""
        if self._drag_square is not None:
            self.end_drag(self._drag_square)

    def context_rows(self, square: Square):
        """What a right click on this square offers."""
        rows = []
        windows = list(square.windows)
        if windows:
            label = "Quit window" if len(windows) == 1 else "Quit all windows"
            rows.append(("quit", label, "window-close-symbolic", None))
        if desktop.is_app_id(square.key):
            pinned = self.panel.layout_conf.is_pinned(square.key)
            rows.append(
                (
                    "unpin" if pinned else "pin",
                    "Unpin from taskbar" if pinned else "Pin to taskbar",
                    "unpin.svg" if pinned else "pin.svg",
                    "asset",
                )
            )
        rows.append(("launch", desktop.label(square.key), desktop.icon(square.key), None))
        return rows
