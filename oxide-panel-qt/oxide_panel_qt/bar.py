"""The bar: the launcher square, the task squares, and the clock.

A square is one app, not one window. Several windows of the same app share a
square and are told apart by the row of dots under the icon, which is also
where the square says whether one of them has the focus. Clicking a square
activates its app: one window is focused, several open the preview menu, none
starts the app.

The row's motion is the old panel's: a square arriving opens a slot that the
squares behind slide into, then fades up; one leaving fades first and the row
closes over it. A drag picks a square up after a hold or a short travel, draws
it in the hole it would land in, leans towards the hand, and trades slots one
at a time with a 10px give between trades.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QLabel, QWidget

from . import desktop, easings, images, theme
from .animation import Animate, Driver, phase_value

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
STICK_GIVE = 10.0
STICK_LEAN_FRACTION = 0.35
STICK_LEAN_MAX = 7.0
TRADE_SLIDE_MS = 250
CELL_FADE_MS = 140
SLOT_SLIDE_MS = TRADE_SLIDE_MS
SLOT_FADE_MS = CELL_FADE_MS
BAR_SLIDE_MS = 250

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
        self.alpha = 1.0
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
        painter.setOpacity(max(0.0, min(1.0, self.alpha)))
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
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.bar.is_launcher(self) and self.bar.panel.context_open():
                self.bar.panel.close_context()
                return
            self._press_at = event.globalPosition().toPoint()
            self._press_clock = time.monotonic()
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
        if self._press_at is None:
            super().mouseMoveEvent(event)
            return
        if self._dragging:
            self.bar.drag_moved(event.globalPosition().toPoint())
            event.accept()
            return
        position = event.globalPosition().toPoint()
        travelled = (position - self._press_at).manhattanLength()
        if not self.bar.can_drag(self):
            return
        if time.monotonic() - self._press_clock >= DRAG_HOLD_MS / 1000.0 or travelled >= DRAG_MOVE_THRESHOLD:
            self._dragging = True
            self.bar.begin_drag(self, position)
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


class Bar(QWidget):
    """The bar row, with squares laid out by hand.

    By hand because a square's position *is* the animation: arrivals open a
    slot and push the others along, a departure closes one, and a drag trades
    slots while the rest slide.
    """

    def __init__(self, panel, driver: Driver, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.panel = panel
        self.driver = driver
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
        self._position_serial: dict[str, int] = {}
        self._alpha_serial: dict[str, int] = {}
        self._press_square: Square | None = None
        self._drag_square: Square | None = None
        self._drag_order: list[str] = []
        self._drag_key: str | None = None
        self._drag_slot = 0
        self._drag_travel = 0.0
        self._drag_pointer_x = 0.0
        self._carry_base: QPoint | None = None
        self._carry_serial = 0
        self._slot_change_serial = 0
        self._entered = False
        self._start_offset = 0
        self.setProperty("position", panel.panel_position)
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
        self._relayout(animate=False)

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
        pinned = self.panel.layout_conf.pinned_without_windows(running)
        for key in pinned:
            groups.setdefault(key, Group(key))
        ordered = self.panel.layout_conf.arrange(running)
        if pinned:
            ordered = [key for key in ordered if key not in pinned]
            remembered = [key for key in self.panel.layout_conf.order if key in pinned]
            ordered.extend(remembered + [key for key in pinned if key not in remembered])
        ordered += [key for key in groups if key not in ordered]

        previous = list(self._order)
        self._groups = groups
        self._order = ordered

        # A drag owns the row: its squares are where the hand put them, and a
        # change closing a slot under it would move the thing being measured.
        dragging = self._drag_square is not None
        arrivals = [key for key in ordered if key not in self._squares]
        departing: list[tuple[str, Square]] = []
        for key in previous:
            if key in groups:
                continue
            square = self._squares.get(key)
            if square is None or square is self._drag_square:
                continue
            departing.append((key, square))
        for key in ordered:
            square = self._squares.get(key)
            if square is None:
                square = Square(self, key, self)
                self._squares[key] = square
                square.alpha = 0.0 if not dragging else 1.0
                final = self._positions().get(key)
                if final is not None:
                    square.move(final)
                square.show()
            square.set_group(list(groups[key].windows))

        if dragging:
            self._settle_positions()
        elif arrivals or departing:
            self._start_slot_change(arrivals, departing)
        else:
            self._relayout(animate=False)
        self._update_mask_hint()

    def _update_mask_hint(self) -> None:
        # The bar's own geometry does not change with its contents.
        pass

    # --------------------------------------------------------- slot changes

    def _start_slot_change(
        self, arrivals: list[str], departing: list[tuple[str, Square]]
    ) -> None:
        """One square arriving or leaving; a batch is a rebuild and settles."""
        self._slot_change_serial += 1
        serial = self._slot_change_serial
        if len(arrivals) + len(departing) != 1:
            for key, square in departing:
                self._squares.pop(key, None)
                square.hide()
                square.deleteLater()
            self._settle_positions()
            for key in arrivals:
                square = self._squares.get(key)
                if square is not None:
                    square.alpha = 1.0
                    square.update()
            return

        if arrivals:
            key = arrivals[0]
            square = self._squares.get(key)
            if square is None:
                return
            square.alpha = 0.0
            square.update()
            # The row slides into its new shape while the newcomer is still
            # invisible; only once the slot is open does it fade up.
            self._slide_row(animate=True)
            self._delay(SLOT_SLIDE_MS, serial, lambda: self._fade_square(square, to=1.0))
            return

        key, square = departing[0]
        self._squares.pop(key, None)
        # The square fades where it stands; the row keeps its shape until there
        # is nothing of it left to see, then closes over the slot.
        self._relayout(animate=False, include=square)

        def faded() -> None:
            if serial != self._slot_change_serial:
                return
            square.hide()
            square.deleteLater()
            self._squares.pop(key, None)
            self._slide_row(animate=True)

        self._fade_square(square, to=0.0, on_done=faded)

    def _delay(self, milliseconds: int, serial: int, action) -> None:
        started = self.driver.now()

        def tick(_dt: float) -> bool:
            if serial != self._slot_change_serial:
                return False
            if (self.driver.now() - started) * 1000.0 >= milliseconds:
                action()
                return False
            return True

        self.driver.add(tick)

    def _fade_square(self, square: Square, to: float, on_done=None) -> None:
        serial = self._alpha_serial.get(square.key, 0) + 1
        self._alpha_serial[square.key] = serial
        start = square.alpha
        span = to - start

        def value(eased: float) -> None:
            if self._alpha_serial.get(square.key) != serial:
                return
            square.alpha = start + span * eased
            square.update()

        Animate(
            self.driver,
            SLOT_FADE_MS,
            easings.ease_in_out,
            value,
            on_done=on_done,
        )

    def _slide_row(self, animate: bool) -> None:
        self._relayout(animate=animate)
        for key in self._order:
            square = self._squares.get(key)
            if square is not None and square.alpha < 1.0 and not animate:
                pass
        # An arrival's newcomer fades in on its own clock; everything else is
        # already at full opacity.

    def _settle_positions(self) -> None:
        self._slot_change_serial += 1
        for key in self._order:
            square = self._squares.get(key)
            if square is not None:
                square.alpha = 1.0
                square.update()
        self._relayout(animate=False)

    # -------------------------------------------------------------- geometry

    def _positions(self) -> dict[str, QPoint]:
        positions: dict[str, QPoint] = {}
        x = BAR_PADDING + self._launcher.width() + 8 + TASK_MARGIN
        available = self.width() - BAR_PADDING
        clock_width = self._clock.sizeHint().width()
        for key in self._order:
            if x + SQUARE_SIZE > available - clock_width - 8:
                break
            positions[key] = QPoint(x, max(0, (self.height() - SQUARE_SIZE) // 2))
            x += SQUARE_SIZE + TASK_GAP
        return positions

    def _relayout(self, animate: bool = False, include: Square | None = None) -> None:
        bar_height = self.height()
        self._launcher.move(BAR_PADDING, max(0, (bar_height - self._launcher.height()) // 2))
        target = self._positions()
        for key, square in self._squares.items():
            final = target.get(key)
            if final is None:
                square.hide()
                continue
            square.show()
            if animate and key != self._drag_key:
                self._move_to(square, final)
            elif not animate and key != self._drag_key:
                square.move(final)
        if include is not None and include.isVisible():
            # The square on its way out keeps the place it had; the row around
            # it does not close until it is invisible.
            pass
        clock_width = self._clock.sizeHint().width()
        self._clock.setGeometry(
            self.width() - BAR_PADDING - clock_width,
            0,
            clock_width,
            bar_height,
        )
        if self._drag_square is not None:
            self._place_carried()

    def _move_to(self, square: Square, target: QPoint, duration: int = SLOT_SLIDE_MS) -> None:
        if square.pos() == target:
            return
        serial = self._position_serial.get(square.key, 0) + 1
        self._position_serial[square.key] = serial
        start = square.pos()
        span = target - start

        def value(eased: float) -> None:
            if self._position_serial.get(square.key) != serial:
                return
            square.move(round(start.x() + span.x() * eased), round(start.y() + span.y() * eased))

        Animate(self.driver, duration, easings.ease_out, value)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._relayout(animate=False)

    # ------------------------------------------------------------ hovering

    def square_entered(self, square: Square) -> None:
        self.panel.square_entered(square)

    def square_left(self, square: Square) -> None:
        self.panel.square_left(square)

    # ------------------------------------------------------------- clicking

    def square_pressed(self, square: Square) -> None:
        self._press_square = square
        self.panel.square_pressed(square)

    def square_clicked(self, square: Square) -> None:
        self.panel.square_clicked(square)

    def square_context(self, square: Square, at: QPoint) -> None:
        self.panel.square_context(square, at)

    # --------------------------------------------------------------- dragging

    def can_drag(self, square: Square) -> bool:
        if self.is_launcher(square) or self._drag_square is not None:
            return False
        return desktop.is_app_id(square.key)

    def begin_drag(self, square: Square, at: QPoint) -> None:
        if self._drag_square is not None:
            return
        self._drag_square = square
        self._drag_key = square.key
        self._drag_order = list(self._order)
        try:
            self._drag_slot = self._order.index(square.key)
        except ValueError:
            self._drag_slot = 0
        self._drag_pointer_x = self.mapFromGlobal(at).x()
        self._drag_travel = 0.0
        self._carry_base = QPoint(square.pos())
        square.raise_()
        self.panel.drag_started(square)
        self._place_carried()

    def drag_moved(self, global_pos: QPoint) -> None:
        if self._drag_square is None:
            return
        pointer = self.mapFromGlobal(global_pos).x()
        self._drag_travel += abs(pointer - self._drag_pointer_x)
        self._drag_pointer_x = pointer
        # Trade one slot at a time, and only after the hand has gone STICK_GIVE
        # past the neighbour it is crossing: a pointer jittering on a boundary
        # must not shuffle the row.
        moved = False
        while True:
            target = self._slot_under(pointer)
            if target == self._drag_slot:
                break
            if self._drag_travel < STICK_GIVE:
                break
            self._drag_travel = 0.0
            self._trade(self._drag_slot, target)
            moved = True
        if moved:
            self._relayout(animate=True)
            self._glide_to_hole()
        self._place_carried()

    def _slot_under(self, pointer_x: float) -> int:
        """The slot the hand is over: after every square it has passed."""
        landing = 0
        for key in self._order:
            if key == self._drag_key:
                continue
            square = self._squares.get(key)
            if square is not None and pointer_x > square.x() + SQUARE_SIZE // 2:
                landing += 1
        return landing

    def _trade(self, current: int, target: int) -> None:
        key = self._drag_key
        if key is None:
            return
        order = [item for item in self._order if item != key]
        target = max(0, min(target, len(order)))
        order.insert(target, key)
        self._order = order
        self._drag_slot = target

    def _carried_target(self) -> QPoint | None:
        positions = self._positions()
        key = self._drag_key
        if key is None:
            return None
        return positions.get(key)

    def _glide_to_hole(self) -> None:
        square = self._drag_square
        target = self._carried_target()
        if square is None or target is None:
            return
        start = QPoint(self._carry_base) if self._carry_base is not None else QPoint(square.pos())
        self._carry_base = start
        self._carry_serial += 1
        serial = self._carry_serial
        span = target - start

        def value(eased: float) -> None:
            if serial != self._carry_serial:
                return
            self._carry_base = QPoint(
                round(start.x() + span.x() * eased),
                round(start.y() + span.y() * eased),
            )
            self._place_carried()

        Animate(self.driver, TRADE_SLIDE_MS, easings.ease_out, value)

    def _place_carried(self) -> None:
        square = self._drag_square
        target = self._carried_target()
        if square is None or target is None:
            return
        # The carried square is drawn in the hole it would land in, not pinned
        # to the pointer: it glides after the hole, and leans towards the hand.
        base = self._carry_base if self._carry_base is not None else target
        lean = max(-STICK_LEAN_MAX, min(STICK_LEAN_MAX, self._drag_travel * STICK_LEAN_FRACTION))
        square.move(round(base.x() + lean), round(base.y()))

    def end_drag(self, square: Square) -> None:
        key = self._drag_key
        self._drag_square = None
        self._drag_key = None
        self._drag_travel = 0.0
        self._carry_serial += 1
        self._drag_travel = 0.0
        if key is not None:
            target = self._positions().get(key)
            if target is not None:
                self._move_to(square, target)
        self._carry_base = None
        if self._order != self._drag_order:
            self.panel.layout_conf.set_order(self._order)
        self.panel.drag_ended(square)

    # --------------------------------------------------------------- menu rows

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

    # ------------------------------------------------------------------ start

    def play_intro(self) -> None:
        """Slide the bar in from its own edge, once, at startup."""
        distance = -self.height() if self.panel.panel_position == "top" else self.height()
        start = self.driver.now()

        def tick(_dt: float) -> bool:
            t = min(1.0, (self.driver.now() - start) / (BAR_SLIDE_MS / 1000.0))
            value, done = phase_value(easings.ease_out, t)
            self._set_intro_offset(round(distance * (1.0 - value)))
            return not done

        self.driver.add(tick)

    def _set_intro_offset(self, offset: int) -> None:
        if self._start_offset == offset:
            return
        self._start_offset = offset
        if self.panel.panel_position == "top":
            self.move(0, offset)
        else:
            self.move(0, self.panel.height() - self.height() + offset)
