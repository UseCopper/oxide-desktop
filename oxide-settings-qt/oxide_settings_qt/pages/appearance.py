from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import appearance, oxide

from .. import icons, widgets
from ..tasks import run_async
from .base import Page


class AppearancePage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Appearance",
            "appearance",
            keywords=("appearance", "accent", "colour", "color", "wallpaper", "panel"),
        )
        self._current: appearance.Appearance | None = None
        self._panel_position = self._read_panel_position()

        accent_group = widgets.Group("")
        self.accent_row = widgets.Row("Accent Color")
        self.accent_button = QPushButton()
        self.accent_button.setCursor(Qt.PointingHandCursor)
        self.accent_button.clicked.connect(self._choose_accent)
        self.accent_row.add_suffix(self.accent_button)
        self.accent_row.set_action(self.accent_button)
        accent_group.add(self.accent_row)
        self.add(accent_group)

        panel_group = widgets.Group("")
        self.panel_row = widgets.DropdownRow("Panel Position")
        self.panel_row.set_items([("Top", "top"), ("Bottom", "bottom")])
        self.panel_row.set_current_data(self._panel_position)
        self.panel_row.connect_changed(self._panel_chosen)
        panel_group.add(self.panel_row)
        self.add(panel_group)

        wallpaper_group = widgets.Group("Wallpaper")
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(320, 180)
        self.preview.setStyleSheet(
            "background-color: #181818; border-radius: 8px; color: rgba(232,232,232,0.45);"
        )
        wallpaper_group.add(self.preview)
        self.mode_row = widgets.DropdownRow("Scaling Mode")
        self.mode_row.set_items(
            [(label, mode) for mode, label in appearance.MODES]
        )
        self.mode_row.connect_changed(self._mode_chosen)
        wallpaper_group.add(self.mode_row)
        choose = QWidget()
        choose_layout = QHBoxLayout(choose)
        choose_layout.setContentsMargins(14, 10, 14, 14)
        choose_layout.addStretch(1)
        self.change_button = QPushButton("Choose Image")
        self.change_button.clicked.connect(self._choose_wallpaper)
        choose_layout.addWidget(self.change_button)
        wallpaper_group.add(choose)
        self.add(wallpaper_group)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(lambda: appearance.current(include_gtk=False), self._loaded, self.show_error)

    def _loaded(self, current: appearance.Appearance) -> None:
        self._current = current
        self._panel_position = self._read_panel_position()
        self.panel_row.set_current_data(self._panel_position)
        self.mode_row.set_current_data(current.mode)
        self._set_accent(current.accent)
        if current.wallpaper:
            pixmap = QPixmap(current.wallpaper)
            if not pixmap.isNull():
                self.preview.setPixmap(
                    pixmap.scaled(
                        320,
                        180,
                        Qt.KeepAspectRatio,
                        Qt.SmoothTransformation,
                    )
                )
                self.preview.setText("")
            else:
                self.preview.setPixmap(QPixmap())
                self.preview.setText("No wallpaper")
        else:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("No wallpaper")

    def _set_accent(self, accent: str) -> None:
        colour = QColor(accent)
        if not colour.isValid():
            colour = QColor("#d8d8d8")
        swatch = QPixmap(24, 24)
        swatch.fill(colour)
        self.accent_button.setIcon(QIcon(swatch))
        self.accent_button.setText(accent.upper())
        self.accent_button.setStyleSheet(
            "text-align: left; padding-left: 8px;"
        )

    def _choose_accent(self) -> None:
        current = self._current.accent if self._current is not None else "#d8d8d8"
        colour = QColorDialog.getColor(QColor(current), self.window(), "Accent Color")
        if not colour.isValid():
            return
        value = colour.name()

        def done(result: str) -> None:
            self._set_accent(result)
            app = QApplication.instance()
            apply_accent = getattr(app, "apply_accent", None)
            if apply_accent is not None:
                apply_accent(result)
            self.reload()

        run_async(lambda: appearance.set_accent(value), done, self.show_error)

    def _mode_chosen(self, mode: object) -> None:
        if not isinstance(mode, str):
            return
        current = self._current
        if current is None or not current.wallpaper:
            return
        run_async(
            lambda: appearance.set_wallpaper(current.wallpaper, mode),
            lambda _result: self.reload(),
            self.show_error,
        )

    def _choose_wallpaper(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self.window(),
            "Choose Wallpaper",
            str(Path.home() / "Pictures"),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not path:
            return
        mode = self._current.mode if self._current is not None else "fill"
        run_async(
            lambda: appearance.set_wallpaper(path, mode),
            lambda _result: self.reload(),
            self.show_error,
        )

    @staticmethod
    def _read_panel_position() -> str:
        try:
            value = oxide.read_settings().get("panel-position", "top")
        except Exception:  # noqa: BLE001 - no settings file is not an error
            return "top"
        return value if value in ("top", "bottom") else "top"

    def _panel_chosen(self, value: object) -> None:
        if not isinstance(value, str) or value == self._panel_position:
            return
        self._panel_position = value
        try:
            oxide.write_setting("panel-position", value)
        except Exception as err:  # noqa: BLE001 - reported to the window
            self.show_error(err)

    def accent_changed(self, value: str = "") -> None:
        if value:
            self._set_accent(value)
        elif self._current is not None:
            self._set_accent(self._current.accent)
