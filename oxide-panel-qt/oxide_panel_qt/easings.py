"""Small maths shared by every animation.

The panel's fades all run on the frame clock; these are the curves. They are
the same three the compositor uses for its own transitions, re-parametrised so
they *finish* at 85% of their nominal span and the last 15% is the settle.
"""

from __future__ import annotations

PHASE_END = 0.85


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def ease_in(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t**3


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def phase(t: float) -> float:
    """The curve's share of a span that has already played 100% by PHASE_END."""
    return max(0.0, min(1.0, t / PHASE_END))


def lerp(start: float, end: float, t: float) -> float:
    return start + (end - start) * t
