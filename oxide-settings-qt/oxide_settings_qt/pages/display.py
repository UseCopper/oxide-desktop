from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QPushButton

from oxide_settings import display

from .. import widgets
from ..tasks import run_async
from .base import Page


class DisplayPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Display",
            "display",
            keywords=(
                "display",
                "monitor",
                "resolution",
                "refresh",
                "primary",
                "scaling",
            ),
        )
        self.group = widgets.Group("Monitors")
        self.add(self.group)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(self._snapshot, self._loaded, self._failed)

    @staticmethod
    def _snapshot():
        return display.displays()

    def _loaded(self, displays) -> None:
        self.group.clear()
        if displays is None:
            self._render_without_session()
            return
        if not displays:
            self.group.add(widgets.EmptyState("No displays", "display"))
            return
        for item in displays:
            self._render_display(item)

    def _render_display(self, item: display.Display) -> None:
        if item.primary:
            row = widgets.Row(item.name, item.current, "display")
            row.add_suffix(widgets.Badge("Primary", "accent"))
            self.group.add(row)
        else:
            row = widgets.Row(item.name, item.current, "display")
            make_primary = QPushButton("Make primary")
            make_primary.setProperty("flat", True)
            make_primary.clicked.connect(
                lambda _checked=False, name=item.name: self._set_primary(name)
            )
            row.add_suffix(make_primary)
            row.set_action(make_primary)
            self.group.add(row)

        modes = list(item.modes)
        if not modes or (len(modes) == 1 and modes[0] == item.current):
            row = widgets.Row(
                "Resolution", f"{item.current} · this display offers one mode", "display"
            )
            row.add_suffix(widgets.Badge("Fixed", "accent"))
            self.group.add(row)
            return
        row = widgets.DropdownRow("Resolution", "", "display")
        row.set_items([(mode, mode) for mode in modes])
        row.set_current_data(item.current)
        row.connect_changed(
            lambda mode, name=item.name: self._set_mode(name, mode)
        )
        self.group.add(row)

    def _render_without_session(self) -> None:
        # Without a session there is nothing to change, and what the app can
        # see through Qt is the whole story it can tell.
        self.group.add(
            widgets.Notice(
                "Displays are managed by the session",
                "Start Oxide Desktop to change resolution and refresh rate.",
                "info",
            )
        )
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
            row = widgets.Row(name, " · ".join(details), "display")
            if screen == current:
                row.add_suffix(widgets.Badge("This display", "accent"))
            self.group.add(row)

    def _set_mode(self, name: str, mode: object) -> None:
        if not isinstance(mode, str):
            return

        def apply() -> None:
            display.set_mode(name, mode)

        def reload_later(_result) -> None:
            # The compositor applies the change on its own loop; reading the
            # summary immediately would show the old mode again.
            QTimer.singleShot(400, self.reload)

        run_async(apply, reload_later, self.show_error)

    def _set_primary(self, name: str) -> None:
        run_async(
            lambda: display.set_primary(name),
            lambda _result: self.reload(),
            self.show_error,
        )

    def _failed(self, err: BaseException) -> None:
        self.group.clear()
        self.show_error(err)
