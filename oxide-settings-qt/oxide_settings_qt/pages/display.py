from __future__ import annotations

from PySide6.QtGui import QGuiApplication

from .. import widgets
from .base import Page


class DisplayPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Display",
            "display",
            keywords=("display", "monitor", "resolution", "refresh", "scaling"),
        )
        self.group = widgets.Group("Monitors")
        self.add(self.group)
        self.add(
            widgets.Notice(
                "Display modes",
                "Resolution and refresh rate are chosen by the compositor. "
                "This page reports what each connected display is using.",
                "info",
            )
        )

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.group.clear()
        screens = QGuiApplication.screens()
        if not screens:
            self.group.add(widgets.EmptyState("No displays", "display"))
            return

        window = self.window()
        current = window.screen() if window is not None else None
        for index, screen in enumerate(screens):
            name = " ".join(
                value for value in (screen.manufacturer(), screen.model()) if value
            ).strip()
            name = name or screen.name() or f"Display {index + 1}"
            geometry = screen.geometry()
            details = [f"{geometry.width()} × {geometry.height()}"]
            refresh = screen.refreshRate()
            if refresh:
                details.append(f"{refresh:g} Hz")
            details.append(f"{screen.devicePixelRatio() * 100:.0f}%")
            row = widgets.Row(name, " · ".join(details), "display")
            if screen == current:
                row.add_suffix(widgets.Badge("This display", "accent"))
            self.group.add(row)
