"""Dark theme and accent for the Qt settings window."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from oxide_settings import appearance

DEFAULT_ACCENT = "#d8d8d8"


def _sync_system_theme(accent: str) -> None:
    """Write the theme files other toolkits read (Qt `-stylesheet` and GTK).

    Best effort: the settings app is still usable if the theme package is not
    in the checkout or the config directory is not writable.
    """
    try:
        from oxide_theme_qt.system import write_theme
    except ImportError:
        checkout = Path(__file__).resolve().parents[2] / "oxide-theme-qt"
        if checkout.is_dir() and str(checkout) not in sys.path:
            sys.path.insert(0, str(checkout))
        try:
            from oxide_theme_qt.system import write_theme
        except Exception:  # noqa: BLE001 - no theme package in this tree
            return
    try:
        from oxide_settings import oxide

        match_gtk, match_qt = oxide.system_theme_targets()
    except Exception:  # noqa: BLE001 - defaults if the settings model is absent
        match_gtk, match_qt = True, True
    try:
        write_theme(accent, gtk=match_gtk, qt=match_qt)
    except Exception:  # noqa: BLE001 - a read-only config is not fatal
        pass
_ARROW = str(Path(__file__).with_name("material-icons") / "expand_more-symbolic.svg")


def _accent(value: str | None) -> str:
    color = QColor(value or "")
    return color.name() if color.isValid() else DEFAULT_ACCENT


def _foreground(value: str) -> str:
    color = QColor(value)
    if not color.isValid():
        color = QColor(DEFAULT_ACCENT)
    luminance = (
        0.2126 * (color.redF() ** 2.2)
        + 0.7152 * (color.greenF() ** 2.2)
        + 0.0722 * (color.blueF() ** 2.2)
    )
    return "#000000" if luminance > 0.35 else "#ffffff"


def _rgba(value: str, alpha: float) -> str:
    color = QColor(value)
    if not color.isValid():
        color = QColor(DEFAULT_ACCENT)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha})"


def _bright(value: str) -> str:
    color = QColor(value)
    if not color.isValid():
        color = QColor(DEFAULT_ACCENT)
    return color.lighter(118).name()


def _dark_palette(accent: str, accent_fg: str) -> QPalette:
    """A dark palette for the parts Qt paints without the stylesheet.

    Widgets such as QCalendarWidget draw their headers from palette roles,
    and the platform palette is light, which showed as white bands inside
    the dark window.
    """
    palette = QPalette()
    window = QColor("#1c1c1c")
    base = QColor("#242424")
    text = QColor("#e8e8e8")
    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#202020"))
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, QColor("#2b2b2b"))
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#2b2b2b"))
    palette.setColor(QPalette.ColorRole.ToolTipText, text)
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(232, 232, 232, 115))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(accent))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(accent_fg))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(
            QPalette.ColorGroup.Disabled, role, QColor(232, 232, 232, 90)
        )
    return palette


TEMPLATE = """
* {
    font-family: "Cantarell", "Inter", "Noto Sans", sans-serif;
    font-size: 10pt;
}
QWidget {
    color: #e8e8e8;
}
QMainWindow, QWidget#Main, QWidget#Stack, QDialog {
    background-color: #1c1c1c;
}
QLabel, QCheckBox, QRadioButton, QSlider {
    background: transparent;
}
QWidget#Sidebar {
    background-color: #181818;
    border-right: 1px solid rgba(255, 255, 255, 0.06);
}
QLineEdit#Search {
    background-color: #242424;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
    padding: 0 10px;
    min-height: 36px;
}
QLineEdit {
    background-color: #242424;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 0;
    padding: 0 9px;
    min-height: 36px;
    selection-background-color: %(accent)s;
}
QLineEdit:hover {
    border-color: rgba(255, 255, 255, 0.18);
}
QLineEdit:focus {
    border-color: %(accent)s;
}
QTreeWidget {
    background: transparent;
    border: none;
    outline: 0;
}
QTreeWidget::item {
    padding: 6px 6px;
    border-radius: 0;
    color: #d8d8d8;
}
QTreeWidget::item:selected {
    background-color: %(accent_select)s;
    color: #ffffff;
}
QTreeWidget::item:hover:!selected {
    background-color: rgba(255, 255, 255, 0.05);
}
QTreeWidget::item:disabled {
    color: rgba(232, 232, 232, 0.45);
    font-weight: 600;
}
QScrollArea {
    border: none;
    background: transparent;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QListWidget {
    background-color: #242424;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
    outline: 0;
}
QListWidget::item {
    padding: 8px;
    border-radius: 0;
}
QListWidget::item:selected {
    background-color: %(accent_select)s;
    color: #ffffff;
}
QListWidget::item:hover:!selected {
    background-color: rgba(255, 255, 255, 0.05);
}
QTreeView#FileView {
    background-color: #242424;
    alternate-background-color: #202020;
    color: #e8e8e8;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
    outline: 0;
}
QTreeView#FileView::item {
    padding: 5px 4px;
}
QTreeView#FileView::item:selected {
    background-color: %(accent_select)s;
    color: #ffffff;
}
QTreeView#FileView QHeaderView {
    background-color: #2b2b2b;
}
QTreeView#FileView QHeaderView::section {
    background-color: #2b2b2b;
    color: #e8e8e8;
    border: none;
    border-right: 1px solid rgba(255, 255, 255, 0.08);
    padding: 5px;
}
QListWidget#FilePlaces {
    background-color: transparent;
    border: none;
    outline: 0;
}
QListWidget#FilePlaces::item {
    padding: 7px 8px;
    border-radius: 0;
    color: #d8d8d8;
}
QListWidget#FilePlaces::item:selected {
    background-color: %(accent_select)s;
    color: #ffffff;
}
QListWidget#FilePlaces::item:hover:!selected {
    background-color: rgba(255, 255, 255, 0.05);
}
QScrollArea#CrumbScroll {
    background: transparent;
}
QWidget#CrumbBar {
    background: transparent;
}
QPushButton#Crumb {
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 0 6px;
    min-height: 30px;
    color: rgba(232, 232, 232, 0.72);
}
QPushButton#Crumb:hover {
    background-color: rgba(255, 255, 255, 0.08);
    color: #ffffff;
}
QLabel#CrumbCurrent {
    color: #ececec;
    font-weight: 600;
    padding: 3px 2px;
}
QLabel#CrumbSeparator {
    color: rgba(232, 232, 232, 0.30);
    padding: 0 1px;
}
QLabel#FilePreview {
    background-color: #1c1c1c;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
    color: rgba(232, 232, 232, 0.40);
}
QLabel#FieldHint[error="true"] {
    color: #ff8a80;
}
QMenu {
    background-color: #2b2b2b;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 0;
    padding: 4px;
}
QMenu::item {
    padding: 0 20px 0 10px;
    min-height: 30px;
    border-radius: 0;
    color: #e8e8e8;
}
QMenu::item:selected {
    background-color: %(accent_select)s;
    color: #ffffff;
}
QDateEdit, QTimeEdit, QSpinBox {
    background-color: #242424;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 0;
    padding: 0 8px;
    min-height: 36px;
}
QCalendarWidget QWidget {
    background-color: #242424;
}
QCalendarWidget QHeaderView::section {
    background-color: #242424;
    color: #d8d8d8;
    border: none;
    padding: 3px;
}
QCalendarWidget QAbstractItemView:enabled {
    background-color: #242424;
    color: #e8e8e8;
    selection-background-color: %(accent)s;
    selection-color: %(accent_fg)s;
}
QFrame#GroupCard, QFrame#FormCard {
    background-color: #242424;
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 0;
}
QLabel#GroupTitle {
    color: rgba(232, 232, 232, 0.65);
    font-size: 9pt;
    font-weight: 600;
    padding: 0 4px;
}
QLabel#SectionCount {
    color: rgba(232, 232, 232, 0.40);
    font-size: 8.5pt;
}
QProgressBar {
    background-color: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
    min-height: 8px;
    max-height: 8px;
}
QProgressBar::chunk {
    background-color: %(accent)s;
    border-radius: 0;
}
QFrame#Row {
    background: transparent;
    border-radius: 0;
}
QLabel#RowTitle {
    color: #ececec;
    font-size: 10.5pt;
}
QLabel#RowSubtitle {
    color: rgba(232, 232, 232, 0.60);
    font-size: 9pt;
}
QFrame#Separator {
    background-color: rgba(255, 255, 255, 0.06);
    min-height: 1px;
    max-height: 1px;
    border: none;
}
QFrame#HeaderSeparator {
    background-color: rgba(255, 255, 255, 0.10);
    min-height: 1px;
    max-height: 1px;
    border: none;
}
QLabel#PageTitle {
    font-size: 20pt;
    font-weight: 700;
    color: #f2f2f2;
}
QPushButton {
    background-color: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
    padding: 0 14px;
    min-height: 36px;
    color: #e8e8e8;
}
QPushButton:hover {
    border-color: rgba(255, 255, 255, 0.18);
}
QPushButton:focus {
    outline: none;
}
QPushButton:pressed {
    margin-top: 2px;
    margin-bottom: -2px;
}
QPushButton[flat="true"] {
    background: transparent;
    border: none;
    padding: 0 8px;
    min-height: 30px;
}
QPushButton[flat="true"]:hover {
    background-color: rgba(255, 255, 255, 0.10);
}
QPushButton[kind="suggested"] {
    background-color: %(accent_select)s;
    color: #ffffff;
    border: 1px solid %(accent_border)s;
    font-weight: 500;
}
QPushButton[kind="suggested"]:hover {
    border-color: %(accent)s;
}
QPushButton:disabled {
    color: rgba(232, 232, 232, 0.35);
}
QPushButton[kind="suggested"]:disabled {
    background-color: %(accent_select)s;
    border-color: %(accent_border)s;
    color: rgba(255, 255, 255, 0.55);
}
QPushButton[kind="destructive"] {
    color: #ff8a80;
}
QComboBox {
    background-color: #2b2b2b;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
    padding: 0 30px 0 10px;
    min-height: 36px;
    min-width: 110px;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: 24px;
    border: none;
    background: transparent;
}
QComboBox::down-arrow {
    image: url(%(arrow)s);
    width: 14px;
    height: 14px;
}
QComboBox QAbstractItemView {
    background: transparent;
    border: none;
    outline: 0;
}
QComboBoxPrivateContainer {
    background: transparent;
    border: none;
}
QComboBoxPrivateScroller {
    background: transparent;
    border: none;
}
QSlider {
    min-height: 16px;
}
QSlider::groove:horizontal {
    height: 4px;
    background-color: %(accent_faint)s;
    border-radius: 0;
}
QSlider::sub-page:horizontal {
    background-color: %(accent)s;
    border-radius: 0;
}
QSlider::handle:horizontal {
    width: 16px;
    height: 16px;
    margin: -6px 0;
    background-color: %(accent)s;
}
QSlider::handle:horizontal:pressed {
    margin: -5px 0 -7px 0;
}
QSlider:focus {
    outline: none;
}
/* ------------------------------------------------------------ wallpaper */

QFrame#WallpaperPanel {
    background-color: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 0;
}
QWidget#WallpaperControls {
    background: transparent;
}
QLabel#WallpaperTitle {
    color: #e8e8e8;
    font-weight: 600;
    font-size: 11pt;
}
QLabel#WallpaperSubtitle {
    color: rgba(232, 232, 232, 0.55);
    font-size: 9pt;
}
QFrame#WallpaperDivider {
    background-color: rgba(255, 255, 255, 0.10);
    min-width: 1px;
    max-width: 1px;
}
QWidget#WallpaperPreviewBox {
    background: transparent;
}
QPushButton[scaling="true"] {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 0;
    padding: 0 8px;
    min-height: 30px;
    text-align: left;
}
QPushButton[scaling="true"]:hover {
    background-color: rgba(255, 255, 255, 0.06);
}
QPushButton[scaling="true"]:checked {
    background-color: %(accent_select)s;
    border-color: %(accent_badge_border)s;
}

QFrame#Notice {
    background-color: %(accent_badge)s;
    border: 1px solid %(accent_badge_border)s;
    border-radius: 0;
}
QLabel#NoticeTitle {
    color: #e8e8e8;
    font-weight: 600;
}
QLabel#NoticeBody {
    color: rgba(232, 232, 232, 0.70);
}
QLabel[badge="accent"] {
    background-color: %(accent_badge)s;
    color: #ffffff;
    border: 1px solid %(accent_badge_border)s;
    border-radius: 0;
    padding: 2px 7px;
    font-size: 8.5pt;
    font-weight: 500;
}
QLabel[badge="success"] {
    background-color: rgba(46, 194, 126, 0.16);
    color: #7fe0b0;
    border: 1px solid rgba(46, 194, 126, 0.35);
    border-radius: 0;
    padding: 2px 7px;
    font-size: 8.5pt;
    font-weight: 500;
}
QLabel[badge="warning"] {
    background-color: rgba(246, 211, 45, 0.14);
    color: #efd35f;
    border: 1px solid rgba(246, 211, 45, 0.32);
    border-radius: 0;
    padding: 2px 7px;
    font-size: 8.5pt;
    font-weight: 500;
}
QDialog {
    background-color: #1c1c1c;
}
QFrame#DialogPlate {
    background-color: #222222;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 0;
}
QLabel#DialogTitle {
    color: #f2f2f2;
    font-size: 13pt;
    font-weight: 600;
}
QScrollArea#DialogScroll,
QScrollArea#DialogScroll > QWidget,
QScrollArea#DialogScroll > QWidget > QWidget,
QWidget#DialogContent {
    background: transparent;
    border: none;
}
QLabel#OptionLabel {
    color: #ececec;
    font-size: 10pt;
    font-weight: 500;
}
QLabel#DialogBody {
    color: rgba(232, 232, 232, 0.65);
}
QLabel#FieldLabel {
    color: rgba(232, 232, 232, 0.65);
    font-size: 8.5pt;
    font-weight: 500;
}
QLabel#FieldHint {
    color: rgba(232, 232, 232, 0.45);
    font-size: 8pt;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.18);
    border-radius: 0;
    min-height: 30px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
"""


class Theme(QObject):
    changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.accent = DEFAULT_ACCENT
        self.stylesheet = ""
        try:
            self.accent = _accent(appearance.current(include_gtk=False).accent)
        except Exception:  # noqa: BLE001 - no session is a valid startup
            self.accent = DEFAULT_ACCENT
        self.apply(self.accent)

    def apply(self, value: str | None = None) -> None:
        self.accent = _accent(value or self.accent)
        accent_fg = _foreground(self.accent)
        self.stylesheet = TEMPLATE % {
            "accent": self.accent,
            "accent_fg": accent_fg,
            "accent_bright": _bright(self.accent),
            "accent_soft": _rgba(self.accent, 0.65),
            "accent_border": _rgba(self.accent, 0.55),
            "accent_hover": _rgba(self.accent, 0.38),
            "accent_faint": _rgba(self.accent, 0.18),
            "accent_soft_rgba": _rgba(self.accent, 0.22),
            "accent_select": _rgba(self.accent, 0.16),
            "accent_badge": _rgba(self.accent, 0.28),
            "accent_badge_border": _rgba(self.accent, 0.50),
            "accent_fill": _rgba(self.accent, 0.65),
            "accent_fill_hover": _rgba(self.accent, 0.75),
            "arrow": _ARROW,
        }
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(self.stylesheet)
            app.setPalette(_dark_palette(self.accent, accent_fg))
        _sync_system_theme(self.accent)
        self.changed.emit(self.accent)
