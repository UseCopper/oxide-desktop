"""Common page base.

The widget kit owns the page container; this module is the name pages import so
that a page module does not need to know where the base lives.
"""

from __future__ import annotations

from ..widgets import Page

__all__ = ["Page"]
