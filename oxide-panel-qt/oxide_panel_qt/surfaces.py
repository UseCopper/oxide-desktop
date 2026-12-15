"""Surfaces that dim what is behind them and take a click anywhere.

A menu, the launcher and the questions are one plate on a screen that the
pointer cannot reach past: a click outside the plate is a click that dismisses
it, not a click on whatever happened to be under it. The window's input mask is
what makes the rest of the screen clickable by the panel, and the plate is what
stays visible.

The motion is the old panel's: a fade on the smoothstep, a slide on the cubic
out on the way in and the cubic in on the way out, both on the shared frame
clock and both finished at 85% of their span.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from . import easings
from .animation import Animate, Driver

MENU_SLIDE = 20
SLIDE_MS = 220


class ShieldedSurface(QWidget):
    def __init__(self, panel, driver: Driver, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.panel = panel
        self.driver = driver
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()
        self._content: QWidget | None = None
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(1.0)
        self._resting = QPoint()
        self._slide = 0
        self._closing = False
        self._move_serial = 0
        self._fade_serial = 0
        # The content size the current effect captured its source at; an
        # invalid size means "never", so the first refresh always rebuilds.
        self._effect_size = QSize()

    # ------------------------------------------------------------- lifecycle

    def is_open(self) -> bool:
        return self.isVisible()

    def prewarm(self) -> None:
        """Pay the first-open cost while nobody is looking.

        A hidden widget tree is not polished, laid out or painted until
        something forces it, so a menu's first open paid for polish, fonts,
        icon decodes and the opacity effect's source capture inside the click
        handler. Polish, size and render the plate once at idle instead. No
        signals, no channel messages: this must not behave like an open.
        """
        if self._content is None:
            return
        self.ensurePolished()
        self._content.ensurePolished()
        layout = self._content.layout()
        if layout is not None:
            self._content.adjustSize()
            layout.activate()
        # One offscreen render: this is the frame that pays the paint, the
        # fonts and the icon decodes — and, with the effect already installed
        # at this size, its source capture.
        self._content.grab()

    def wants_keyboard(self) -> bool:
        return False

    def plate_rect(self) -> QRect:
        return self.content_rect()

    def content(self) -> QWidget | None:
        return self._content

    def content_rect(self) -> QRect:
        """The plate in this surface's coordinates."""
        if self._content is None:
            return QRect()
        return QRect(self._content.pos(), self._content.size())

    def set_content(self, widget: QWidget) -> None:
        self._content = widget
        widget.setGraphicsEffect(self._effect)

    def _refresh_effect(self) -> None:
        """Give the content a fresh effect at its current size.

        Qt caches the effect's source at the size it had when the effect was
        installed. These surfaces are built once and resized when they open, so
        an old effect can leave the part of the plate that grew without a
        source: the plate paints on the left and stops early while its buttons
        carry on. Re-creating it after the resize costs one effect and removes
        that whole class of half-painted popups.

        But only when the size actually changed. The recreation also drops the
        cached source pixmap, and re-rendering a whole never-painted subtree is
        most of what made a menu's *first* open feel slow; re-creating the
        effect on every open re-paid part of it.
        """
        if self._content is None:
            return
        size = self._content.size()
        if self._effect_size == size and self._content.graphicsEffect() is self._effect:
            return
        self._content.setGraphicsEffect(None)
        self._effect = QGraphicsOpacityEffect(self._content)
        self._effect.setOpacity(1.0)
        self._content.setGraphicsEffect(self._effect)
        self._effect_size = size

    def place(self, point: QPoint) -> None:
        self._resting = QPoint(point)
        self._apply_position()

    def _apply_position(self) -> None:
        if self._content is not None:
            self._content.move(self._resting + QPoint(0, self._slide))

    # ------------------------------------------------------------- animation

    def _fade(
        self,
        start: float,
        end: float,
        duration: int,
        curve=easings.ease_in_out,
        on_done=None,
    ) -> None:
        self._fade_serial += 1
        serial = self._fade_serial
        span = end - start

        def value(eased: float) -> None:
            if serial != self._fade_serial:
                return
            self._effect.setOpacity(max(0.0, min(1.0, start + span * eased)))

        def done() -> None:
            if serial != self._fade_serial:
                return
            if on_done is not None:
                on_done()

        Animate(self.driver, duration, curve, value, on_done=done)

    def _move(
        self,
        to_slide: int,
        duration: int,
        curve=easings.ease_out,
        on_done=None,
    ) -> None:
        self._move_serial += 1
        serial = self._move_serial
        start = self._slide
        span = to_slide - start

        def value(eased: float) -> None:
            if serial != self._move_serial:
                return
            self._slide = round(start + span * eased)
            self._apply_position()

        def done() -> None:
            if serial != self._move_serial:
                return
            self._slide = to_slide
            self._apply_position()
            if on_done is not None:
                on_done()

        Animate(self.driver, duration, curve, value, on_done=done)

    def fade_in(self, duration: int = 180) -> None:
        self._closing = False
        self._effect.setOpacity(0.0)
        self._fade(0.0, 1.0, duration, easings.ease_out)

    def fade_out(self, duration: int = 180, on_done=None) -> None:
        self._closing = True
        self._fade(self._effect.opacity(), 0.0, duration, easings.ease_in, on_done)

    def open_at(self) -> None:
        """Show with a fade and the panel's slide in from its edge."""
        self._closing = False
        self._refresh_effect()
        self._effect.setOpacity(0.0)
        self.show()
        self.raise_()
        self.panel.update_mask()
        # Popups are small plates on a full-output transparent window. A full
        # frame on open means a plate resized for this showing cannot inherit
        # stale pixels from whatever was in that part of the window before.
        self._fade(0.0, 1.0, SLIDE_MS, easings.ease_out)
        # Tucked under the bar first, then slid out of it — the old panel's
        # direction on both edges.
        distance = -MENU_SLIDE if self.panel.panel_position == "top" else MENU_SLIDE
        self._slide = distance
        self._apply_position()
        self._move(0, SLIDE_MS, easings.ease_out)

    def close_surface(self, duration: int = SLIDE_MS) -> None:
        if not self.isVisible():
            return
        self._closing = True
        # A surface on its way out accelerates away; that is the old panel's
        # cubic ease-in, not the fade-in played backwards.
        self._fade(
            self._effect.opacity(),
            0.0,
            duration,
            easings.ease_in,
            on_done=self._hidden,
        )
        distance = -MENU_SLIDE if self.panel.panel_position == "top" else MENU_SLIDE
        self._move(distance, duration, easings.ease_in)

    def _hidden(self) -> None:
        self._closing = False
        self.hide()
        self.panel.update_mask()

    # A click that is not on the plate takes the surface back.
    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self.plate_rect().contains(event.position().toPoint()):
            self.dismissed()
        event.accept()

    def reposition(self) -> None:
        """Re-anchor after the output changed size. Nothing by default."""

    def dismissed(self) -> None:
        pass
