"""The preview menu: one app's windows, as cards to pick from.

The menu is painted rather than composed from widgets, because every edge that
matters is arithmetic: the cards' sizes come from the windows' own aspect
ratios, the menu is centred under its square and clamped to the output, and the
pointer hits the same rectangles that were drawn.

What moves is the GTK panel's motion model, ported whole: cells have their own
width and opacity phases, and changing the app while the menu is open is a
five-stage switch (fade the old cards out, wait for the new previews to say how
wide they are, ease the surface to the new width under its square, fade the new
cards in). Everything runs on the panel's 16 ms clock.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from . import easings, theme
from .animation import Driver, phase_value

# Geometry, from the old panel.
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

# Time, from the old panel.
MENU_FADE_MS = 180
CELL_MORPH_MS = 220
CELL_FADE_MS = 140
PREVIEW_REFRESH_MS = 33
REVEAL_FALLBACK_MS = 600
MENU_SLIDE = 10
EXCHANGE_WAIT_TICKS = 12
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


def preview_width(width: int, height: int) -> int:
    """A card's width for a window of this shape: one height, the window's aspect."""
    if width <= 0 or height <= 0:
        return PREVIEW_HEIGHT
    fitted = round(width * PREVIEW_HEIGHT / height)
    return max(PREVIEW_MIN_WIDTH, min(PREVIEW_MAX_CELL, fitted))


def layout_menu(widths: list[int]) -> tuple[QRect, list[QRect]]:
    """Where the cards go, and how big the menu is."""
    placed: list[QRect] = []
    x = MENU_PAD
    seen = 0
    content = 0
    for width in widths:
        if width > 0:
            if seen > 0:
                x += CELL_GAP
                content += CELL_GAP
            seen += 1
            content += width
        placed.append(
            QRect(
                x,
                MENU_PAD + MENU_GAP,
                width,
                PREVIEW_HEIGHT + TITLEBAR_HEIGHT + CELL_BORDER,
            )
        )
        x += width
    surface = QRect(
        0,
        0,
        max(content + MENU_PAD * 2, MENU_PAD * 2),
        PREVIEW_HEIGHT + TITLEBAR_HEIGHT + CELL_BORDER + MENU_PAD * 2 + MENU_GAP,
    )
    return surface, placed


def fit_menu_to_output(surface: QRect, cells: list[QRect], bar_width: int) -> None:
    """Squeeze the row onto the output; never below a readable card."""
    room = bar_width - MENU_EDGE_GAP * 2
    if surface.width() <= room:
        return
    scale = room / surface.width()
    widest = max((cell.width() for cell in cells), default=0)
    if widest * scale < PREVIEW_MIN_WIDTH:
        return
    for cell in cells:
        # Read both before writing either: QRect.setX keeps the right edge,
        # so it silently changes the width a following setWidth would scale.
        x = round(cell.x() * scale)
        width = max(1, round(cell.width() * scale))
        cell.setRect(x, cell.y(), width, cell.height())
    surface.setWidth(room)


def menu_left(icon_center: int, bar_width: int, menu_width: int) -> int:
    furthest = max(bar_width - MENU_EDGE_GAP - menu_width, MENU_EDGE_GAP)
    return max(MENU_EDGE_GAP, min(icon_center - menu_width // 2, furthest))


def _rounded_plate(rect: QRect, above: bool) -> QPainterPath:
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


class Motion:
    GROWING = "growing"
    FADING_IN = "fading-in"
    SETTLED = "settled"
    FADING_OUT = "fading-out"
    SHRINKING = "shrinking"


class Stage:
    IDLE = "idle"
    FADING_OUT = "switch-fade-out"
    EXCHANGING = "switch-exchange"
    WIDENING = "switch-widening"
    FADING_IN = "switch-fade-in"


class Entry:
    __slots__ = (
        "id",
        "title",
        "focused",
        "image",
        "target",
        "start",
        "end",
        "width",
        "alpha",
        "elapsed",
        "motion",
    )

    def __init__(self, window) -> None:
        self.id = window.id
        self.title = window.title
        self.focused = window.focused
        self.image: QImage | None = None
        # A window's shape is known from its preview, so the first guess is one
        # square card; the preview then re-aims it. This is exactly what the old
        # panel did: entries start at nothing and grow, and the width follows the
        # picture the compositor sends.
        self.target = PREVIEW_HEIGHT
        self.width = 0.0
        self.start = 0.0
        self.end = self.full_width()
        self.alpha = 0.0
        self.elapsed = 0.0
        self.motion = Motion.GROWING

    def full_width(self) -> float:
        return float(self.target + CELL_BORDER * 2)

    def snap_to_full(self) -> None:
        full = self.full_width()
        self.width = full
        self.start = full
        self.end = full

    def reaim(self) -> None:
        """Point the width motion at the target without moving the cell."""
        if self.motion in (Motion.FADING_OUT, Motion.SHRINKING):
            return
        if self.motion == Motion.SETTLED:
            self.snap_to_full()
            return
        to = self.full_width()
        eased, _ = phase_value(easings.ease_out, self.elapsed)
        if eased >= 1.0:
            self.start = self.width
        else:
            self.start = (self.width - to * eased) / (1.0 - eased)
        self.end = to

    def on_preview(self, width: int, height: int) -> None:
        target = preview_width(width, height)
        if abs(self.target - target) > 1:
            self.target = target
            self.reaim()


class PreviewMenu(QWidget):
    def __init__(self, panel, driver: Driver) -> None:
        super().__init__(panel)
        self.panel = panel
        self.driver = driver
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()
        self.entries: dict[int, Entry] = {}
        self.order: list[int] = []
        self.key: str | None = None
        self.stage = Stage.IDLE
        self._pending: tuple[str, list, int] | None = None
        self._waited = 0
        self._width_from = 0
        self._width_to = 0
        self._left_from = 0
        self._left_to = 0
        self._width_elapsed = 0.0
        self._width_override: int | None = None
        self._plate = QRect()
        self._cells: list[QRect] = []
        self._hover_cell = -1
        self._hover_close = False
        self._pressed_cell = -1
        self._opacity = 1.0
        self._slide = 0
        self._closing = False
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(1.0)
        self.setGraphicsEffect(self._effect)
        self._last_tick = 0.0
        self._refresh_elapsed = 0.0
        self._reveal_elapsed = 0.0
        self._canvas_ready = False

    # ------------------------------------------------------------- lifecycle

    def is_open(self) -> bool:
        return self.isVisible()

    def morphing(self) -> bool:
        if self.stage != Stage.IDLE:
            return True
        return any(entry.motion != Motion.SETTLED for entry in self.entries.values())

    def open_for(self, square, windows: list) -> None:
        key = square.key
        if self.is_open() and self.key == key:
            self.update_windows(windows, square)
            return
        if self.is_open():
            # A different app: the five-stage switch, exactly as the old panel
            # played it. The outgoing cards fade first; the surface then eases
            # between the two widths before the incoming ones appear.
            self._pending = (key, list(windows), self._icon_center(square))
            self._begin_stage(Stage.FADING_OUT)
            self._wake()
            return
        self.key = key
        self._pending = None
        self._icon_center(square)
        self._build_entries(list(windows), settled=True)
        self.stage = Stage.IDLE
        # The menu does not appear until the first previews do, or 600 ms have
        # gone by: showing it immediately and filling it in afterwards was a
        # frame of empty cards, and the old panel waited rather than flicker.
        self._waiting_for_reveal = True
        self._reveal_started = self.driver.now()
        self._ask_images(wanted=True)
        self._wake()

    def close(self, immediate: bool = False) -> None:
        if getattr(self, "_waiting_for_reveal", False):
            self._waiting_for_reveal = False
            return
        if not self.isVisible():
            return
        self._closing = True
        if immediate:
            self.hide()
            self._opacity = 1.0
            self._effect.setOpacity(1.0)
            self.panel.update_mask()
            self.panel.tooltips_suppressed(False)
            self._closing = False
            return
        start = self._opacity
        end_slide = MENU_SLIDE if self.panel_position() == "top" else -MENU_SLIDE
        start_slide = self._slide
        from .animation import Animate

        Animate(
            self.driver,
            MENU_FADE_MS,
            easings.ease_in,
            lambda value: self._set_slide(round(start_slide + (end_slide - start_slide) * value)),
        )
        self._fade(start, 0.0, MENU_FADE_MS, on_done=self._closed)

    def _closed(self) -> None:
        self.hide()
        self._opacity = 1.0
        self._effect.setOpacity(1.0)
        self._closing = False
        self.panel.update_mask()
        self.panel.tooltips_suppressed(False)

    def update_windows(self, windows: list, square=None) -> None:
        if self.stage != Stage.IDLE:
            if square is not None:
                self._pending = (square.key, list(windows), self._icon_center(square))
            return
        # Keep the entries already on show; aim the survivors, grow the new
        # ones, fade out the ones whose window is gone.
        seen = {window.id for window in windows}
        for identifier in list(self.order):
            entry = self.entries.get(identifier)
            if entry is not None and identifier not in seen:
                entry.motion = Motion.FADING_OUT
                entry.elapsed = 0.0
        order: list[int] = []
        for window in windows:
            entry = self.entries.get(window.id)
            if entry is None:
                entry = Entry(window)
                self.entries[window.id] = entry
            else:
                entry.title = window.title
                entry.focused = window.focused
            if entry.motion == Motion.SETTLED:
                entry.reaim()
            order.append(window.id)
        self.order = order
        for identifier in list(self.entries):
            if identifier not in self.order and self.entries[identifier].motion == Motion.SETTLED:
                # A window that left while the same app stayed open.
                self.entries[identifier].motion = Motion.FADING_OUT
                self.entries[identifier].elapsed = 0.0
                self.order.append(identifier)
        self._ask_images()
        self._wake()

    # --------------------------------------------------------------- switch

    def _begin_stage(self, stage: str) -> None:
        self.stage = stage
        if stage == Stage.FADING_OUT:
            for entry in self.entries.values():
                entry.elapsed = 0.0
        elif stage == Stage.EXCHANGING:
            self._waited = 0
        elif stage == Stage.WIDENING:
            self._width_elapsed = 0.0

    def _swap_in_pending(self) -> None:
        if self._pending is None:
            self.stage = Stage.IDLE
            return
        key, windows, icon_center = self._pending
        self._pending = None
        self.key = key
        self._icon = icon_center
        self._build_entries(windows)
        self._width_to = self._layout_surface().width()

    def _build_entries(self, windows: list, settled: bool = False) -> None:
        self.entries = {
            entry.id: entry
            for entry in self.entries.values()
            if any(window.id == entry.id for window in windows)
        }
        self.order = []
        for window in windows:
            entry = self.entries.get(window.id)
            if entry is None:
                entry = Entry(window)
                self.entries[window.id] = entry
            entry.title = window.title
            entry.focused = window.focused
            entry.snap_to_full()
            entry.alpha = 1.0 if settled else 0.0
            entry.motion = Motion.SETTLED if settled else Motion.SETTLED
            entry.elapsed = 0.0
            self.order.append(window.id)
        self._cells = []
        self._plate = QRect()
        self._ask_images(wanted=True)

    def _all_previews(self) -> bool:
        return all(
            self.entries[identifier].image is not None
            for identifier in self.order
            if identifier in self.entries
        )

    # ---------------------------------------------------------------- layout

    def _icon_center(self, square) -> int:
        self._icon = square.mapTo(self.panel, QPoint(square.width() // 2, 0)).x()
        return self._icon

    def _layout_surface(self) -> QRect:
        widths = [
            max(0, round(self.entries[identifier].width))
            for identifier in self.order
            if identifier in self.entries
        ]
        surface, cells = layout_menu(widths)
        fit_menu_to_output(surface, cells, self.panel.window_size().width())
        if self.panel_position() == "bottom":
            # The gap between the bar and the menu is on the menu's lower edge.
            for cell in cells:
                cell.translate(0, -MENU_GAP)
        self._cells = cells
        return surface

    def _relayout(self) -> None:
        surface = self._layout_surface()
        if self._width_override is not None:
            surface.setWidth(self._width_override)
        left = menu_left(
            getattr(self, "_icon", 0),
            self.panel.window_size().width(),
            surface.width(),
        )
        if self.stage == Stage.WIDENING:
            left = self._left_current
        top = self.panel.bar_rect().bottom() + 1
        above = self.panel.panel_position == "bottom"
        if above:
            top = self.panel.bar_rect().top() - (surface.height() + self._slide)
        else:
            top = self.panel.bar_rect().bottom() + 1 + self._slide
        gap = 0 if above else MENU_GAP
        self._plate = QRect(0, gap, surface.width(), surface.height() - MENU_GAP)
        self.setGeometry(left, top, surface.width(), surface.height())
        if self.isVisible():
            self.panel.update_mask()

    def _cell_at(self, position: QPoint) -> int:
        for index, cell in enumerate(self._cells):
            if cell.width() > 0 and cell.contains(position):
                return index
        return -1

    def _close_at(self, index: int, position: QPoint) -> bool:
        if index < 0 or index >= len(self._cells):
            return False
        cell = self._cells[index]
        close = QRect(
            cell.right() - min(TITLEBAR_HEIGHT, cell.width()),
            cell.top(),
            min(TITLEBAR_HEIGHT, cell.width()),
            TITLEBAR_HEIGHT,
        )
        return close.contains(position)

    # --------------------------------------------------------------- images

    def set_image(self, identifier: int, image: QImage) -> None:
        entry = self.entries.get(identifier)
        if entry is None:
            return
        entry.image = image
        entry.on_preview(image.width(), image.height())
        self._try_reveal()
        self.update()

    def _ask_images(self, wanted: bool = False) -> None:
        if (
            not self.isVisible()
            and not self._closing
            and not getattr(self, "_waiting_for_reveal", False)
        ):
            return
        width, height = REQUEST_SIZE
        for identifier in self.order:
            entry = self.entries.get(identifier)
            if entry is None:
                continue
            flag = 1 if wanted or entry.image is None else 0
            self.panel.channel.send(f"preview\t{identifier}\t{width}\t{height}\t{flag}")

    # -------------------------------------------------------------- the clock

    def _wake(self) -> None:
        self.driver.add(self._tick)

    def _tick(self, dt: float) -> bool:
        if not self.isVisible():
            if not getattr(self, "_waiting_for_reveal", False):
                return False
            self._reveal_elapsed += dt
            self._refresh_elapsed += dt
            if self._refresh_elapsed * 1000.0 >= PREVIEW_REFRESH_MS:
                self._refresh_elapsed = 0.0
                self._ask_images()
            self._try_reveal()
            return True
        stepped = dt > 0
        width_step = dt / (CELL_MORPH_MS / 1000.0)
        fade_step = dt / (CELL_FADE_MS / 1000.0)
        moving = False

        stage = self.stage
        if stage == Stage.FADING_OUT:
            hidden = True
            for identifier in list(self.order):
                entry = self.entries.get(identifier)
                if entry is None:
                    continue
                entry.elapsed = min(1.0, entry.elapsed + fade_step)
                value, done = phase_value(easings.ease_in_out, entry.elapsed)
                entry.alpha = 1.0 - value
                hidden = hidden and (done or entry.alpha <= 0.0)
            if hidden:
                self._swap_in_pending()
                self._begin_stage(Stage.EXCHANGING)
            moving = True
        elif stage == Stage.EXCHANGING:
            self._waited += 1
            if self._all_previews() or self._waited > EXCHANGE_WAIT_TICKS:
                surface = self._layout_surface()
                self._width_from = self._plate.width() + MENU_PAD * 2
                self._width_to = surface.width()
                self._left_from = self.x()
                self._left_to = menu_left(
                    getattr(self, "_icon", 0),
                    self.panel.window_size().width(),
                    self._width_to,
                )
                self._width_override = self._width_from
                self._left_current = self._left_from
                self._begin_stage(Stage.WIDENING)
            moving = True
        elif stage == Stage.WIDENING:
            self._width_elapsed = min(1.0, self._width_elapsed + width_step)
            value, arrived = phase_value(easings.ease_out, self._width_elapsed)
            self._width_override = round(
                self._width_from + (self._width_to - self._width_from) * value
            )
            self._left_current = round(
                self._left_from + (self._left_to - self._left_from) * value
            )
            if arrived:
                self._width_override = None
                self._begin_stage(Stage.FADING_IN)
            moving = True
        elif stage == Stage.FADING_IN:
            up = True
            for identifier in self.order:
                entry = self.entries.get(identifier)
                if entry is None:
                    continue
                entry.elapsed = min(1.0, entry.elapsed + fade_step)
                value, done = phase_value(easings.ease_out, entry.elapsed)
                entry.alpha = value
                up = up and (done or entry.alpha >= 1.0)
            if up:
                self.stage = Stage.IDLE
            else:
                moving = True
        else:
            # Incremental motion: a cell growing in, fading out, shrinking away.
            gone: list[int] = []
            for identifier in list(self.order):
                entry = self.entries.get(identifier)
                if entry is None:
                    continue
                step = (
                    fade_step
                    if entry.motion in (Motion.FADING_IN, Motion.FADING_OUT)
                    else width_step
                )
                entry.elapsed = min(1.0, entry.elapsed + step)
                out, out_done = phase_value(easings.ease_out, entry.elapsed)
                fade_out, fade_done = phase_value(easings.ease_in_out, entry.elapsed)
                fade_in, fade_in_done = phase_value(easings.ease_out, entry.elapsed)
                width_at = entry.start + (entry.end - entry.start) * out
                if entry.motion == Motion.GROWING:
                    entry.width = width_at
                    if out_done:
                        entry.motion = Motion.FADING_IN
                        entry.elapsed = 0.0
                        entry.start = entry.width
                        entry.end = entry.width
                elif entry.motion == Motion.FADING_IN:
                    entry.width = width_at
                    entry.alpha = fade_in
                    if fade_in_done:
                        entry.motion = Motion.SETTLED
                elif entry.motion == Motion.SETTLED:
                    if abs(entry.width - entry.end) > 0.5:
                        entry.motion = Motion.GROWING
                        entry.elapsed = 0.0
                        entry.start = entry.width
                elif entry.motion == Motion.FADING_OUT:
                    entry.alpha = 1.0 - fade_out
                    if fade_done:
                        entry.motion = Motion.SHRINKING
                        entry.elapsed = 0.0
                        entry.start = entry.width
                        entry.end = 0.0
                elif entry.motion == Motion.SHRINKING:
                    entry.width = width_at
                    if out_done:
                        gone.append(identifier)
                if entry.motion != Motion.SETTLED:
                    moving = True
            for identifier in gone:
                self.entries.pop(identifier, None)
                self.order = [item for item in self.order if item != identifier]

        self._relayout()
        if moving or self._closing:
            self.update()

        # The reveal fallback: if the previews never come, the menu still appears
        # after REVEAL_FALLBACK_MS (the cells are already laid out).
        self._reveal_elapsed += dt
        self._refresh_elapsed += dt
        if self._refresh_elapsed * 1000.0 >= PREVIEW_REFRESH_MS:
            self._refresh_elapsed = 0.0
            self._ask_images()
        return moving or stepped or self._closing

    # --------------------------------------------------------------- reveal

    def _try_reveal(self) -> None:
        if not getattr(self, "_waiting_for_reveal", False):
            return
        elapsed = self.driver.now() - self._reveal_started
        if not self._all_previews() and elapsed * 1000.0 < REVEAL_FALLBACK_MS:
            return
        self._reveal()

    def _reveal(self) -> None:
        self._waiting_for_reveal = False
        # Every window on show was open before the click, so there is no arrival
        # to animate: the row is simply there, at its settled widths.
        for identifier in self.order:
            entry = self.entries.get(identifier)
            if entry is None:
                continue
            entry.snap_to_full()
            entry.alpha = 1.0
            entry.motion = Motion.SETTLED
            entry.elapsed = 0.0
        self._opacity = 0.0
        self._effect.setOpacity(0.0)
        self._slide = MENU_SLIDE if self.panel_position() == "top" else -MENU_SLIDE
        self._relayout()
        self.show()
        self.raise_()
        self.panel.update_mask()
        self.panel.tooltips_suppressed(True)
        self._animate_open()

    # ------------------------------------------------------------ open/close

    def _animate_open(self) -> None:
        from .animation import Animate

        start_slide = self._slide

        def moved(value: float) -> None:
            self._slide = round(start_slide * (1.0 - value))
            self._relayout()

        Animate(
            self.driver,
            MENU_FADE_MS,
            easings.ease_out,
            moved,
            on_done=lambda: self._set_slide(0),
        )
        Animate(
            self.driver,
            MENU_FADE_MS,
            easings.ease_in_out,
            self._set_opacity,
        )

    def _slide_value(self) -> int:
        return self._slide

    def _set_slide(self, value: int) -> None:
        self._slide = value
        self._relayout()

    def _set_opacity(self, value: float) -> None:
        self._opacity = value
        self._effect.setOpacity(value)
        if value <= 0.01 and self._closing:
            self._closed()

    def _fade(self, start: float, end: float, duration: int, on_done=None) -> None:
        from .animation import Animate

        span = end - start
        Animate(
            self.driver,
            duration,
            easings.ease_in_out,
            lambda value: self._set_opacity(start + span * value),
            on_done=on_done,
        )

    # ------------------------------------------------------------------ space

    def panel_position(self) -> str:
        return self.panel.panel_position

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
        self._pressed_cell = self._cell_at(event.position().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position().toPoint()
        cell = self._cell_at(position)
        if cell >= 0 and cell == self._pressed_cell and cell < len(self.order):
            identifier = self.order[cell]
            if self._close_at(cell, position):
                self.panel.channel.send(f"close\t{identifier}")
            else:
                self.panel.channel.send(f"focus\t{identifier}")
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
        above = self.panel_position() == "bottom"
        painter.fillPath(_rounded_plate(self._plate, above), theme.bar_colour())
        painter.setPen(QPen(theme.white(theme.MENU_EDGE_ALPHA), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(_rounded_plate(self._plate, above))

        for index, cell in enumerate(self._cells):
            if index >= len(self.order):
                break
            entry = self.entries.get(self.order[index])
            if entry is None or cell.width() <= 0 or entry.alpha <= 0.01:
                continue
            painter.save()
            painter.setOpacity(entry.alpha)
            self._paint_card(
                painter,
                cell,
                entry,
                hover=index == self._hover_cell,
                close_hover=index == self._hover_cell and self._hover_close,
            )
            painter.restore()
        painter.end()

    def _paint_card(
        self,
        painter: QPainter,
        cell: QRect,
        entry: Entry,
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
        if entry.image is not None and not entry.image.isNull():
            image = entry.image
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
        title = metrics.elidedText(entry.title or "", Qt.TextElideMode.ElideRight, budget)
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
                painter.fillRect(close, theme.white(theme.CLOSE_HOVER_FILL_ALPHA))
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
                if entry.focused
                else theme.white(
                    theme.CELL_EDGE_HOVER_ALPHA if hover else theme.CELL_EDGE_ALPHA
                ),
                1,
            )
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(_cell_path(cell))
