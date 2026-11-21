"""The panel's clock.

Every animation in the panel runs here: one 16 ms timer, measured frame time,
and progress computed from a start instant rather than accumulated per tick — a
dropped frame makes an animation *skip*, never run slow, and a long stall (a
modal, a window drag) resumes where it was instead of jumping to the end.

The curves are the GTK panel's: fades use the symmetric smoothstep, movements
use the cubic out on the way in and the cubic in on the way out, and both are
re-parameterised so they *finish* at 85% of their nominal span. That trim is
what the old panel meant by ``phase_value``; it is why a 180 ms fade reads as
settled before the 180 ms is up.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from . import easings

TICK_MS = 16
MAX_STEP = 0.1  # a stalled frame is one frame, not a jump


def phase_value(curve: Callable[[float], float], t: float) -> tuple[float, bool]:
    """The curve's value at ``t``, and whether the phase has run out."""
    t = max(0.0, min(1.0, t))
    return curve(min(1.0, t / easings.PHASE_END)), t >= 1.0


class Driver(QObject):
    """One timer for everything that moves."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._step)
        self._last = time.monotonic()
        self._items: list[Callable[[float], bool]] = []
        self._running = False

    def now(self) -> float:
        return time.monotonic()

    def add(self, callback: Callable[[float], bool]) -> None:
        """Run ``callback(dt_seconds)`` each frame until it returns False."""
        self._items.append(callback)
        if not self._running:
            self._running = True
            self._last = time.monotonic()
            self._timer.start()

    def _step(self) -> None:
        now = time.monotonic()
        dt = min(MAX_STEP, max(0.0, now - self._last))
        self._last = now
        alive: list[Callable[[float], bool]] = []
        for callback in self._items:
            try:
                if callback(dt):
                    alive.append(callback)
            except Exception:  # noqa: BLE001 - one broken animation cannot stall the panel
                continue
        self._items = alive
        if not self._items:
            self._running = False
            self._timer.stop()


class Animate:
    """A timed value with the panel's curves."""

    def __init__(
        self,
        driver: Driver,
        duration_ms: float,
        curve: Callable[[float], float],
        on_value: Callable[[float], None],
        on_done: Callable[[], None] | None = None,
        token: Callable[[], object] | None = None,
        token_value: object = None,
    ) -> None:
        self._driver = driver
        self._duration = max(1.0, duration_ms) / 1000.0
        self._curve = curve
        self._on_value = on_value
        self._on_done = on_done
        self._token = token
        self._token_value = token_value
        self._started = driver.now()
        self._finished = False
        driver.add(self._tick)

    def _stale(self) -> bool:
        return self._token is not None and self._token() != self._token_value

    def _tick(self, _dt: float) -> bool:
        if self._finished:
            return False
        if self._stale():
            self._finished = True
            return False
        elapsed = self._driver.now() - self._started
        t = min(1.0, elapsed / self._duration)
        value, done = phase_value(self._curve, t)
        self._on_value(value)
        if done:
            self._finished = True
            if self._on_done is not None:
                self._on_done()
            return False
        return True

    def stop(self) -> None:
        self._finished = True
