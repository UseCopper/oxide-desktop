from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QImageReader,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import appearance, oxide

from .. import widgets
from ..tasks import run_async
from .base import Page

PRESETS = [
    "#99c1f1", "#8ff0a4", "#f9f06b", "#ffbe6f", "#f66151", "#dc8add", "#cdab8f", "#ffffff", "#77767b",
    "#62a0ea", "#57e389", "#f8e45c", "#ffa348", "#ed333b", "#c061cb", "#b5835a", "#f6f5f4", "#5e5c64",
    "#3584e4", "#33d17a", "#f6d32d", "#ff7800", "#e01b24", "#9141ac", "#986a44", "#deddda", "#3d3846",
    "#1c71d8", "#26a269", "#e5a50a", "#e66100", "#c01c28", "#813d9c", "#865e3c", "#c0bfbc", "#241f31",
    "#1a5fb4", "#2ec27e", "#c64600", "#a51d2d", "#613583", "#63452c", "#9a9996", "#000000",
]


class WallpaperPreview(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._pixmap = QPixmap()
        self._mode = "fill"
        self.setMinimumSize(240, 220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_wallpaper(self, path: str | None, mode: str) -> None:
        self._pixmap = QPixmap(path) if path else QPixmap()
        self._mode = mode
        self.update()

    def set_image(self, image: QImage | None) -> None:
        """Take an already-decoded preview image; never decode on this thread."""
        self._pixmap = (
            QPixmap.fromImage(image)
            if image is not None and not image.isNull()
            else QPixmap()
        )
        self.update()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(0, 0, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(rect), 6, 6)
        painter.setClipPath(clip)
        painter.fillRect(rect, QColor("#161616"))

        if self._pixmap.isNull():
            painter.setPen(QColor(232, 232, 232, 120))
            painter.drawText(rect, Qt.AlignCenter, "No wallpaper")
            painter.end()
            return

        size = rect.size()
        if self._mode == "fill":
            scaled = self._pixmap.scaled(
                size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
        elif self._mode == "fit":
            scaled = self._pixmap.scaled(
                size, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        elif self._mode == "stretch":
            scaled = self._pixmap.scaled(
                size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
            )
        else:
            scaled = self._pixmap

        x = rect.x() + (rect.width() - scaled.width()) // 2
        y = rect.y() + (rect.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)
        painter.end()


class ColorSwatch(QAbstractButton):
    def __init__(self, color: str) -> None:
        super().__init__()
        self.color = QColor(color)
        if not self.color.isValid():
            self.color = QColor("#d8d8d8")
        self.setCheckable(True)
        self.setFixedSize(34, 20)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.color)
        painter.drawRect(self.rect().adjusted(2, 2, -2, -2))
        if self.isChecked():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
        painter.end()


class AccentDialog(widgets.Dialog):
    def __init__(self, current: str, parent: QWidget | None = None) -> None:
        super().__init__(
            "Accent Color",
            "Choose the accent color for Oxide Desktop.",
            parent,
        )
        self._selected = QColor(current)
        if not self._selected.isValid():
            self._selected = QColor("#d8d8d8")
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        holder = QWidget()
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        for index, color in enumerate(PRESETS):
            swatch = ColorSwatch(color)
            self._group.addButton(swatch)
            if QColor(color).name() == self._selected.name():
                swatch.setChecked(True)
            swatch.clicked.connect(
                lambda _checked=False, value=color: self._pick(value)
            )
            grid.addWidget(swatch, index // 9, index % 9)
        self.add(holder)

        custom = QWidget()
        row = QHBoxLayout(custom)
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(8)
        row.addWidget(QLabel("Custom"))
        self.hex = QLineEdit(self._selected.name())
        self.hex.setMaxLength(9)
        self.hex.setPlaceholderText("#rrggbb")
        row.addWidget(self.hex, 1)
        self.preview = ColorSwatch(self._selected.name())
        self.preview.setCheckable(False)
        self.preview.setCursor(Qt.ArrowCursor)
        row.addWidget(self.preview)
        self.add(custom)
        self.hex.textChanged.connect(self._hex_changed)

        self.add_response("cancel", "Cancel")
        self.add_response("select", "Select", "suggested")
        self.set_default_response("select")

    def _pick(self, color: str) -> None:
        self._selected = QColor(color)
        self.hex.blockSignals(True)
        self.hex.setText(self._selected.name())
        self.hex.blockSignals(False)
        self.preview.color = self._selected
        self.preview.update()

    def _hex_changed(self, text: str) -> None:
        color = QColor(text)
        if color.isValid():
            self._selected = color
            self.preview.color = color
            self.preview.update()

    def chosen(self) -> QColor:
        color = QColor(self.hex.text())
        return color if color.isValid() else self._selected


class AppearancePage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Appearance",
            "appearance",
            keywords=(
                "appearance",
                "accent",
                "color",
                "wallpaper",
                "panel",
                "theme",
                "gtk",
                "qt",
            ),
        )
        self._current: appearance.Appearance | None = None
        self._mode = "fill"
        self._preview_serial = 0
        self._panel_position = self._read_panel_position()

        self.status_notice = widgets.Notice(
            "Oxide Desktop is not running",
            "Start oxide-desktop to change its appearance.",
            "warning",
        )
        self.add(self.status_notice)

        accent_group = widgets.Group("")
        self.accent_row = widgets.Row("Accent Color")
        self.accent_button = QPushButton()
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

        theme_group = widgets.Group("")
        self.gtk_row = widgets.SwitchRow(
            "Match GTK Apps",
            "Write the GTK theme so GTK applications follow the desktop.",
            "appearance",
        )
        self.gtk_row.connect_toggled(self._gtk_toggled)
        theme_group.add(self.gtk_row)
        self.qt_row = widgets.SwitchRow(
            "Match Other Qt Apps",
            "Write the theme for Qt applications that load it.",
            "appearance",
        )
        self.qt_row.connect_toggled(self._qt_toggled)
        theme_group.add(self.qt_row)
        match_gtk, match_qt = oxide.system_theme_targets()
        self.gtk_row.set_active(match_gtk)
        self.qt_row.set_active(match_qt)
        self.add(theme_group)

        wallpaper = QFrame()
        wallpaper.setObjectName("WallpaperPanel")
        wallpaper.setMinimumHeight(300)
        wallpaper.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QHBoxLayout(wallpaper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        controls = QWidget()
        controls.setObjectName("WallpaperControls")
        controls.setFixedWidth(200)
        column = QVBoxLayout(controls)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(6)
        title = QLabel("Wallpaper")
        title.setObjectName("WallpaperTitle")
        column.addWidget(title)
        subtitle = QLabel("Scaling Mode")
        subtitle.setObjectName("WallpaperSubtitle")
        column.addWidget(subtitle)

        self.scaling_group = QButtonGroup(self)
        self.scaling_group.setExclusive(True)
        self.scaling_buttons: dict[str, QPushButton] = {}
        for mode, label in appearance.MODES:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("scaling", True)
            button.clicked.connect(
                lambda _checked=False, value=mode: self._mode_chosen(value)
            )
            self.scaling_group.addButton(button)
            self.scaling_buttons[mode] = button
            column.addWidget(button)
        column.addStretch(1)

        self.change_button = QPushButton("Choose Image")
        self.change_button.clicked.connect(self._choose_wallpaper)
        column.addWidget(self.change_button)
        layout.addWidget(controls)

        divider = QFrame()
        divider.setObjectName("WallpaperDivider")
        divider.setFixedWidth(1)
        layout.addWidget(divider)

        preview_box = QWidget()
        preview_box.setObjectName("WallpaperPreviewBox")
        preview_layout = QVBoxLayout(preview_box)
        preview_layout.setContentsMargins(10, 10, 10, 10)
        self.preview = WallpaperPreview()
        preview_layout.addWidget(self.preview)
        layout.addWidget(preview_box, 1)

        self.add_expanding(wallpaper)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(
            lambda: appearance.current(include_gtk=False),
            self._loaded,
            self.show_error,
        )

    def _loaded(self, current: appearance.Appearance) -> None:
        self._current = current
        self._mode = current.mode
        self._panel_position = self._read_panel_position()
        self.panel_row.set_current_data(self._panel_position)
        match_gtk, match_qt = oxide.system_theme_targets()
        self.gtk_row.set_active(match_gtk)
        self.qt_row.set_active(match_qt)
        self.status_notice.setVisible(not current.live)
        self.preview.set_mode(current.mode)
        self._load_preview(current.wallpaper)
        for mode, button in self.scaling_buttons.items():
            button.setChecked(mode == current.mode)
        self._set_accent(current.accent)

    @staticmethod
    def _preview_image(path: str) -> QImage | None:
        """Decode the wallpaper down to preview size, off the GUI thread."""
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and size.width() > 0 and size.height() > 0:
            limit = QSize(1600, 1200)
            if size.width() > limit.width() or size.height() > limit.height():
                scaled = size.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio)
                reader.setScaledSize(scaled)
        image = reader.read()
        return image if not image.isNull() else None

    def _load_preview(self, path: str | None) -> None:
        self._preview_serial += 1
        serial = self._preview_serial
        if not path:
            self.preview.set_image(None)
            return

        def loaded(image) -> None:
            if serial == self._preview_serial:
                self.preview.set_image(image if isinstance(image, QImage) else None)

        def failed(_err: BaseException) -> None:
            if serial == self._preview_serial:
                self.preview.set_image(None)

        run_async(lambda: self._preview_image(path), loaded, failed)

    def _apply_theme_targets(self, match_gtk: bool, match_qt: bool) -> None:
        """Save the two switches and rewrite (or remove) the files right away."""
        oxide.set_system_theme_targets(match_gtk, match_qt)
        accent = (
            self._current.accent
            if self._current is not None
            else oxide.accent() or appearance.DEFAULT_ACCENT
        )
        app = QApplication.instance()
        apply_accent = getattr(app, "apply_accent", None)
        if apply_accent is not None:
            apply_accent(accent)

    def _gtk_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        _match_gtk, match_qt = oxide.system_theme_targets()
        self._apply_theme_targets(enabled, match_qt)

    def _qt_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        match_gtk, _match_qt = oxide.system_theme_targets()
        self._apply_theme_targets(match_gtk, enabled)

    def _set_accent(self, accent: str) -> None:
        color = QColor(accent)
        if not color.isValid():
            color = QColor("#d8d8d8")
        swatch = QPixmap(24, 24)
        swatch.fill(color)
        self.accent_button.setIcon(QIcon(swatch))
        self.accent_button.setText(accent.upper())
        self.accent_button.setStyleSheet("text-align: left; padding-left: 8px;")

    def _choose_accent(self) -> None:
        current = self._current.accent if self._current is not None else "#d8d8d8"
        dialog = AccentDialog(current, self.window())

        def answered(response: str) -> None:
            if response != "select":
                return
            color = dialog.chosen()
            if not color.isValid():
                return
            value = color.name()

            def done(result: str) -> None:
                self._set_accent(result)
                app = QApplication.instance()
                apply_accent = getattr(app, "apply_accent", None)
                if apply_accent is not None:
                    apply_accent(result)
                self.reload()

            run_async(lambda: appearance.set_accent(value), done, self.show_error)

        dialog.response.connect(answered)
        dialog.present()

    def _mode_chosen(self, mode: str) -> None:
        self._mode = mode
        self.preview.set_mode(mode)
        current = self._current
        if current is None or not current.wallpaper:
            return
        run_async(
            lambda: appearance.set_wallpaper(current.wallpaper, mode),
            lambda _result: self.reload(),
            self.show_error,
        )

    def _choose_wallpaper(self) -> None:
        start = Path.home() / "Pictures"
        current = self._current
        if current is not None and current.wallpaper:
            folder = Path(current.wallpaper).expanduser().parent
            if folder.is_dir():
                start = folder
        dialog = widgets.FileDialog(
            "Choose Wallpaper",
            str(start),
            ["*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp"],
            self.window(),
            preview=True,
        )

        def answered(response: str) -> None:
            if response != "open":
                return
            path = dialog.selected_file()
            if not path:
                return
            mode = self._mode if self._mode else "fill"
            run_async(
                lambda: appearance.set_wallpaper(path, mode),
                lambda _result: self.reload(),
                self.show_error,
            )

        dialog.response.connect(answered)
        dialog.present()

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
