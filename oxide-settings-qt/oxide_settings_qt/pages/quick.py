"""Choosing and arranging the quick-settings tiles."""

from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from oxide_settings import quick as quick_settings

from .. import widgets
from .base import Page


def _title_row(tile: quick_settings.Tile) -> widgets.Row:
    return widgets.Row(tile.title, tile.description, tile.settings_icon)


class QuickSettingsPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Quick Settings",
            "desktop_windows",
            keywords=(
                "quick",
                "quick settings",
                "tiles",
                "panel",
                "menu",
                "arrange",
                "customize",
                "shortcuts",
                "controls",
            ),
        )
        self.tiles: list[str] = quick_settings.tiles()

        self.active_group = widgets.Group("Shown in Quick Settings")
        self.add(self.active_group)
        self.available_group = widgets.Group("Available Tiles")
        self.add(self.available_group)

        reset_group = widgets.Group("")
        reset_row = widgets.Row(
            "Reset to Defaults",
            "Put back the tiles and order the panel ships with.",
        )
        reset = QPushButton("Reset")
        reset.setProperty("flat", True)
        reset.clicked.connect(self._reset)
        reset_row.add_suffix(reset)
        reset_row.set_action(reset)
        reset_group.add(reset_row)
        self.add(reset_group)

        self._render()

    def on_shown(self) -> None:
        self.tiles = quick_settings.tiles()
        self._render()

    @staticmethod
    def _flat_button(text: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("flat", True)
        button.setToolTip(tooltip)
        return button

    def _render(self) -> None:
        self.active_group.clear()
        self.available_group.clear()

        if not self.tiles:
            self.active_group.add(
                widgets.EmptyState(
                    "No tiles shown",
                    "add",
                    "Add a tile from Available Tiles below.",
                )
            )
        for index, tile_id in enumerate(self.tiles):
            tile = quick_settings.TILE_BY_ID.get(tile_id)
            if tile is None:
                continue
            row = _title_row(tile)
            up = self._flat_button("Up", "Move up")
            up.setEnabled(index > 0)
            up.clicked.connect(
                lambda _checked=False, value=tile_id: self._move(value, -1)
            )
            down = self._flat_button("Down", "Move down")
            down.setEnabled(index < len(self.tiles) - 1)
            down.clicked.connect(
                lambda _checked=False, value=tile_id: self._move(value, 1)
            )
            remove = self._flat_button("Remove", "Remove from Quick Settings")
            remove.setProperty("kind", "destructive")
            remove.clicked.connect(
                lambda _checked=False, value=tile_id: self._remove(value)
            )
            row.add_suffix(up)
            row.add_suffix(down)
            row.add_suffix(remove)
            self.active_group.add(row)

        available = [
            tile for tile in quick_settings.TILES if tile.id not in self.tiles
        ]
        if not available:
            self.available_group.add(
                widgets.EmptyState(
                    "Every tile is shown",
                    "check",
                    "Remove one above to move it back here.",
                )
            )
        for tile in available:
            row = _title_row(tile)
            add = self._flat_button("Add", "Add to Quick Settings")
            add.clicked.connect(
                lambda _checked=False, value=tile.id: self._add(value)
            )
            row.add_suffix(add)
            row.set_action(add)
            self.available_group.add(row)

    def _save(self, tiles: list[str]) -> None:
        self.tiles = quick_settings.set_tiles(tiles)
        self._render()

    def _add(self, tile_id: str) -> None:
        if tile_id not in self.tiles:
            self._save([*self.tiles, tile_id])

    def _remove(self, tile_id: str) -> None:
        self._save([value for value in self.tiles if value != tile_id])

    def _move(self, tile_id: str, delta: int) -> None:
        if tile_id not in self.tiles:
            return
        index = self.tiles.index(tile_id)
        target = index + delta
        if target < 0 or target >= len(self.tiles):
            return
        order = list(self.tiles)
        order[index], order[target] = order[target], order[index]
        self._save(order)

    def _reset(self) -> None:
        self.tiles = quick_settings.reset_tiles()
        self._render()
