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

from PySide6.QtCore import QDateTime, QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPalette,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import config, desktop, easings, images, theme
from .animation import Animate, Driver, phase_value
from .tray import TRAY_SIZE, TrayRow

SQUARE_SIZE = 36
TASK_GAP = 2
STATUS_ICON_SIZE = 20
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
# A Wayland window can reach the panel's window list one snapshot before its
# app id does — and a toolkit may change that id again. Holding every brand-new
# key for a moment lets the final key arrive before a square is created, so a
# temporary key cannot push the row along and then pull it back.
ARRIVAL_GRACE_MS = 300

LAUNCHER_GLYPH = "apps.svg"


def stick_lean(travel: float) -> float:
    """How far the carried square leans, in the direction of the hand."""
    return max(-STICK_LEAN_MAX, min(STICK_LEAN_MAX, travel * STICK_LEAN_FRACTION))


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
            entry = desktop.lookup(self.key)
            return entry.label() if entry is not None else "Not running"
        if count == 1:
            title = self.windows[0].title
            if title:
                return title
            return "Window" if self.key.startswith("#") else self.key
        return f"{count} windows"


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
        path.addRect(rect)

        if self.windows and any(window.focused for window in self.windows):
            painter.fillPath(path, self.bar.panel.accent.rgba(theme.TASK_FOCUSED_ALPHA))
        elif self._hover or self._dragging:
            painter.fillPath(path, theme.white(theme.TASK_HOVER_ALPHA))
        painter.setPen(theme.white(0.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        icon = self._ensure_icon()
        if icon is not None and not icon.isNull():
            # With dots the icon shares the height with the indicator row; with
            # none it sits in the middle of the square, exactly as the GTK panel
            # did when its dots widget was hidden.
            if self.windows:
                top = (self.height() - INDICATOR_HEIGHT - icon.height()) // 2
            else:
                top = (self.height() - icon.height()) // 2
            painter.drawPixmap((self.width() - icon.width()) // 2, max(0, top), icon)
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
        # The indicator row is the bottom six pixels of the 34px content box,
        # centred there: dots on the row's centre line, a short bar when they
        # will not fit. This is the old panel's drawing, to the pixel.
        centre_y = self.height() - INDICATOR_HEIGHT + 1
        pitch = DOT_SIZE + DOT_GAP
        total = count * DOT_SIZE + (count - 1) * DOT_GAP
        if total > self.width() - 8:
            line_width = self.width() - 8
            painter.drawRect(QRectF((self.width() - line_width) / 2, centre_y - 1, line_width, 2))
        else:
            x = (self.width() - total) / 2
            for _ in range(count):
                painter.drawRect(
                    QRectF(x, centre_y - DOT_SIZE / 2, DOT_SIZE, DOT_SIZE)
                )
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


class TabularTimeLabel(QLabel):
    """Draw the time in even, fixed-width cells, in the bar's own font.

    Digits occupy the width of `0`, colons and letters their own widths, so
    the time reads naturally. The whole string is centred in the clock's slot.
    """

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        metrics = QFontMetrics(self.font())
        digit = metrics.horizontalAdvance("0")
        colon = metrics.horizontalAdvance(":")
        text = self.text()
        widths = [
            colon if character == ":"
            else metrics.horizontalAdvance(character) if not character.isdigit()
            else digit
            for character in text
        ]
        x = (self.width() - sum(widths)) / 2
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        for character, width in zip(text, widths):
            # A float rect, not truncated ints: the centred start is often a
            # half pixel, and truncating it shifted the whole string left.
            painter.drawText(
                QRectF(x, 0, width, self.height()),
                Qt.AlignmentFlag.AlignCenter,
                character,
            )
            x += width
        painter.end()


class StatusGlyphs(QWidget):
    """The status row as a plain widget, not a button.

    It still opens the quick menu on a click, but it carries no button frame —
    the frame belongs to the connected plate around it.
    """

    def __init__(self, panel, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("QuickButton")
        self.panel = panel
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )
        self.setToolTip("Quick settings")
        self._pixmap = QPixmap()

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.setFixedWidth(pixmap.width() + 16)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        if self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.drawPixmap(
            (self.width() - self._pixmap.width()) // 2,
            (self.height() - self._pixmap.height()) // 2,
            self._pixmap,
        )
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            event.accept()
            return
        opener = getattr(self.panel, "open_quick_settings", None)
        if opener is not None:
            opener()
        event.accept()


class StatusCluster(QWidget):
    """The right edge: a hairline, the status glyphs, a hairline, the clock.

    Not a plate of its own: these sit directly on the bar, divided by
    hairlines, so the bar reads as one strip rather than a widget inside a
    widget.
    """

    def __init__(self, panel, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("StatusCluster")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.leading = QFrame(self)
        self.leading.setObjectName("StatusDivider")
        self.leading.setFixedWidth(1)
        self.glyphs = StatusGlyphs(panel, self)
        divider = QFrame(self)
        divider.setObjectName("StatusDivider")
        divider.setFixedWidth(1)
        self.clock = ClockButton(self)
        layout.addWidget(self.leading)
        layout.addWidget(self.glyphs)
        layout.addWidget(divider)
        layout.addWidget(self.clock)


class ClockButton(QPushButton):
    """The time, in a box whose width never changes.

    The format comes from the settings app (12/24-hour, with or without
    seconds). The slot is fixed-width, so only the format changes its size.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ClockButton")
        self.setFlat(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # A QPushButton is Fixed vertically by default, so in the bar's row it
        # would sit at its 30px hint with empty strips above and below and the
        # hover fill would not reach the bar's edges.
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )
        self.use_24h = False
        self.show_seconds = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(0)
        self.time_label = TabularTimeLabel(self)
        self.time_label.setObjectName("ClockTime")
        self.time_label.setAlignment(
            Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
        )
        # The label covers most of the button; without this the button loses
        # its hover state whenever the pointer is over the text, so the hover
        # fill looked like it only covered the edges.
        self.time_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        layout.addWidget(self.time_label)
        self.configure(False, False)

    def configure(self, use_24h: bool, show_seconds: bool) -> None:
        """Set the format and resize the slot for its widest possible text."""
        self.use_24h = use_24h
        self.show_seconds = show_seconds
        template = ("88:88:88" if show_seconds else "88:88")
        if not use_24h:
            template += " AP"
        # Measure with the label's font, not the button's: the stylesheet can
        # give them different weights, and it is the label that paints.
        self.time_label.ensurePolished()
        time_width = QFontMetrics(self.time_label.font()).horizontalAdvance(template) + 4
        self.time_label.setFixedWidth(time_width)
        self.setFixedWidth(time_width + 16)

    def set_now(self, now: QDateTime) -> None:
        if self.use_24h:
            fmt = "HH:mm:ss" if self.show_seconds else "HH:mm"
        else:
            fmt = "h:mm:ss AP" if self.show_seconds else "h:mm AP"
        self.time_label.setText(now.toString(fmt))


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
        try:
            from oxide_settings import power

            has_battery = power.battery() is not None
        except Exception:  # noqa: BLE001 - no model, no battery row
            has_battery = False
        self._battery_present = has_battery
        # Until the live monitor reports, do not invent radios the machine
        # may not have; the first status read fills these in.
        self._wifi_present = False
        self._volume_present = False
        self._wifi_icon = "wifi-off.svg"
        self._volume_icon = "volume.svg"
        self._status = StatusCluster(self.panel, self)
        self.tray = TrayRow(self.panel, self)
        self._quick_button = self._status.glyphs
        self._refresh_status_icon()
        self._clock = self._status.clock
        self._clock.setToolTip("Calendar")
        if hasattr(self.panel, "open_calendar"):
            self._clock.clicked.connect(self.panel.open_calendar)
        self._position_serial: dict[str, int] = {}
        self._alpha_serial: dict[str, int] = {}
        self._press_square: Square | None = None
        self._drag_square: Square | None = None
        self._drag_order: list[str] = []
        self._drag_key: str | None = None
        self._drag_slot = 0
        self._drag_pointer_x = 0.0
        # Where the hole last gave way, for the give-way hysteresis, and the
        # pointer position the lean is measured from. They are separate: the
        # lean is signed (left is left), the give-way is a distance.
        self._drag_last_gap_x = 0.0
        self._drag_stick_ref = 0.0
        self._carry_base: QPoint | None = None
        self._carry_serial = 0
        self._slot_change_serial = 0
        self._slot_busy = False
        self._relayout_after_slot = False
        self._pending_new: set[str] = set()
        self._pending_override: set[str] = set()
        self._pending_timer = QTimer(self)
        self._pending_timer.setSingleShot(True)
        self._pending_timer.setInterval(ARRIVAL_GRACE_MS)
        self._pending_timer.timeout.connect(self._accept_pending)
        self._entered = False
        self._start_offset = 0
        self._intro_active = False
        self._intro_serial = 0
        self._sent_dock: str | None = None
        self._first_population = True
        self.setProperty("position", panel.panel_position)
        self._clock_width = 0
        self._right_width = 0
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start()
        self._tick_clock()

    # -------------------------------------------------------------- helpers

    def _refresh_status_icon(self) -> None:
        self._quick_button.set_pixmap(
            images.status_pixmap(
                STATUS_ICON_SIZE,
                self._battery_present,
                self._wifi_icon if self._wifi_present else None,
                self._volume_icon if self._volume_present else None,
            )
        )
        # The glyph strip's width changes when hardware appears or leaves;
        # keep it pinned to the right edge in the same frame, not at the next
        # clock tick.
        if hasattr(self, "tray") and hasattr(self, "_clock"):
            self._place_right()

    def apply_status(self, state: dict) -> None:
        """Apply a bar status read in one repaint.

        The live monitor calls this whether or not the quick menu is open, so
        the glyphs follow the machine all the time. Missing keys keep the
        current value, which lets a test or a partial read update one part.
        """
        wanted = (
            bool(state.get("wifi_available", self._wifi_present)),
            str(state.get("wifi_icon", self._wifi_icon)),
            bool(state.get("sound_available", self._volume_present)),
            str(state.get("volume_icon", self._volume_icon)),
            bool(state.get("battery_present", self._battery_present)),
        )
        current = (
            self._wifi_present,
            self._wifi_icon,
            self._volume_present,
            self._volume_icon,
            self._battery_present,
        )
        if wanted == current:
            return
        (
            self._wifi_present,
            self._wifi_icon,
            self._volume_present,
            self._volume_icon,
            self._battery_present,
        ) = wanted
        self._refresh_status_icon()

    def set_wifi_icon(self, name: str) -> None:
        """Follow the radio: full, weaker, or crossed out when disconnected."""
        if name == self._wifi_icon:
            return
        self._wifi_icon = name
        self._refresh_status_icon()

    def set_volume_icon(self, name: str) -> None:
        """Follow the sound server: silent, quiet, or louder."""
        if name == self._volume_icon:
            return
        self._volume_icon = name
        self._refresh_status_icon()

    def set_battery_present(self, present: bool) -> None:
        """The battery glyph is only on the bar while one exists."""
        if present == self._battery_present:
            return
        self._battery_present = present
        self._refresh_status_icon()

    def set_wifi_present(self, present: bool) -> None:
        """No Wi-Fi hardware, no Wi-Fi glyph."""
        if present == self._wifi_present:
            return
        self._wifi_present = present
        self._refresh_status_icon()

    def set_volume_present(self, present: bool) -> None:
        """No sound server, no volume glyph."""
        if present == self._volume_present:
            return
        self._volume_present = present
        self._refresh_status_icon()

    def set_tray_items(self, trays: list) -> None:
        """The compositor's tray list arrived; rebuild the row."""
        self.tray.set_items(trays)

    def is_launcher(self, square: Square) -> bool:
        return square is self._launcher

    def square_for(self, key: str) -> Square | None:
        return self._squares.get(key)

    def _accept_pending(self) -> None:
        """The grace period is over: brand-new keys may join the bar now."""
        pending = set(self._pending_new)
        self._pending_new.clear()
        if not pending:
            return
        self._pending_override |= pending
        self.panel.bar.sync(self.panel.windows)

    # ---------------------------------------------------------------- clock

    def _tick_clock(self) -> None:
        # Time only: the date lives in the calendar. The format is configurable
        # in Settings and picked up on the next tick, with a width change only
        # when the format itself changes.
        use_24h, seconds = config.clock_format()
        if (self._clock.use_24h, self._clock.show_seconds) != (use_24h, seconds):
            self._clock.configure(use_24h, seconds)
        self._clock.set_now(QDateTime.currentDateTime())
        self._place_right()

    def _place_right(self) -> None:
        # Glyphs and clock sit directly on the bar, divided by hairlines (one
        # on each side of the status glyphs), so only this strip needs moving.
        width = 1 + self._quick_button.width() + 1 + self._clock.width()
        x = self.width() - width
        self._status.setGeometry(x, 0, width, self.height())
        tray_width = sum(glyph.width() for glyph in self.tray.glyphs)
        if not self.tray.arrow.isHidden():
            tray_width += self.tray.arrow.width()
        tray_height = min(TRAY_SIZE + 4, self.height())
        gap = 4
        self.tray.setGeometry(
            x - gap - tray_width, (self.height() - tray_height) // 2,
            tray_width, tray_height,
        )
        self._clock_width = self._clock.width()
        self._right_width = width + gap + tray_width
        self._send_dock_positions()

    # ---------------------------------------------------------------- sync

    def sync(self, windows: list) -> None:
        """Bring the squares in line with the compositor's window list.

        A diff, not a rebuild: a square mid-click must not be replaced under
        the press, and squares that only changed their dots should stay put.
        """
        groups: dict[str, Group] = {}
        override = set(self._pending_override)
        self._pending_override.clear()
        still_pending: set[str] = set()
        for window in windows:
            key = window.app_id.strip() if window.app_id and window.app_id.strip() else f"#{window.id}"
            if key not in self._squares and key not in override:
                # Hold every brand-new key back for one grace period. A window
                # often arrives with no app id, or with one that changes on the
                # next commit; making a square for the temporary key first
                # opened a slot beside it and then closed it again, and the
                # real app looked like it never arrived.
                still_pending.add(key)
                if key not in self._pending_new:
                    self._pending_new.add(key)
                    self._pending_timer.start()
                continue
            group = groups.get(key)
            if group is None:
                group = Group(key)
                groups[key] = group
            group.windows.append(window)
        self._pending_new &= still_pending

        running = list(groups.keys())
        pinned = self.panel.layout_conf.pinned_without_windows(running)
        # The old panel put pinned-but-idle apps into the same group list as the
        # running ones and sorted *that* by the remembered order. Appending them
        # afterwards moved every pin behind every running app.
        for key in pinned:
            groups.setdefault(key, Group(key))
        ordered = self.panel.layout_conf.arrange(running + pinned)

        previous = list(self._order)
        self._groups = groups
        self._order = ordered

        # A drag owns the row: its squares are where the hand put them, and a
        # change closing a slot under it would move the thing being measured.
        dragging = self._drag_square is not None
        arrivals = [key for key in ordered if key not in self._squares]
        # At startup the bar is already sliding in; the apps that were open
        # before the panel started are not arriving during use. Fading them in
        # as well made the icons look disabled and delayed the whole row for no
        # reason. Put them in place once, then animate real arrivals normally.
        instant = bool(arrivals) and (self._intro_active or self._first_population)
        if instant:
            self._first_population = False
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
                square.alpha = 1.0 if dragging or instant else 0.0
                final = self._positions().get(key)
                if final is not None:
                    square.move(final)
                square.show()
            square.set_group(list(groups[key].windows))
        if instant:
            arrivals = []

        if dragging:
            self._settle_positions()
        elif arrivals or departing:
            if self._slot_busy:
                # The row is already moving; finish that before measuring another
                # one against it. This is a batch in everything but name.
                self._settle_positions()
            self._start_slot_change(arrivals, departing, previous)
        elif self._slot_busy:
            # A snapshot that changed nothing (a focus change, a title) must not
            # snap the row to its final places under an animation that is still
            # playing. That was what cut arrivals and departures short.
            pass
        else:
            self._relayout(animate=False)
        self._send_dock_positions()

    # --------------------------------------------------------- slot changes

    def _start_slot_change(
        self,
        arrivals: list[str],
        departing: list[tuple[str, Square]],
        previous: list[str],
    ) -> None:
        """Animate every square a snapshot added or removed, not just one.

        A batch used to settle instantly. That is why an arrival sometimes had
        no animation at all: an app launch can produce more than one list
        change in the snapshot that announces it.
        """
        self._slot_change_serial += 1
        serial = self._slot_change_serial
        self._slot_busy = True
        target_order = list(self._order)

        if departing:
            # Keep the old row shape while departing squares fade. The list
            # has already moved on (`_order` is the new one); putting the
            # previous order back is what stops the neighbours closing over a
            # square that is still on screen.
            self._order = list(previous)
            self._relayout(animate=False)
            remaining = [len(departing)]

            def one_faded() -> None:
                if serial != self._slot_change_serial:
                    return
                remaining[0] -= 1
                if remaining[0] > 0:
                    return
                for key, square in departing:
                    square.hide()
                    square.deleteLater()
                    self._squares.pop(key, None)
                self._order = target_order
                self._relayout(animate=True)
                self._reveal_arrivals(arrivals, serial)

            for _key, square in departing:
                self._fade_square(square, to=0.0, on_done=one_faded)
            return

        # No departures: the row slides into its new shape while the newcomers
        # are still invisible, and they fade up as that opening finishes.
        self._relayout(animate=True)
        self._reveal_arrivals(arrivals, serial)

    def _reveal_arrivals(self, arrivals: list[str], serial: int) -> None:
        squares = [
            square
            for key in arrivals
            if (square := self._squares.get(key)) is not None
        ]
        for square in squares:
            square.alpha = 0.0
            square.update()
        if not squares:
            self._delay(SLOT_SLIDE_MS, serial, self._end_slot_change)
            return

        remaining = [len(squares)]

        def one_faded() -> None:
            if serial != self._slot_change_serial:
                return
            remaining[0] -= 1
            if remaining[0] == 0:
                self._end_slot_change(serial)

        def start() -> None:
            for square in squares:
                self._fade_square(square, to=1.0, on_done=one_faded)

        # Fade in over the last half of the slot opening, not after it: waiting
        # for the whole slide left a visible empty slot and then a pop.
        self._delay(SLOT_SLIDE_MS // 2, serial, start)

    def _end_slot_change(self, serial: int | None = None) -> None:
        # A superseded change's fade can finish after the next one has started;
        # it must not clear a flag that now belongs to the newer change.
        if serial is not None and serial != self._slot_change_serial:
            return
        self._slot_busy = False
        if self._relayout_after_slot:
            self._relayout_after_slot = False
            self._relayout(animate=False)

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
        self._slot_busy = False
        self._relayout_after_slot = False
        for key in self._order:
            square = self._squares.get(key)
            if square is not None:
                square.alpha = 1.0
                square.update()
        self._relayout(animate=False)
        self._send_dock_positions()

    # -------------------------------------------------------------- geometry

    def _positions(self) -> dict[str, QPoint]:
        positions: dict[str, QPoint] = {}
        x = BAR_PADDING + self._launcher.width() + 8 + TASK_MARGIN
        available = self.width()
        for key in self._order:
            if x + SQUARE_SIZE > available - self._right_width - 8:
                break
            positions[key] = QPoint(x, max(0, (self.height() - SQUARE_SIZE) // 2))
            x += SQUARE_SIZE + TASK_GAP
        return positions

    def reset_dock_positions(self) -> None:
        """Forget the last sent dock map after a reconnect; send it again."""
        self._sent_dock = None

    def _send_dock_positions(self) -> None:
        """Tell the compositor where each app's square is.

        Minimize aims at this point instead of the middle of the bar, so a
        window shrinks towards its own icon like it does on macOS. Called from
        the once-a-second clock tick, so an unchanged row is not re-sent.
        """
        channel = getattr(self.panel, "channel", None)
        if channel is None:
            return
        positions = self._positions()
        fields: list[str] = []
        for key in self._order:
            if key.startswith("#"):
                continue  # session-only key, never reused next time
            position = positions.get(key)
            if position is None:
                continue
            identifier = key.replace("\t", " ").replace("\n", " ")
            fields.extend(
                (
                    identifier,
                    str(position.x() + SQUARE_SIZE // 2),
                    str(position.y() + SQUARE_SIZE // 2),
                )
            )
        frame = "\t".join(["dock", str(len(fields) // 3), *fields])
        if frame == self._sent_dock:
            return
        self._sent_dock = frame
        channel.send(frame)

    def _relayout(self, animate: bool = False) -> None:
        bar_height = self.height()
        # A snap supersedes any slide already in flight. Without this the
        # animation's next tick would move the square back towards the old
        # slot after the snap had already put it at the new one.
        if not animate:
            for key in self._squares:
                self._position_serial[key] = self._position_serial.get(key, 0) + 1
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
        self._place_right()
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

    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        # The bar is a safe zone for an open preview: moving off a square onto
        # the bar's own background keeps the menu, as it did in the old panel.
        self.panel.pointer_entered_panel()
        super().enterEvent(event)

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
        self._drag_last_gap_x = self._drag_pointer_x
        self._drag_stick_ref = self._drag_pointer_x
        self._carry_base = QPoint(square.pos())
        square.raise_()
        self.panel.drag_started(square)
        self._place_carried()

    def drag_moved(self, global_pos: QPoint) -> None:
        if self._drag_square is None:
            return
        pointer = self.mapFromGlobal(global_pos).x()
        self._drag_pointer_x = pointer
        # Trade slots only after the hand has gone STICK_GIVE past the point
        # where the hole last moved: a pointer jittering on a boundary must not
        # shuffle the row. The distance is signed in the lean below, but this
        # side is a distance in either direction.
        target = self._slot_under(pointer)
        moved = False
        if target != self._drag_slot and abs(pointer - self._drag_last_gap_x) >= STICK_GIVE:
            # Keep the place it was drawn, lean and all, so the glide to the
            # new hole starts where the square actually is rather than snapping
            # back to the old slot first.
            if self._drag_square is not None:
                self._carry_base = QPoint(self._drag_square.pos())
            self._trade(self._drag_slot, target)
            self._drag_last_gap_x = pointer
            self._drag_stick_ref = pointer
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
        # Signed: travelling left leans left, travelling right leans right.
        lean = stick_lean(self._drag_pointer_x - self._drag_stick_ref)
        square.move(round(base.x() + lean), round(base.y()))

    def end_drag(self, square: Square) -> None:
        key = self._drag_key
        self._drag_square = None
        self._drag_key = None
        self._drag_pointer_x = 0.0
        self._drag_last_gap_x = 0.0
        self._drag_stick_ref = 0.0
        self._carry_serial += 1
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
            if len(windows) == 1:
                rows.append(("quit", "Quit window", "close.svg", "asset"))
            else:
                rows.append(("quit", "Quit all windows", "clear-all.svg", "asset"))
        if desktop.is_app_id(square.key):
            pinned = self.panel.layout_conf.is_pinned(square.key)
            rows.append(
                (
                    "unpin" if pinned else "pin",
                    "Unpin from panel" if pinned else "Pin to panel",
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
        self._intro_serial += 1
        serial = self._intro_serial
        self._intro_active = True
        # Tuck it away before the first frame. The panel does its service setup
        # before the event loop turns, so waiting for the first tick to move the
        # bar could show it at its resting place first, then jump it off the
        # edge and slide it in again.
        self._set_intro_offset(distance)
        start: float | None = None

        def tick(_dt: float) -> bool:
            nonlocal start
            if serial != self._intro_serial:
                return False
            if start is None:
                # Start the clock on the first frame, not when this was
                # scheduled: a slow startup used to outlast the whole intro,
                # so it finished before it was ever drawn.
                start = self.driver.now()
                self._set_intro_offset(distance)
                return True
            t = min(1.0, (self.driver.now() - start) / (BAR_SLIDE_MS / 1000.0))
            value, done = phase_value(easings.ease_out, t)
            self._set_intro_offset(round(distance * (1.0 - value)))
            if done:
                self._intro_active = False
            return not done

        self.driver.add(tick)

    def play_outro(self) -> None:
        """Slide the bar back out of its edge when the session leaves.

        The startup slide is an ease-out from off-screen to rest; this is
        that same motion played backwards — an ease-in from rest back to the
        edge — so the panel leaves the way it arrived.
        """
        distance = -self.height() if self.panel.panel_position == "top" else self.height()
        self._intro_serial += 1
        serial = self._intro_serial
        start: float | None = None

        def tick(_dt: float) -> bool:
            nonlocal start
            if serial != self._intro_serial:
                return False
            if start is None:
                start = self.driver.now()
                return True
            t = min(1.0, (self.driver.now() - start) / (BAR_SLIDE_MS / 1000.0))
            value, done = phase_value(easings.ease_in, t)
            self._set_intro_offset(round(distance * value))
            if done:
                self._intro_active = False
            return not done

        self.driver.add(tick)

    def cancel_outro(self) -> None:
        """Bring the bar back when a shutdown turns out to be refused."""
        self._intro_serial += 1
        self._intro_active = False
        self._set_intro_offset(0)

    def _set_intro_offset(self, offset: int) -> None:
        if self._start_offset == offset:
            return
        self._start_offset = offset
        if self.panel.panel_position == "top":
            self.move(0, offset)
        else:
            self.move(0, self.panel.height() - self.height() + offset)
        # The panel's input region is the bar's rectangle. A snapshot can arrive
        # during the intro and publish a region for the bar's temporary
        # position; without following the move, the finished bar would sit
        # under a region that had slid away with it and nothing would be
        # clickable.
        self.panel.update_mask()
