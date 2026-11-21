"""Surfaces that dim what is behind them and take a click anywhere.

A menu, the launcher and the questions are one plate on a screen that the
pointer cannot reach past: a click outside the plate is a click that dismisses
it, not a click on whatever happened to be under it. The window's input mask is
what makes the rest of the screen clickable by the panel, and the plate is what
stays visible.

`ShieldedSurface` is the common part: a transparent widget the size of the
output, a plate somewhere on it, and a dismissal when the plate was not what
was clicked.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QRect, Qt, QVariantAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget


class ShieldedSurface(QWidget):
    def __init__(self, panel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.panel = panel
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()
        self._content: QWidget | None = None
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(1.0)
        self._resting = QPoint()
        self._slide = 0
        self._closing = False
        self._fade_animation = QVariantAnimation(self)
        self._fade_animation.valueChanged.connect(self._fade_changed)
        self._slide_animation = QVariantAnimation(self)
        self._slide_animation.valueChanged.connect(self._slide_changed)

    # ------------------------------------------------------------- lifecycle

    def is_open(self) -> bool:
        return self.isVisible()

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

    def place(self, point: QPoint) -> None:
        self._resting = point
        self._apply_position()

    def _apply_position(self) -> None:
        if self._content is not None:
            self._content.move(self._resting + QPoint(0, self._slide))

    def fade_in(self, duration: int = 180) -> None:
        """Fade the plate in from nothing, without moving it."""
        self._closing = False
        self._effect.setOpacity(0.0)
        self._animate_fade(0.0, 1.0, duration, QEasingCurve.Type.InOutQuad)

    def fade_out(self, duration: int = 180) -> None:
        self._closing = True
        self._animate_fade(self._effect.opacity(), 0.0, duration, QEasingCurve.Type.InOutQuad)

    def open_at(self) -> None:
        """Show the surface with a fade and a small slide in."""
        self._closing = False
        self._effect.setOpacity(0.0)
        self.show()
        self.raise_()
        self.panel.update_mask()
        self._animate_fade(0.0, 1.0, 180, QEasingCurve.Type.InOutQuad)
        distance = 8 if self.panel.panel_position == "top" else -8
        self._slide = distance
        self._apply_position()
        self._animate_slide(distance, 0, 180, QEasingCurve.Type.OutCubic)

    def close_surface(self, duration: int = 180) -> None:
        if not self.isVisible():
            return
        self._closing = True
        self._animate_fade(self._effect.opacity(), 0.0, duration, QEasingCurve.Type.InOutQuad)
        self._animate_slide(0, 8 if self.panel.panel_position == "top" else -8, duration, QEasingCurve.Type.InCubic)

    def _animate_fade(self, start: float, end: float, duration: int, curve) -> None:
        self._fade_animation.stop()
        self._fade_animation.setDuration(duration)
        self._fade_animation.setStartValue(start)
        self._fade_animation.setEndValue(end)
        self._fade_animation.setEasingCurve(curve)
        self._fade_animation.start()

    def _fade_changed(self, value) -> None:
        self._effect.setOpacity(max(0.0, min(1.0, float(value))))
        if self._closing and float(value) <= 0.01:
            self._closing = False
            self.hide()
            self.panel.update_mask()

    def _animate_slide(self, start: int, end: int, duration: int, curve) -> None:
        self._slide_animation.stop()
        self._slide_animation.setDuration(duration)
        self._slide_animation.setStartValue(start)
        self._slide_animation.setEndValue(end)
        self._slide_animation.setEasingCurve(curve)
        self._slide_animation.start()

    def _slide_changed(self, value) -> None:
        self._slide = int(value)
        self._apply_position()

    # A click that is not on the plate takes the surface back.
    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        from .app import debug

        debug(f"{type(self).__name__} press at {event.position().toPoint()}")
        if not self.plate_rect().contains(event.position().toPoint()):
            self.dismissed()
        event.accept()

    def dismissed(self) -> None:
        pass
