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
from pathlib import Path

from PySide6.QtGui import QColor

from . import config

_ASSETS = Path(__file__).resolve().parent.parent.parent / "assets"

# The bar's own fill. The compositor's window chrome reads the same values, so
# a titlebar and the panel are the same material.
BAR_PANEL = (28, 28, 28)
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
/* The right-hand side is not a plate: the status glyphs and the clock sit
   directly on the bar, divided by hairlines. */
QWidget#StatusCluster {{
    background: transparent;
    border: none;
}}
QWidget#QuickButton {{
    background: transparent;
    border: none;
}}
QWidget#QuickButton:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton#ClockButton {{
    background: transparent;
    border: none;
    border-radius: 0;
    min-height: 30px;
    padding: 0;
    color: {TEXT};
    font-weight: 500;
}}
QPushButton#ClockButton:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QFrame#StatusDivider {{
    background-color: rgba(255, 255, 255, 0.12);
    border: none;
}}
/* The tray sits just left of the status glyphs. Its icons are plain widgets;
   dragging them reorders the row, and the chevron opens the hidden icons. */
QWidget#TrayRow {{
    background: transparent;
    border: none;
}}
QWidget#TrayGlyph {{
    background: transparent;
    border: none;
}}
QWidget#TrayGlyph:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton#TrayArrow {{
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 0;
}}
QPushButton#TrayArrow:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QFrame#TrayOverflow {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {DIALOG_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: 0;
}}
QWidget#TrayOverflowRow {{
    background: transparent;
}}
QWidget#TrayOverflowRow:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QLabel#TrayOverflowLabel {{
    color: {TEXT};
}}
QLabel#ClockTime {{
    color: {TEXT};
    font-weight: 500;
    background: transparent;
}}
QPushButton:pressed {{
    margin-top: 2px;
    margin-bottom: -2px;
}}
/* The app menu: one plate; its actions are flat rows divided by hairlines. */
QFrame#ContextMenu {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {BAR_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 0;
    padding: 0;
}}
QPushButton#ContextRow {{
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 6px 10px;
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
QFrame#QuickSettings, QFrame#CalendarPlate {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {DIALOG_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: 0;
}}
QLabel#QuickLabel {{
    color: rgba(232, 232, 232, 0.6);
    font-size: 9pt;
    padding-left: 2px;
}}
QWidget#QuickPageHeader {{
    background: transparent;
}}
QWidget#QuickViewport {{
    background: transparent;
}}

QComboBox#QuickCombo {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
    min-height: 28px;
    color: {TEXT};
}}
/* The top strip is ghost buttons: no frame at rest, a plain fill on hover,
   and never a border that appears out of nowhere. */
QPushButton#QuickTopButton, QPushButton#QuickBack {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 0;
    min-height: 28px;
    color: {TEXT};
}}
QPushButton#QuickTopButton:hover, QPushButton#QuickBack:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
/* The closed combo's text starts at the frame edge without this. */
QComboBox#QuickCombo {{
    padding-left: 10px;
}}
/* Outlined controls brighten their border on hover; the fill stays put. */
QComboBox#QuickCombo:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
/* A menu is one plate. Its actions are flat rows with hairline separators,
   not a stack of outlined buttons. */
QFrame#MenuList {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QFrame#MenuSeparator {{
    background-color: rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border: none;
}}
QPushButton#MenuRow {{
    background: transparent;
    border: none;
    border-radius: 0;
    color: {TEXT};
    text-align: left;
    padding: 0 10px;
}}
QPushButton#MenuRow:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QPushButton#MenuRow:checked {{
    background-color: rgba({r}, {g}, {b}, {TASK_FOCUSED_ALPHA});
}}
/* The device dropdown is a small plate too, not the toolkit's white default.
   Its list is a separate popup window, so it needs its own rules. */
QComboBox#QuickCombo QListView {{
    background-color: rgba({BAR_PANEL[0]}, {BAR_PANEL[1]}, {BAR_PANEL[2]}, {DIALOG_PANEL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {MENU_EDGE_ALPHA});
    border-radius: 0;
    color: {TEXT};
    outline: none;
}}
QComboBox#QuickCombo QListView::item {{
    background: transparent;
    color: {TEXT};
    padding: 4px 8px;
    min-height: 24px;
}}
QComboBox#QuickCombo QListView::item:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QComboBox#QuickCombo QListView::item:selected {{
    background-color: rgba({r}, {g}, {b}, {TASK_FOCUSED_ALPHA});
    color: #ffffff;
}}
QComboBox#QuickCombo::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox#QuickCombo::down-arrow {{
    image: url({_ASSETS}/chevron-down.svg);
    width: 10px;
    height: 10px;
}}
QPushButton#QuickTopButton, QPushButton#QuickBack {{
    min-width: 28px;
    max-width: 28px;
    padding: 0;
}}
QLabel#QuickSubTitle {{
    color: {TEXT};
    font-size: 10pt;
    font-weight: 600;
}}
QLabel#QuickConfirmIcon {{
    background: transparent;
    margin-top: 12px;
    margin-bottom: 4px;
}}
QPushButton#QuickBattery {{
    background: transparent;
    border: none;
    min-height: 28px;
    color: {TEXT};
}}
QPushButton#QuickBattery:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QLabel#QuickUser {{
    color: {TEXT};
    font-size: 9pt;
}}
QLabel#QuickUserAvatar {{
    background: transparent;
}}
QFrame#QuickTile {{
    background: transparent;
    border: none;
}}
QPushButton#QuickTileBody {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
    padding: 0;
    text-align: left;
}}
/* The arrow sits flush against the body with no gap; each keeps its full
   outline, so the divider between them is two 1px lines. */
QPushButton#QuickTileBody:checked {{
    background-color: rgba({r}, {g}, {b}, {TASK_FOCUSED_ALPHA});
}}
/* The press dip is done by moving the whole tile; the generic pressed
   margins must not also shift the frame under its content. */
QPushButton#QuickTileBody:pressed {{
    margin-top: 0;
    margin-bottom: 0;
}}
QPushButton#QuickTileBody:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QLabel#QuickTileIcon {{
    background: transparent;
}}
QLabel#QuickTileTitle {{
    color: {TEXT};
    font-size: 9pt;
    font-weight: 500;
}}
QLabel#QuickTileSub {{
    color: rgba(232, 232, 232, 0.6);
    font-size: 7.5pt;
}}
QPushButton#QuickTileArrow {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
    padding: 0;
}}
QPushButton#QuickTileArrow[active="true"] {{
    background-color: rgba({r}, {g}, {b}, 0.40);
}}
QPushButton#QuickTileArrow:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QListWidget#QuickList {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QListWidget#QuickList::item {{
    background: transparent;
    border-bottom: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    padding: 6px 8px;
}}
QListWidget#QuickList::item:hover {{
    background-color: rgba(255, 255, 255, {TASK_HOVER_ALPHA});
}}
QWidget#QuickSliderSplit {{
    background: transparent;
    border: none;
}}
QFrame#QuickSliderRow {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
/* The arrow sits flush against the main frame with no gap; each keeps its
   full outline, so the divider between them is two 1px lines. */
QFrame#QuickSliderRow:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QPushButton#QuickSliderArrow {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
    padding: 0;
}}
QPushButton#QuickSliderArrow:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QSlider#QuickSlider {{
    min-height: 16px;
    background: transparent;
}}
QSlider#QuickSlider::groove:horizontal {{
    height: 4px;
    background-color: rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QSlider#QuickSlider::sub-page:horizontal {{
    background-color: rgb({r}, {g}, {b});
    border-radius: 0;
}}
QSlider#QuickSlider::handle:horizontal {{
    width: 16px;
    height: 16px;
    margin: -6px 0;
    background-color: rgb({r}, {g}, {b});
    border: none;
}}
/* The calendar: the panel's own month, not a stock widget with its own idea
   of what a header and a selected day look like. */
QWidget#CalendarMonthView {{
    background: transparent;
}}
QPushButton#CalendarNav {{
    background-color: rgba(255, 255, 255, {CELL_FILL_ALPHA});
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
    min-width: 26px;
    max-width: 26px;
    min-height: 26px;
    max-height: 26px;
    padding: 0;
}}
QPushButton#CalendarNav:hover {{
    border-color: rgba(255, 255, 255, {CELL_EDGE_HOVER_ALPHA});
}}
QLabel#CalendarTitle {{
    color: {TEXT};
    font-size: 11pt;
    font-weight: 600;
    background: transparent;
}}
QLabel#CalendarWeekday {{
    color: rgba(232, 232, 232, 0.5);
    font-size: 8pt;
    font-weight: 600;
    background: transparent;
}}
QPushButton#CalendarDay {{
    background-color: rgba(255, 255, 255, 0.03);
    border: 1px solid transparent;
    border-radius: 0;
    min-height: 34px;
    color: {TEXT};
}}
QPushButton#CalendarDay:hover {{
    background-color: rgba(255, 255, 255, 0.10);
}}
QPushButton#CalendarDay[outside="true"] {{
    color: rgba(232, 232, 232, 0.28);
}}
QPushButton#CalendarDay[today="true"] {{
    border-color: rgba(255, 255, 255, 0.55);
}}
QPushButton#CalendarDay[selected="true"] {{
    background-color: rgb({r}, {g}, {b});
    border-color: transparent;
    color: #ffffff;
}}
QListWidget#CalendarNotifications {{
    background-color: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border-radius: 0;
}}
QListWidget#CalendarNotifications::item {{
    background: transparent;
    border-radius: 0;
    border-bottom: 1px solid rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    padding: 6px 8px;
    color: {TEXT};
}}
QFrame#HeaderSeparator {{
    background-color: rgba(255, 255, 255, {CELL_EDGE_ALPHA});
    border: none;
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
