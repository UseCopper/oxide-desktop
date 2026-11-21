"""The panel's colours, and the stylesheet built from them.

The bar, its menus and its dialogs are one surface with one palette, so the
values live here rather than in each widget. The custom-painted pieces (the bar
squares, the preview cells, the switcher cards) read the same tuples the
stylesheet is generated from, which is why a theme change is one call.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor

from . import config

# The bar's own fill. The compositor's window chrome reads the same values, so
# a titlebar and the panel are the same material.
BAR_PANEL = (32, 32, 32)
BAR_PANEL_ALPHA = 0.82
MENU_EDGE_ALPHA = 0.16
CELL_FILL_ALPHA = 0.05
CELL_EDGE_ALPHA = 0.12
CELL_EDGE_HOVER_ALPHA = 0.38
MENU_RADIUS = 8
CELL_RADIUS = 6
TITLE_COLOUR = (0.863, 0.863, 0.863)
CLOSE_IDLE = (0.55, 0.55, 0.55)
CLOSE_HOVER = (1.0, 1.0, 1.0)
CLOSE_HOVER_FILL_ALPHA = 0.12
MUTED = (0.78, 0.78, 0.78)
TASK_HOVER_ALPHA = 0.10
TASK_FOCUSED_ALPHA = 0.28
ANSWER_HOVER_WASH = 0.20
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


def darken(colour: QColor, factor: float) -> QColor:
    return QColor(
        round(colour.red() * factor),
        round(colour.green() * factor),
        round(colour.blue() * factor),
        colour.alpha(),
    )


def stylesheet(accent: Accent) -> str:
    hover = accent.mixed(255, ANSWER_HOVER_WASH)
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
QLabel#Clock {{
    color: {TEXT};
    padding: 0 4px;
}}
QFrame#ContextMenu {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, 0.95);
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QPushButton#ContextRow {{
    background: transparent;
    border: none;
    border-radius: {CELL_RADIUS}px;
    padding: 7px 10px;
    text-align: left;
    color: {TEXT};
}}
QPushButton#ContextRow:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QLabel#LauncherEmpty {{
    color: rgba(232, 232, 232, 0.6);
    padding: 14px 8px;
}}
QFrame#Launcher {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {BAR_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QLineEdit#LauncherSearch {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 6px 8px;
    min-height: 22px;
    color: {TEXT};
    selection-background-color: {accent.hex()};
}}
QLineEdit#LauncherSearch:focus {{
    border: 1px solid rgba({accent.red}, {accent.green}, {accent.blue}, 0.55);
}}
QPushButton#LauncherRow {{
    background: transparent;
    border: none;
    border-radius: {CELL_RADIUS}px;
    padding: 6px 8px;
    text-align: left;
    color: {TEXT};
}}
QPushButton#LauncherRow:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton#LauncherRow[picked="true"] {{
    background-color: rgba({accent.red}, {accent.green}, {accent.blue}, {TASK_FOCUSED_ALPHA});
}}
QWidget#LauncherFooter {{
    border-top: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    padding-top: 8px;
}}
QLabel#LauncherUser {{
    color: {TEXT};
}}
QPushButton#LauncherAction {{
    background: transparent;
    border: none;
    border-radius: {CELL_RADIUS}px;
    min-width: 28px;
    min-height: 28px;
    padding: 2px;
}}
QPushButton#LauncherAction:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QFrame#DialogPlate {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, 0.95);
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QLabel#DialogQuestion {{
    color: #f2f2f2;
    font-size: 13pt;
    font-weight: 600;
}}
QFrame#DialogAppRow {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 7px 10px;
}}
QFrame#DialogAppRow[state="quitted"] {{
    background-color: rgba(255, 255, 255, 0.02);
}}
QLabel#DialogApp[state="quitted"] {{
    color: rgba(232, 232, 232, 0.45);
}}
QLabel#DialogStatus {{
    color: rgba(232, 232, 232, 0.85);
    font-weight: 500;
}}
QLabel#DialogStatus[state="quitted"] {{
    color: rgba(232, 232, 232, 0.45);
}}
QLabel#DialogStatus[state="refusing"] {{
    color: {accent.hex()};
}}
QPushButton#DialogButton {{
    background: transparent;
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 6px 14px;
    color: {TEXT};
    font-weight: 500;
}}
QPushButton#DialogButton:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton#DialogButton[kind="confirm"] {{
    background-color: rgba({accent.red}, {accent.green}, {accent.blue}, {TASK_FOCUSED_ALPHA});
    border-color: rgba({accent.red}, {accent.green}, {accent.blue}, {TASK_FOCUSED_ALPHA});
    color: #ffffff;
}}
QPushButton#DialogButton[kind="confirm"]:hover {{
    background-color: rgba({hover[0]}, {hover[1]}, {hover[2]}, {TASK_FOCUSED_ALPHA});
}}
QPushButton#DialogButton:disabled {{
    background-color: rgba(255, 255, 255, 0.05);
    color: rgba(232, 232, 232, 0.4);
}}
QFrame#Notification {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, 0.95);
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: {MENU_RADIUS}px;
}}
QFrame#Notification[critical="true"] {{
    border: 1px solid rgba({accent.red}, {accent.green}, {accent.blue}, 0.8);
}}
QLabel#NotificationApp {{
    color: rgba(232, 232, 232, 0.72);
    font-size: 8.5pt;
}}
QLabel#NotificationSummary {{
    color: #f2f2f2;
    font-weight: 600;
}}
QLabel#NotificationBody {{
    color: rgba(232, 232, 232, 0.85);
}}
QPushButton#NotificationClose {{
    background: transparent;
    border: none;
    border-radius: {CELL_RADIUS}px;
    min-width: 20px;
    min-height: 20px;
}}
QPushButton#NotificationClose:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton#NotificationAction {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: {CELL_RADIUS}px;
    padding: 4px 10px;
    color: {TEXT};
}}
QPushButton#NotificationAction:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QFrame#AuthPlate {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, 0.95);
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
    padding: 6px 8px;
    min-height: 24px;
    color: {TEXT};
}}
QLineEdit#AuthEntry:focus {{
    border: 1px solid rgba({accent.red}, {accent.green}, {accent.blue}, 0.55);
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
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 0.22);
    border-radius: 3px;
    min-height: 20px;
}}
QScrollBar::handle:vertical:hover {{
    background: rgba(255, 255, 255, 0.42);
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
