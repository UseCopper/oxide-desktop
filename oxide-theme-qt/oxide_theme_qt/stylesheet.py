"""The Oxide Desktop Qt stylesheet.

`stylesheet(accent)` returns one QSS string implementing the MeJ UI Style:
sharp corners, neutral hairlines, accent as the primary treatment, the hover,
press, focus and disabled rules, and the shared shapes for controls, menus,
lists, trees, tabs, cards and overlays.

Qt has no `backdrop-filter`, `box-shadow` or `color-mix`; frosted surfaces use
the opaque glass-strong equivalent, the accent is mixed in Python
(`Tokens`), and shapes that QSS cannot draw (the sliding tabs, the spinner, the
toggle) are in `widgets.py`. Hover and fill changes are instant; the only
motions are the ones the style lists.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from string import Template

from .tokens import DEFAULT_ACCENT, Tokens

# --------------------------------------------------------------- assets


def _asset_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base) if base else Path.home() / ".cache"
    root = root / "oxide-theme-qt"
    try:
        root.mkdir(parents=True, exist_ok=True)
        return root
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "oxide-theme-qt"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _svg(width: int, height: int, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" fill="none">{body}</svg>\n'
    )


def assets(tokens: Tokens) -> dict[str, str]:
    """The small SVGs the QSS references, written per accent and returned as
    absolute paths (Qt resolves `url()` relative to the application, not to a
    generated stylesheet)."""
    accent = tokens.css("accent")
    text = tokens.css("text")
    key_source = f"{accent}|{text}|v1"
    key = hashlib.sha1(key_source.encode("utf-8")).hexdigest()[:12]
    directory = _asset_root() / key
    directory.mkdir(parents=True, exist_ok=True)
    files = {
        "chevron-down.svg": _svg(
            24,
            24,
            f'<path d="M6 9l6 6 6-6" stroke="{text}" stroke-width="2" '
            'stroke-linecap="square" stroke-linejoin="miter"/>',
        ),
        "chevron-up.svg": _svg(
            24,
            24,
            f'<path d="M6 15l6-6 6 6" stroke="{text}" stroke-width="2" '
            'stroke-linecap="square" stroke-linejoin="miter"/>',
        ),
        "chevron-right.svg": _svg(
            24,
            24,
            f'<path d="M9 6l6 6-6 6" stroke="{text}" stroke-width="2" '
            'stroke-linecap="square" stroke-linejoin="miter"/>',
        ),
        "chevron-left.svg": _svg(
            24,
            24,
            f'<path d="M15 6l-6 6 6 6" stroke="{text}" stroke-width="2" '
            'stroke-linecap="square" stroke-linejoin="miter"/>',
        ),
        # A checked box gets the primary treatment with a white tick.
        "check.svg": _svg(
            16,
            16,
            '<path d="M3.5 8.5l3 3 6-7" stroke="#ffffff" stroke-width="2" '
            'stroke-linecap="square" stroke-linejoin="miter"/>',
        ),
        # A checked radio gets an accent dot on the accent tint.
        "radio-dot.svg": _svg(16, 16, f'<circle cx="8" cy="8" r="3" fill="{accent}"/>'),
    }
    paths: dict[str, str] = {}
    for name, content in files.items():
        path = directory / name
        try:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                path.write_text(content, encoding="utf-8")
        except OSError:
            continue
        paths[name] = path.as_posix()
    return paths


# -------------------------------------------------------------- stylesheet

TEMPLATE = Template(
    """
/* ------------------------------------------------------------------ base */
* {
    font-family: $font_family;
    font-size: ${font_size}pt;
}
QWidget {
    color: $text;
}
QMainWindow, QDialog, QWidget#Root {
    background-color: $bg;
}
QLabel, QCheckBox, QRadioButton, QSlider {
    background: transparent;
}
QLabel[role="muted"] {
    color: $text_muted;
}
QLabel[role="error"], QLabel[status="danger"] {
    color: $danger;
}
QLabel[status="success"] { color: $success; }
QLabel[status="warning"] { color: $warning; }
QLabel[status="info"] { color: $info; }

/* --------------------------------------------------------- frosted panels */
QFrame#Glass, QWidget#Glass {
    background-color: $glass_opaque;
    border: 1px solid $line;
    border-radius: 0;
}
QFrame#GlassStrong, QFrame#Header, QFrame#MenuPlate, QFrame#Dialog,
QFrame#Toast, QFrame#Alert {
    background-color: $glass_strong_opaque;
    border: 1px solid $line;
    border-radius: 0;
}
QFrame#Sidebar {
    background-color: $glass_opaque;
    border: none;
    border-right: 1px solid $line;
}
QFrame#Header {
    min-height: 48px;
    max-height: 48px;
    border: none;
    border-bottom: 1px solid $line;
}
QFrame#Sidebar {
    min-width: 200px;
    max-width: 200px;
}
QFrame#Overlay {
    background-color: $overlay;
}
QFrame#Separator {
    background-color: $line;
    min-height: 1px;
    max-height: 1px;
    border: none;
}

/* ----------------------------------------------------------------- buttons */
QPushButton, QToolButton {
    min-height: 36px;
    padding: 0 14px;
    border-radius: 0;
    border: 1px solid $line;
    background-color: $surface;
    color: $text;
}
QPushButton:hover, QToolButton:hover {
    border-color: $line_hover;
}
QPushButton:pressed, QToolButton:pressed {
    margin-top: 2px;
    margin-bottom: -2px;
}
QPushButton:disabled, QToolButton:disabled {
    color: $text_disabled;
    border-color: $line_disabled;
    background-color: $surface_disabled;
}
QPushButton[kind="primary"] {
    background-color: $accent_tint;
    border-color: $accent;
}
QPushButton[kind="primary"]:hover {
    border-color: $accent_hover;
}
QPushButton[kind="primary"]:disabled {
    background-color: $accent_tint_disabled;
    border-color: $accent_disabled;
}
QPushButton[kind="ghost"], QToolButton[kind="ghost"] {
    background: transparent;
    border-color: transparent;
}
QPushButton[kind="ghost"]:hover, QToolButton[kind="ghost"]:hover {
    background-color: $surface_2;
    border-color: transparent;
}
QPushButton[kind="ghost"]:disabled, QToolButton[kind="ghost"]:disabled {
    background: transparent;
    border-color: transparent;
}
QPushButton[kind="danger"] {
    background-color: $danger;
    border-color: $danger;
    color: #ffffff;
}
QPushButton[kind="danger"]:hover {
    border-color: $danger_hover;
}
QPushButton[kind="danger"]:disabled {
    background-color: $danger_disabled;
    border-color: $danger_disabled;
    color: $text_disabled;
}
QPushButton[scale="sm"], QToolButton[scale="sm"] {
    min-height: 30px;
    padding: 0 10px;
}
QPushButton[scale="lg"], QToolButton[scale="lg"] {
    min-height: 44px;
    padding: 0 18px;
}
QPushButton[iconOnly="true"], QToolButton[iconOnly="true"] {
    min-width: 36px;
    max-width: 36px;
    padding: 0;
}
QPushButton[iconOnly="true"][scale="sm"], QToolButton[iconOnly="true"][scale="sm"] {
    min-width: 30px;
    max-width: 30px;
}
QPushButton[iconOnly="true"][scale="lg"], QToolButton[iconOnly="true"][scale="lg"] {
    min-width: 44px;
    max-width: 44px;
}

/* ------------------------------------------------------------------ inputs */
QLineEdit, QComboBox, QAbstractSpinBox, QDateEdit, QTimeEdit {
    min-height: 36px;
    padding: 0 10px;
    border-radius: 0;
    background-color: $surface;
    border: 1px solid $line;
    color: $text;
    selection-background-color: $accent;
    selection-color: $on_accent;
}
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover,
QDateEdit:hover, QTimeEdit:hover {
    border-color: $line_hover;
}
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus,
QDateEdit:focus, QTimeEdit:focus {
    border-color: $text;
}
QComboBox:on {
    border-color: $text;
}
QLineEdit[error="true"], QComboBox[error="true"], QAbstractSpinBox[error="true"],
QTextEdit[error="true"], QPlainTextEdit[error="true"] {
    border-color: $danger;
}
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled,
QDateEdit:disabled, QTimeEdit:disabled,
QTextEdit:disabled, QPlainTextEdit:disabled {
    color: $text_disabled;
    border-color: $line_disabled;
    background-color: $surface_disabled;
}
QTextEdit, QPlainTextEdit {
    min-height: 88px;
    padding: 8px 10px;
    border-radius: 0;
    background-color: $surface;
    border: 1px solid $line;
    color: $text;
    selection-background-color: $accent;
    selection-color: $on_accent;
}
QTextEdit:hover, QPlainTextEdit:hover {
    border-color: $line_hover;
}
QTextEdit:focus, QPlainTextEdit:focus {
    border-color: $text;
}
QComboBox::drop-down {
    border: none;
    width: 28px;
}
QComboBox::down-arrow {
    image: url($chevron_down);
    width: 12px;
    height: 12px;
}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
    border: none;
    background: transparent;
    width: 22px;
}
QAbstractSpinBox::up-arrow {
    image: url($chevron_up);
    width: 10px;
    height: 10px;
}
QAbstractSpinBox::down-arrow {
    image: url($chevron_down);
    width: 10px;
    height: 10px;
}
QComboBox QAbstractItemView {
    background-color: $glass_strong_opaque;
    border: 1px solid $line;
    border-radius: 0;
    padding: 0;
    outline: 0;
    color: $text;
    selection-background-color: $surface_2;
    selection-color: $text;
}
QComboBox QAbstractItemView::item {
    min-height: 34px;
    padding: 0 10px;
    color: $text;
}
QComboBox QAbstractItemView::item:hover,
QComboBox QAbstractItemView::item:selected {
    background-color: $surface_2;
    color: $text;
}

/* --------------------------------------------------- checkbox and radio */
QCheckBox, QRadioButton {
    spacing: 8px;
    color: $text;
}
QCheckBox:disabled, QRadioButton:disabled {
    color: $text_disabled;
}
QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    background-color: $surface;
    border: 1px solid $line;
}
QCheckBox::indicator {
    border-radius: 0;
}
QRadioButton::indicator {
    border-radius: 8px;
}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {
    border-color: $line_hover;
}
QCheckBox::indicator:checked {
    background-color: $accent_tint;
    border-color: $accent;
    image: url($check);
}
QRadioButton::indicator:checked {
    background-color: $accent_tint;
    border-color: $accent;
    image: url($radio_dot);
}
QCheckBox::indicator:checked:hover, QRadioButton::indicator:checked:hover {
    border-color: $accent_hover;
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {
    background-color: $surface_disabled;
    border-color: $line_disabled;
}

/* ------------------------------------------------------------------ slider */
QSlider {
    min-height: 16px;
    max-height: 16px;
    background: transparent;
}
QSlider::groove:horizontal {
    height: 4px;
    background-color: $line;
    border: none;
    margin: 6px 0;
}
QSlider::sub-page:horizontal {
    background-color: $accent;
    border: none;
    margin: 6px 0;
}
QSlider::add-page:horizontal {
    background-color: $line;
    border: none;
    margin: 6px 0;
}
QSlider::handle:horizontal {
    width: 16px;
    height: 16px;
    margin: -6px 0;
    border-radius: 0;
    background-color: $accent;
    border: none;
}
QSlider::handle:horizontal:pressed {
    margin-top: -5px;
    margin-bottom: -7px;
}
QSlider::handle:horizontal:disabled {
    background-color: $accent_disabled;
}
QSlider::groove:horizontal:disabled {
    background-color: $line_disabled;
}

/* ---------------------------------------------------------------- progress */
QProgressBar {
    min-height: 8px;
    max-height: 8px;
    background-color: $surface_2;
    border: 1px solid $line;
    border-radius: 0;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background-color: $accent;
    border-radius: 0;
}

/* ---------------------------------------------------------------- tabs */
QTabWidget::pane {
    border: 1px solid $line;
    background: transparent;
}
QTabBar {
    background: transparent;
}
QTabBar::tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 14px;
    min-height: 30px;
    color: $text_muted;
}
QTabBar::tab:hover {
    background-color: $surface_2;
    color: $text;
}
QTabBar::tab:selected {
    border-bottom: 2px solid $accent;
    color: $text;
    background: transparent;
}
QTabBar::tab:disabled {
    color: $text_disabled;
}

/* ------------------------------------------------------- segmented control */
QFrame#Segmented {
    background: transparent;
    border: 1px solid $line;
    border-radius: 0;
}
QPushButton[segment="true"] {
    min-height: 34px;
    padding: 0 12px;
    border: 1px solid transparent;
    border-radius: 0;
    background: transparent;
    color: $text;
}
QPushButton[segment="true"]:hover {
    background-color: $surface_2;
}
QPushButton[segment="true"]:checked {
    background-color: $accent_tint;
    border-color: $accent;
}
QPushButton[segment="true"]:checked:hover {
    border-color: $accent_hover;
}
QPushButton[segment="true"]:disabled {
    color: $text_disabled;
}

/* ------------------------------------------------------------------ menus */
QMenu {
    background-color: $glass_strong_opaque;
    border: 1px solid $line;
    border-radius: 0;
    padding: 0;
}
QMenu::item {
    min-height: 34px;
    padding: 0 16px 0 12px;
    background: transparent;
    color: $text;
}
QMenu::item:selected {
    background-color: $surface_2;
    color: $text;
}
QMenu::item:disabled {
    color: $text_disabled;
}
QMenu::item:pressed {
    padding-top: 2px;
}
QMenu::separator {
    height: 1px;
    background-color: $line;
    margin: 0;
}

/* ---------------------------------------------------------------- chips */
QPushButton[chip="true"] {
    min-height: 28px;
    max-height: 28px;
    padding: 0 10px;
    border: 1px solid $line;
    border-radius: 0;
    background-color: $surface;
    color: $text;
}
QPushButton[chip="true"]:hover {
    border-color: $line_hover;
}
QPushButton#ChipClose {
    min-width: 20px;
    max-width: 20px;
    min-height: 20px;
    max-height: 20px;
    padding: 0;
    border: none;
    border-radius: 0;
    background: transparent;
}
QPushButton#ChipClose:hover {
    background-color: $surface_2;
}

/* ---------------------------------------------------------------- trees */
QTreeView, QListView, QListWidget, QTableWidget, QTableView {
    background-color: transparent;
    border: none;
    outline: 0;
    color: $text;
    alternate-background-color: transparent;
}
/* The selected row's 2px accent edge is painted by RowDelegate; letting Qt
   paint the decoration area with the highlight colour filled the branch
   indicator with a solid accent square. */
QTreeView, QTreeWidget {
    show-decoration-selected: 0;
}
QTreeView::item {
    min-height: 28px;
    padding: 0 6px;
    border: none;
    color: $text;
}
QTreeView::item:hover {
    background-color: $surface_2;
}
QTreeView::item:selected {
    background-color: $surface_2;
    color: $text;
}
QTreeView::item:disabled {
    color: $text_disabled;
}
QTreeView::branch {
    background: transparent;
    image: none;
    border: none;
}
QTreeView::branch:has-children:!has-siblings:closed,
QTreeView::branch:closed:has-children:has-siblings {
    image: url($chevron_right);
}
QTreeView::branch:open:has-children:!has-siblings,
QTreeView::branch:open:has-children:has-siblings {
    image: url($chevron_down);
}

/* ---------------------------------------------------------------- lists */
QListWidget::item, QListView::item {
    min-height: 34px;
    padding: 0 10px;
    border: none;
    border-bottom: 1px solid $line;
    color: $text;
}
QListWidget::item:hover, QListView::item:hover {
    background-color: $surface_2;
}
QListWidget::item:selected, QListView::item:selected {
    background-color: $surface_2;
    color: $text;
}
QListWidget::item:disabled, QListView::item:disabled {
    color: $text_disabled;
}

/* ---------------------------------------------------------------- tables */
QTableWidget, QTableView {
    border: 1px solid $line;
    gridline-color: $line;
}
QTableWidget::item, QTableView::item {
    min-height: 40px;
    padding: 0 8px;
    border: none;
    border-bottom: 1px solid $line;
    color: $text;
}
QTableWidget::item:hover, QTableView::item:hover {
    background-color: $surface_2;
}
QTableWidget::item:selected, QTableView::item:selected {
    background-color: $surface_2;
    color: $text;
}
QHeaderView {
    background-color: transparent;
    border: none;
}
QHeaderView::section {
    background-color: transparent;
    color: $text_muted;
    border: none;
    border-bottom: 1px solid $line;
    padding: 0 8px;
    min-height: 36px;
    font-size: 9pt;
    font-weight: 600;
}

/* ---------------------------------------------------------------- cards */
QFrame#Card {
    background: transparent;
    border: 1px solid $line;
    border-radius: 0;
}
QFrame#CardFooter {
    background-color: $surface;
    border: none;
    border-top: 1px solid $line;
    border-radius: 0;
}

/* ------------------------------------------------------------ accordion */
QToolButton#AccordionHeader {
    min-height: 40px;
    max-height: 40px;
    padding: 0 12px;
    border: none;
    border-bottom: 1px solid $line;
    border-radius: 0;
    background: transparent;
    color: $text;
    text-align: left;
}
QToolButton#AccordionHeader:hover {
    background-color: $surface_2;
}
QFrame#AccordionPanel {
    background: transparent;
    border: none;
    border-bottom: 1px solid $line;
}
QFrame#AccordionPanel[last="true"] {
    border-bottom: none;
}

/* --------------------------------------------------------------- badges */
QLabel[badge="danger"], QLabel[badge="success"],
QLabel[badge="warning"], QLabel[badge="info"] {
    font-size: 9pt;
    font-weight: 600;
    border: 1px solid $line;
    border-radius: 0;
    padding: 2px 8px;
}
QLabel[badge="danger"]  { color: $danger;  background-color: $danger_tint; }
QLabel[badge="success"] { color: $success; background-color: $success_tint; }
QLabel[badge="warning"] { color: $warning; background-color: $warning_tint; }
QLabel[badge="info"]    { color: $info;    background-color: $info_tint; }

/* -------------------------------------------------------------- avatars */
QLabel[avatar="sm"], QLabel[avatar="md"], QLabel[avatar="lg"] {
    background-color: $surface_2;
    border: 1px solid $line;
    border-radius: 0;
}
QLabel[avatar="sm"] { min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; }
QLabel[avatar="md"] { min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px; }
QLabel[avatar="lg"] { min-width: 48px; max-width: 48px; min-height: 48px; max-height: 48px; }

/* ------------------------------------------------------------- overlays */
QFrame#Dialog {
    background-color: $glass_strong_opaque;
    border: 1px solid $line;
    padding: 20px;
}
QFrame#Toast {
    min-width: 320px;
    max-width: 320px;
    background-color: $glass_strong_opaque;
    border: 1px solid $line;
}
QFrame#Alert {
    background-color: $glass_strong_opaque;
    border: 1px solid $line;
    padding: 10px 12px;
}
QToolTip {
    background-color: $text;
    color: $bg;
    border: none;
    padding: 4px 6px;
}

/* ------------------------------------------------- loading and empty states */
QFrame#Empty {
    background: transparent;
    border: 1px dashed $line;
    border-radius: 0;
}
QLabel#EmptyText {
    color: $text_muted;
}
QFrame#Skeleton, QLabel#Skeleton {
    background-color: $surface_2;
    border: none;
    border-radius: 0;
}

/* ------------------------------------------------------------- scrollbars */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background-color: $line;
    min-height: 30px;
    border-radius: 0;
}
QScrollBar::handle:vertical:hover {
    background-color: $line_hover;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 0;
}
QScrollBar::handle:horizontal {
    background-color: $line;
    min-width: 30px;
    border-radius: 0;
}
QScrollBar::handle:horizontal:hover {
    background-color: $line_hover;
}
QScrollBar::add-line, QScrollBar::sub-line {
    height: 0;
    width: 0;
}
QScrollBar::add-page, QScrollBar::sub-page {
    background: transparent;
}
"""
)


def stylesheet(accent: str = DEFAULT_ACCENT, *, tokens: Tokens | None = None) -> str:
    """The complete theme stylesheet for `accent`."""
    resolved = tokens or Tokens.dark(accent)
    files = assets(resolved)
    values = resolved.table()
    values.update(
        {
            "chevron_down": files.get("chevron-down.svg", ""),
            "chevron_up": files.get("chevron-up.svg", ""),
            "chevron_right": files.get("chevron-right.svg", ""),
            "chevron_left": files.get("chevron-left.svg", ""),
            "check": files.get("check.svg", ""),
            "radio_dot": files.get("radio-dot.svg", ""),
        }
    )
    return TEMPLATE.substitute(values)


def palette(accent: str = DEFAULT_ACCENT, *, tokens: Tokens | None = None):
    """A matching `QPalette` for the parts Qt paints without the stylesheet."""
    from PySide6.QtGui import QPalette

    resolved = tokens or Tokens.dark(accent)
    result = QPalette()

    def color(name: str):
        return resolved.qcolor(name)

    result.setColor(QPalette.ColorRole.Window, color("bg"))
    result.setColor(QPalette.ColorRole.WindowText, color("text"))
    result.setColor(QPalette.ColorRole.Base, color("surface_opaque"))
    result.setColor(QPalette.ColorRole.AlternateBase, color("bg"))
    result.setColor(QPalette.ColorRole.Text, color("text"))
    result.setColor(QPalette.ColorRole.Button, color("surface_opaque"))
    result.setColor(QPalette.ColorRole.ButtonText, color("text"))
    result.setColor(QPalette.ColorRole.BrightText, color("text"))
    result.setColor(QPalette.ColorRole.ToolTipBase, color("text"))
    result.setColor(QPalette.ColorRole.ToolTipText, color("bg"))
    result.setColor(QPalette.ColorRole.PlaceholderText, color("text_muted"))
    result.setColor(QPalette.ColorRole.Highlight, color("accent"))
    result.setColor(QPalette.ColorRole.HighlightedText, color("on_accent"))
    result.setColor(QPalette.ColorRole.Link, color("accent"))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        result.setColor(
            QPalette.ColorGroup.Disabled, role, resolved.qcolor("text", alpha=0.5)
        )
    result.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Highlight,
        resolved.qcolor("accent", alpha=0.5),
    )
    return result


def apply(app, accent: str = DEFAULT_ACCENT) -> Tokens:
    """Style a `QApplication` with the theme. Returns the resolved tokens."""
    resolved = Tokens.dark(accent)
    app.setStyleSheet(stylesheet(tokens=resolved))
    app.setPalette(palette(tokens=resolved))
    return resolved
