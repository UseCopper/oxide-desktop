"""The panel's colours, and the stylesheet built from them.

The bar, its menus and its dialogs are one surface with one palette, so the
values live here rather than in each widget. The custom-painted pieces (the bar
squares, the preview cells, the switcher cards) read the same tuples the
stylesheet is generated from, which is why a theme change is one call.

These are the old GTK panel's values, kept at the same numbers: the plate's
fill and alpha, the cells' plate, the weights, the paddings. The shape language
is sharp: those radii are zero, including the custom-painted cells. A Qt
stylesheet property is not always the same box as the GTK one it replaces
(``min-height`` does not include padding here), so the places that differ say
so where they are.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor

from . import config

# The bar's own fill. The compositor's window chrome reads the same values, so
# a titlebar and the panel are the same material.
BAR_PANEL = (32, 32, 32)
BAR_PANEL_ALPHA = 0.82
DIALOG_PANEL_ALPHA = 0.95
MENU_EDGE_ALPHA = 0.16
CELL_FILL_ALPHA = 0.05
CELL_EDGE_ALPHA = 0.12
CELL_EDGE_HOVER_ALPHA = 0.38
MENU_RADIUS = 0
CELL_RADIUS = 0
TITLE_COLOUR = (0.863, 0.863, 0.863)
CLOSE_IDLE = (0.55, 0.55, 0.55)
CLOSE_HOVER = (1.0, 1.0, 1.0)
CLOSE_HOVER_FILL_ALPHA = 0.12
MUTED = (0.78, 0.78, 0.78)
TASK_HOVER_ALPHA = 0.10
TASK_FOCUSED_ALPHA = 0.28
TEXT = "#e8e8e8"
FALLBACK_ICON = "application-x-executable"


@dataclass(frozen=True)
class Accent:
    red: int
    green: int
    blue: int

    @classmethod
    def parse(cls, value: str) -> "Accent":
        rgb = config.parse_hex(value)
        if rgb is None:
            rgb = config.parse_hex(config.DEFAULT_ACCENT) or (216, 216, 216)
        return cls(*rgb)

    def hex(self) -> str:
        return f"#{self.red:02x}{self.green:02x}{self.blue:02x}"

    def rgba(self, alpha: float) -> QColor:
        return QColor(self.red, self.green, self.blue, round(alpha * 255))

    def mixed(self, other: int, share: float) -> tuple[int, int, int]:
        return tuple(
            round(channel + (other - channel) * share)
            for channel in (self.red, self.green, self.blue)
        )  # type: ignore[return-value]


def white(alpha: float) -> QColor:
    return QColor(255, 255, 255, round(alpha * 255))


def bar_colour(alpha: float = BAR_PANEL_ALPHA) -> QColor:
    return QColor(BAR_PANEL[0], BAR_PANEL[1], BAR_PANEL[2], round(alpha * 255))


def stylesheet(accent: Accent) -> str:
    r, g, b = accent.red, accent.green, accent.blue
    return f"""
QWidget {{
    color: {TEXT};
    font-size: 10pt;
}}
QWidget#PanelWindow {{
    background: transparent;
}}
QWidget#Bar {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {BAR_PANEL_ALPHA});
}}
QLabel#Clock, QPushButton#ClockButton, QPushButton#QuickButton {{
    color: {TEXT};
    font-weight: 500;
    padding: 0 4px;
}}
QPushButton#ClockButton, QPushButton#QuickButton {{
    background: transparent;
    border: none;
    border-radius: 0;
    min-height: 30px;
}}
QPushButton#ClockButton:hover, QPushButton#QuickButton:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton:pressed {{
    margin-top: 2px;
    margin-bottom: -2px;
}}
/* The app menu opened by a right click: the bar's fill, the same radius. */
QFrame#ContextMenu {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {BAR_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: {MENU_RADIUS}px;
    padding: 4px;
}}
QPushButton#ContextRow {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: none;
    border-radius: {CELL_RADIUS}px;
    padding: 0 10px;
    min-height: 30px;
    text-align: left;
    color: {TEXT};
    font-weight: 500;
}}
QPushButton#ContextRow:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QLabel#LauncherEmpty {{
    color: rgba(232, 232, 232, 0.6);
    padding: 12px 10px;
}}
/* The app menu: one plate in a third place. */
QFrame#Launcher {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {BAR_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QLineEdit#LauncherSearch {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 0 8px;
    min-height: 36px;
    color: {TEXT};
    selection-background-color: rgb({r}, {g}, {b});
}}
QLineEdit#LauncherSearch:hover {{
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QLineEdit#LauncherSearch:focus {{
    border: 1px solid rgba({r}, {g}, {b}, 0.55);
}}
QPushButton#LauncherRow {{
    background: transparent;
    border: none;
    border-radius: {CELL_RADIUS}px;
    padding: 6px 8px;
    text-align: left;
    color: {TEXT};
    font-weight: 500;
}}
QPushButton#LauncherRow:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton#LauncherRow[picked="true"] {{
    background-color: rgba({r}, {g}, {b}, {TASK_FOCUSED_ALPHA});
}}
QWidget#LauncherFooter {{
    border-top: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
}}
QLabel#LauncherUser {{
    color: {TEXT};
    font-weight: 500;
}}
QFrame#QuickSettings, QFrame#CalendarPlate {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {DIALOG_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: 0;
}}
QLabel#QuickLabel {{
    color: rgba(232, 232, 232, 0.6);
    font-size: 9pt;
}}
QWidget#QuickViewport {{
    background: transparent;
}}
QPushButton#QuickTopButton, QPushButton#QuickBack,
QPushButton#QuickPageToggle, QComboBox#QuickCombo {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
    min-height: 28px;
    color: {TEXT};
}}
QPushButton#QuickTopButton {{
    min-width: 28px;
    max-width: 28px;
    padding: 0;
}}
QPushButton#QuickBattery {{
    background: transparent;
    border: none;
    min-height: 28px;
    color: {TEXT};
}}
QLabel#QuickUser {{
    color: {TEXT};
    font-size: 9pt;
}}
QLabel#QuickUserAvatar {{
    background: transparent;
}}
QWidget#QuickTile {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QToolButton#QuickTileMain {{
    background: transparent;
    border: none;
    color: {TEXT};
    font-size: 7.5pt;
    padding: 0;
}}
QToolButton#QuickTileMain:checked {{
    background-color: rgba({r}, {g}, {b}, {TASK_FOCUSED_ALPHA});
}}
QPushButton#QuickTileArrow {{
    background-color: rgba(255, 255, 255, 0.12);
    border: none;
    border-radius: 0;
    padding: 0;
}}
QPushButton#QuickTileArrow[active="true"] {{
    background-color: rgba({r}, {g}, {b}, 0.55);
}}
QListWidget#QuickList {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QSlider#QuickSlider {{
    min-height: 12px;
}}
QSlider#QuickSlider::groove:horizontal {{
    height: 4px;
    background-color: rgba(255, 255, 255, 0.12);
    border-radius: 0;
}}
QSlider#QuickSlider::sub-page:horizontal {{
    background-color: rgb({r}, {g}, {b});
    border-radius: 0;
}}
QSlider#QuickSlider::handle:horizontal {{
    width: 12px;
    height: 12px;
    margin: -4px 0;
    background-color: rgb({r}, {g}, {b});
}}
QCalendarWidget#CalendarGrid {{
    background-color: #242424;
    color: {TEXT};
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QCalendarWidget#CalendarGrid QWidget,
QCalendarWidget#CalendarGrid QTableView {{
    background-color: #242424;
    color: {TEXT};
    selection-background-color: rgb({r}, {g}, {b});
    selection-color: #ffffff;
}}
QCalendarWidget#CalendarGrid QToolButton {{
    background: transparent;
    border: none;
    color: {TEXT};
}}
QCalendarWidget#CalendarGrid QHeaderView::section {{
    background-color: #242424;
    color: rgba(232, 232, 232, 0.6);
    border: none;
}}
QListWidget#CalendarNotifications {{
    background-color: transparent;
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QPushButton#LauncherAction {{
    background: transparent;
    border: none;
    border-radius: {CELL_RADIUS}px;
    min-width: 28px;
    min-height: 30px;
    padding: 0 4px;
}}
QPushButton#LauncherAction:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QFrame#DialogPlate {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {DIALOG_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QLabel#DialogQuestion {{
    color: {TEXT};
    font-weight: 500;
}}
QFrame#DialogAppRow {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
}}
QLabel#DialogApp {{
    color: {TEXT};
    font-weight: 500;
}}
QFrame#DialogAppRow[state="quitted"] {{
    background-color: rgba(255, 255, 255, 0.02);
}}
QLabel#DialogApp[state="quitted"],
QLabel#DialogStatus[state="quitted"] {{
    color: rgba(232, 232, 232, 0.45);
}}
QLabel#DialogStatus {{
    color: rgba(232, 232, 232, 0.85);
    font-weight: 500;
}}
QLabel#DialogStatus[state="refusing"] {{
    color: rgb({r}, {g}, {b});
}}
QPushButton#DialogButton {{
    background: transparent;
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 0 14px;
    min-height: 30px;
    color: {TEXT};
    font-weight: 500;
}}
QPushButton#DialogButton:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QPushButton#DialogButton[kind="confirm"] {{
    background-color: rgba({r}, {g}, {b}, {TASK_FOCUSED_ALPHA});
    border-color: rgba({r}, {g}, {b}, {TASK_FOCUSED_ALPHA});
    color: #ffffff;
}}
QPushButton#DialogButton[kind="confirm"]:hover {{
    border-color: rgb({r}, {g}, {b});
}}
QPushButton#DialogButton:disabled,
QPushButton#DialogButton[kind="confirm"]:disabled {{
    background-color: rgba(255, 255, 255, 0.05);
    border-color: rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    color: rgba(232, 232, 232, 0.4);
}}
/* A notification is one of the panel's plates. Its edge is the cell edge, not
   the menu edge: it sits among windows, not against the bar. */
QFrame#Notification {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {DIALOG_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QFrame#Notification[critical="true"] {{
    border: 1px solid rgba({r}, {g}, {b}, 0.8);
}}
QLabel#NotificationApp {{
    color: rgba(232, 232, 232, 0.6);
    font-size: 11px;
}}
QLabel#NotificationSummary {{
    color: {TEXT};
    font-weight: 600;
}}
QLabel#NotificationBody {{
    color: rgba(232, 232, 232, 0.85);
}}
QPushButton#NotificationClose {{
    background: transparent;
    border: none;
    padding: 2px;
    min-width: 0;
    min-height: 0;
    color: rgba(232, 232, 232, 0.7);
}}
QPushButton#NotificationClose:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
    border-radius: {CELL_RADIUS}px;
}}
QPushButton#NotificationAction {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 0 10px;
    min-height: 30px;
    color: {TEXT};
    font-weight: 500;
}}
QPushButton#NotificationAction:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
/* The polkit prompt: the question's plate with a password field in it. */
QFrame#AuthPlate {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {DIALOG_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QLabel#AuthTitle {{
    color: #f2f2f2;
    font-size: 15pt;
    font-weight: 600;
}}
QLabel#AuthMessage {{
    color: rgba(232, 232, 232, 0.82);
}}
QLabel#AuthUser {{
    color: rgba(232, 232, 232, 0.6);
    font-size: 9pt;
}}
QLabel#AuthError {{
    color: #ff8a80;
    font-size: 9pt;
}}
QLineEdit#AuthEntry {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 0 8px;
    min-height: 36px;
    color: {TEXT};
}}
QLineEdit#AuthEntry:hover {{
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QLineEdit#AuthEntry:focus {{
    border: 1px solid rgba({r}, {g}, {b}, 0.55);
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 0.22);
    border-radius: 0;
    min-height: 6px;
}}
QScrollBar::handle:vertical:hover {{
    background: rgba(255, 255, 255, 0.42);
}}
QScrollBar::handle:vertical:pressed {{
    background: rgba(255, 255, 255, 0.55);
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QToolTip {{
    background-color: #2b2b2b;
    color: {TEXT};
    border: 1px solid rgba(255, 255, 255, 0.12);
    padding: 4px 8px;
}}
"""
