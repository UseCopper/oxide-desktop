"""A page that has a place in the sidebar but no backend yet."""

from __future__ import annotations

from .. import widgets
from .base import Page


class PlaceholderPage(Page):
    def __init__(
        self,
        title: str,
        icon_name: str,
        keywords: tuple[str, ...] = (),
    ) -> None:
        super().__init__(title, icon_name, keywords)
        self.add(
            widgets.Notice(
                "Not available yet",
                "This page has no backend yet.",
                "info",
                "info",
            )
        )
