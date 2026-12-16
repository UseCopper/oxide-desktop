"""The panel's quick settings and the calendar behind the clock.

The quick plate is one frame with pages that slide sideways over the whole
frame, the way the settings window moves between categories. The main page is
deliberately small: a status row, the two controls this machine actually has,
and five grid tiles. Each tile puts the icon on the left, its label (and any
subtext, like the connected network) in the middle, and a subpage arrow on the
right. Everything with more detail has its own page with a back button; the
arrow opens it, the rest of the row changes the setting here.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QDate,
    QEasingCurve,
    QFileSystemWatcher,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import quick as quick_settings

from . import config, images, tasks, theme
from .status import _volume_icon, _wifi_icon
from .surfaces import ShieldedSurface

WIDTH = 360
MENU_GAP = 6
# Every page carries its own header, so the whole plate (headers included)
# slides as one. The viewport fits the main page exactly: status row, slider
# rows, then three evenly spaced tile rows. A machine without a backlight
# simply has no second slider row.
PLATE_MARGIN = 12
PLATE_EDGE_GAP = 10
# The plate frame's own outline (see QFrame#QuickSettings in theme.py): page
# and viewport widths must subtract it as well as the layout margins, or the
# pages end up wider than the viewport and their right edge gets clipped.
PLATE_BORDER = 1
STATUS_HEIGHT = 30
HEADER_HEIGHT = 30
SLIDER_ROW_HEIGHT = 40
TILE_HEIGHT = 56
TILE_GAP = 12
PAGE_SPACING = 10
GRID_ROWS = 3
# Pages that carry their own plate size. Everything else uses the full
# plate; the registry is per-page so more menus can shrink later.
COMPACT_WIDTH = {"session": 300}
VIEWPORT_NO_BACKLIGHT = (
    STATUS_HEIGHT
    + PAGE_SPACING
    + SLIDER_ROW_HEIGHT
    + PAGE_SPACING
    + GRID_ROWS * TILE_HEIGHT
    + (GRID_ROWS - 1) * TILE_GAP
)
VIEWPORT_FULL = VIEWPORT_NO_BACKLIGHT + SLIDER_ROW_HEIGHT + PAGE_SPACING
# The same page with no sound server either: the volume strip is gone too.
VIEWPORT_NO_SOUND = VIEWPORT_NO_BACKLIGHT - SLIDER_ROW_HEIGHT - PAGE_SPACING
# While the menu is up, the truth keeps arriving at this cadence. Heavy reads
# stay off the GUI thread; the serial guard makes late answers harmless.
OPEN_POLL_MS = 3000
# A tile is a button plus a fixed-width arrow strip. The strip never changes
# width when the tile turns on: only its colour does, so the grid stays put.
TILE_ARROW_WIDTH = 22


def _safe(call, default=None):
    try:
        return call()
    except Exception:  # noqa: BLE001 - a missing daemon is not a broken panel
        return default


def _warm_settings_imports() -> None:
    """Import every settings backend the workers touch.

    Must run on the GUI thread before any background work is submitted: a
    first import writes bytecode, and two threads doing that at once crash
    the interpreter. Afterwards every worker import is a cache hit.

    This also covers the bus bindings: network, bluetooth and power reach
    D-Bus through a lazily-imported `gi`, and first-importing that from a
    worker thread while the GUI thread is inside Qt segfaults (PySide's
    import hook is not safe against concurrent Qt activity). The settings
    package stays import-light on purpose; the panel opts into warming
    because it is the one using worker threads.
    """
    from oxide_settings import (  # noqa: F401 - warmed for worker threads
        bluetooth,
        display,
        network,
        peripherals,
        power,
        sound,
    )

    try:
        import gi

        gi.require_version("Gio", "2.0")
        gi.require_version("GLib", "2.0")
        from gi.repository import Gio, GLib  # noqa: F401 - warmed, see above
    except (ImportError, ValueError):
        # No bus bindings installed: the daemon reads already degrade to
        # their defaults through _safe, same as a missing daemon.
        pass


def _pref(key: str, default: str = "") -> str:
    try:
        return quick_settings.pref(key, default)
    except Exception:  # noqa: BLE001 - a broken file is no preference
        return default


def _set_pref(key: str, value: str) -> None:
    try:
        quick_settings.set_pref(key, value)
    except Exception:  # noqa: BLE001 - a read-only config is not a crash
        pass


def _icon(name: str, size: int = 14) -> QLabel:
    label = QLabel()
    label.setPixmap(images.asset_pixmap(name, size))
    label.setFixedSize(size, size)
    return label


class QuickCombo(QComboBox):
    """A device dropdown that stays inside the narrow quick-settings plate.

    A stock QComboBox sizes its popup to the longest item, which here is far
    wider than the 344px plate and hangs off the edge. The view is pinned to
    the combo's own width, and the popup is a small dark plate like the menu
    it belongs to (styled in theme.py).
    """

    def showPopup(self) -> None:  # noqa: N802 - Qt API
        super().showPopup()
        # Qt sizes the popup from the model's longest item and ignores the
        # view's fixed width. Pin the popup itself to the combo's width so it
        # stays inside the plate.
        popup = self.view().window()
        if popup is not self:
            popup.setFixedWidth(self.width())


class QuickTile(QFrame):
    """One grid row: a main button plus a separate arrow button.

    Two outlined buttons with a gap between them: the body (icon, title,
    subtext) toggles the setting, the arrow opens the detail page.
    """

    def __init__(
        self,
        key: str,
        title: str,
        icon_name: str,
        action,
        parent=None,
        checkable: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("QuickTile")
        self.key = key
        self._action = action

        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(0)

        # A real button: it presses down, release-outside cancels, and Space
        # activates it when focused. The labels stay mouse-transparent so
        # every click lands on the button itself. The :pressed margin rule
        # cannot move a custom layout, so the whole tile dips while held and
        # the icon and labels ride along with it as one piece.
        self.body = QPushButton(self)
        self.body.setObjectName("QuickTileBody")
        self.body.setCheckable(checkable)
        # A button with a layout gets a Fixed vertical policy; the body must
        # fill the row instead.
        self.body.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )
        self.body.clicked.connect(lambda: self._action())
        self.body.pressed.connect(self._press_tile)
        self.body.released.connect(self._release_tile)
        self._press_dy = 0
        self._press_base = QPoint()
        body_line = QHBoxLayout(self.body)
        body_line.setContentsMargins(12, 1, 12, 1)
        body_line.setSpacing(10)

        icon = QLabel(self.body)
        icon.setObjectName("QuickTileIcon")
        icon.setPixmap(images.asset_pixmap(icon_name, 22))
        icon.setFixedSize(22, 22)
        self.icon = icon
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        body_line.addWidget(icon)

        text = QWidget(self.body)
        text.setObjectName("QuickTileText")
        text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        # A box exactly as tall as its labels: a taller box makes Qt spread the
        # extra space between the title and its subtext.
        text.setFixedHeight(16)
        self.text_widget = text
        text_layout = QVBoxLayout(text)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(0)
        self.title_label = QLabel(title, text)
        self.title_label.setObjectName("QuickTileTitle")
        self.title_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.title_label.setFixedHeight(16)
        self.title_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self.subtitle_label = QLabel(text)
        self.subtitle_label.setObjectName("QuickTileSub")
        self.subtitle_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.subtitle_label.setFixedHeight(12)
        self.subtitle_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self.subtitle_label.hide()
        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.subtitle_label)
        body_line.addWidget(text, 1, Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(self.body, 1)

    def set_checked(self, checked: bool) -> None:
        if self.body.isCheckable():
            self.body.setChecked(checked)

    def _press_tile(self) -> None:
        # Only the main button dips, content riding along with it; the arrow
        # stays put. The generic pressed margins are neutralized below so the
        # frame cannot drift apart from its content mid-press.
        if self._press_dy == 0:
            self._press_base = self.body.pos()
            self.body.move(self._press_base + QPoint(0, 2))
            self._press_dy = 2

    def _release_tile(self) -> None:
        if self._press_dy:
            self.body.move(self._press_base)
            self._press_dy = 0

    def set_title(self, text: str) -> None:
        self.title_label.setText(text)

    def set_icon_pixmap(self, pixmap) -> None:
        self.icon.setPixmap(pixmap)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))
        self.text_widget.setFixedHeight(28 if text else 16)


class QuickSwitch(QAbstractButton):
    """The panel's switch: Oxide Settings' 130ms sliding knob, painted here.

    A QVariantAnimation drives a float from 0 to 1 and paintEvent draws the
    knob at ``x = 3 + offset * 18``. Colours snap at toggle time; only the
    knob moves, the same way Settings' Switch behaves.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(40, 22)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._hover = False
        self._offset = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(130)
        self._animation.valueChanged.connect(self._animate)
        self.toggled.connect(self._toggled)

    def _toggled(self, checked: bool) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()

    def _animate(self, value: float) -> None:
        self._offset = float(value)
        self.update()

    def set_checked(self, checked: bool) -> None:
        # A sync from the daemon must move the knob but must not fire the
        # app's callback again (that would toggle the daemon recursively).
        if self.isChecked() == checked:
            return
        blocked = self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(blocked)
        self._toggled(checked)

    def enterEvent(self, _event) -> None:  # noqa: N802 - Qt API
        self._hover = True
        self.update()

    def leaveEvent(self, _event) -> None:  # noqa: N802 - Qt API
        self._hover = False
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = theme.Accent.parse(config.accent_hex())
        if self.isChecked():
            track = accent.rgba(0.65)
        else:
            track = QColor(255, 255, 255, 38)
        border = QColor(255, 255, 255)
        border.setAlphaF(0.38 if self._hover else 0.12)
        painter.setPen(QPen(border, 1))
        painter.setBrush(track)
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

        # Centred in the 22px track: (22 - 14) / 2 = 4px on both sides.
        x = 3 + self._offset * 18
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255) if self.isChecked() else QColor(232, 232, 232))
        painter.drawRect(int(x), 4, 14, 14)
        painter.end()


class QuickRadio(QAbstractButton):
    """Oxide Settings' radio dot, repainted for the panel.

    A 22x22 painted indicator: a dim ring at rest, an accent ring with a
    filled accent dot when checked. Transparent to the mouse so the whole
    row handles clicks.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = theme.Accent.parse(config.accent_hex())
        rect = self.rect().adjusted(2, 2, -2, -2)
        if self.isChecked():
            color = accent.rgba(1.0)
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(rect.adjusted(5, 5, -5, -5))
        else:
            color = QColor(255, 255, 255, 140 if self.underMouse() else 76)
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect)
        painter.end()


class QuickSettings(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        # Plates are built on the GUI thread, so warm every settings backend
        # here: a first import compiles bytecode, and racing that against a
        # worker thread segfaults the interpreter. Every background read and
        # write below then hits an already-imported module.
        _warm_settings_imports()
        self.plate = QFrame(self)
        self.plate.setObjectName("QuickSettings")
        self.plate.setFixedWidth(WIDTH)
        self.set_content(self.plate)
        self._current = "main"
        self._page_serial = 0
        self._tiles: dict[str, QuickTile] = {}
        self._arrows: dict[str, QPushButton] = {}
        self._tile_rows: list[tuple[QWidget, tuple[str, ...]]] = []
        self._tiles_order = tuple(quick_settings.tiles())
        self._stay_awake_cookie: int | None = None
        # Which pages their hardware allows; everything is available until a
        # real answer says otherwise.
        self._page_availability: dict[str, bool] = {}
        self._animations: list = []
        # Refresh generations: only the latest background read may paint.
        # Sliders write through the coalescing writer below instead, so a
        # drag applies the newest value without ever blocking the GUI thread.
        self._refresh_serial = 0
        self._last_state: dict | None = None
        self._writer = tasks.CoalescingWriter()
        # A menu that is up keeps reading the truth: media keys and other
        # apps change the volume, the radio changes on its own, a battery is
        # plugged in. The open's own refresh and this poll share one path.
        self._poll = QTimer(self)
        self._poll.setInterval(OPEN_POLL_MS)
        self._poll.timeout.connect(self._poll_state)
        # Last known default devices, refreshed with every snapshot. Slider
        # drags write through these names without paying for a snapshot.
        self._live_target: dict[str, str | None] = {}
        # The volume slider rows' icons, kept so they can follow the level.
        self._volume_icons: list = []
        self._build()
        # Settings -> Quick Settings owns this file; watch its directory so
        # adding, removing or reordering tiles shows up live.
        self._config_watch = QFileSystemWatcher(self)
        self._config_dir = quick_settings.config_path().parent
        try:
            self._config_dir.mkdir(parents=True, exist_ok=True)
            self._config_watch.addPath(str(self._config_dir))
        except OSError:
            pass
        self._config_watch.directoryChanged.connect(self._quick_config_changed)
        # A panel respawn should restore an inhibitor the person left on.
        if quick_settings.stay_awake():
            self._restore_stay_awake()
        # The first open must show real values, not the sliders' construction
        # defaults. Warm the cache while the menu is still hidden; opening
        # later paints this snapshot instantly and only corrects it in the
        # background.
        self._prefetch_state()

    # ------------------------------------------------------------- structure

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(PLATE_MARGIN, PLATE_MARGIN, PLATE_MARGIN, PLATE_MARGIN)
        outer.setSpacing(0)

        # Each page carries its own header, so headers slide with their page
        # and never need a second animation.
        self.viewport = QWidget(self.plate)
        self.viewport.setObjectName("QuickViewport")
        self.viewport.setFixedHeight(VIEWPORT_NO_BACKLIGHT)
        outer.addWidget(self.viewport)

        self.pages: dict[str, QWidget] = {
            "main": self._main_page(),
            "wifi": self._wifi_page(),
            "bluetooth": self._bluetooth_page(),
            "power": self._power_page(),
            "sound": self._sound_page(),
            "session": self._session_page(),
        }
        for name, page in self.pages.items():
            page.setGeometry(
                0, 0, self._content_width(WIDTH), self.viewport.height()
            )
            page.hide()
        self.pages["main"].show()

    def _status_row(self, parent: QWidget) -> QWidget:
        row = QWidget(parent)
        row.setObjectName("QuickStatusRow")
        row.setFixedHeight(STATUS_HEIGHT)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        # Tight: the top strip is a cluster of square icon buttons, not a
        # spread-out toolbar.
        layout.setSpacing(2)

        avatar = QLabel(row)
        avatar.setObjectName("QuickUserAvatar")
        avatar.setPixmap(images.asset_pixmap("person.svg", 16))
        avatar.setFixedSize(16, 16)
        layout.addWidget(avatar)
        name = QLabel(self._user_name(), row)
        name.setObjectName("QuickUser")
        layout.addWidget(name, 1)
        layout.addStretch(1)

        self.battery = QPushButton(row)
        self.battery.setObjectName("QuickBattery")
        self.battery.setMinimumWidth(44)
        self.battery.clicked.connect(lambda: self._show_page("power"))
        layout.addWidget(self.battery)

        for icon, tip, action in (
            ("settings.svg", "All settings", self._open_settings),
            ("lock.svg", "Lock", self._lock),
            ("logout.svg", "Log out", lambda: self._ask_confirm("logout")),
            ("power.svg", "Shut down", lambda: self._ask_confirm("shutdown")),
        ):
            button = QPushButton(row)
            button.setObjectName("QuickTopButton")
            button.setIcon(images.asset_pixmap(icon, 14))
            button.setIconSize(QSize(14, 14))
            button.setToolTip(tip)
            button.clicked.connect(action)
            layout.addWidget(button)
        return row

    @staticmethod
    def _user_name() -> str:
        import os

        return os.environ.get("USER") or os.environ.get("LOGNAME") or "user"

    def _main_page(self) -> QWidget:
        page = QWidget(self.viewport)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(PAGE_SPACING)
        layout.addWidget(self._status_row(page))

        self.volume = self._slider()
        self.volume.valueChanged.connect(self._set_volume)
        self.volume_row = self._slider_strip(page, "volume.svg", self.volume, "sound")
        layout.addWidget(self.volume_row)

        self.backlight = self._slider()
        self.backlight.valueChanged.connect(self._set_backlight)
        self.backlight_row = self._slider_strip(page, "sun.svg", self.backlight)
        layout.addWidget(self.backlight_row)

        self._tile_grid_widget = QWidget(page)
        self._tile_grid_widget.setObjectName("QuickTileGrid")
        self._tile_grid_layout = QVBoxLayout(self._tile_grid_widget)
        self._tile_grid_layout.setContentsMargins(0, 0, 0, 0)
        self._tile_grid_layout.setSpacing(TILE_GAP)
        layout.addWidget(self._tile_grid_widget)
        self._populate_tiles()
        return page

    @staticmethod
    def _slider() -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName("QuickSlider")
        slider.setRange(0, 100)
        return slider

    def _slider_strip(
        self, parent: QWidget, icon_name: str, slider: QSlider, page: str | None = None
    ) -> QWidget:
        """A slider row: a framed main button, plus a joined arrow button.

        With an arrow the two are connected split buttons: no gap between
        them, the main frame drops its right border and the arrow's left
        border becomes the divider. Without an arrow the main frame stands
        alone with all four borders.
        """
        wrap = QWidget(parent)
        wrap.setObjectName("QuickSliderSplit")
        wrap.setFixedHeight(SLIDER_ROW_HEIGHT)
        line = QHBoxLayout(wrap)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(0)

        main = QFrame(wrap)
        main.setObjectName("QuickSliderRow")
        main.setFixedHeight(SLIDER_ROW_HEIGHT)
        main_line = QHBoxLayout(main)
        # Room for the thumb at the row's right edge; with an arrow the gap
        # to the arrow does it, without one the margin does.
        main_line.setContentsMargins(12, 1, 12, 1)
        main_line.setSpacing(10)
        icon = _icon(icon_name, 18)
        if icon_name == "volume.svg":
            self._volume_icons.append(icon)
        main_line.addWidget(icon)
        main_line.addWidget(slider, 1)
        line.addWidget(main, 1)

        if page is not None:
            arrow = QPushButton(wrap)
            arrow.setObjectName("QuickSliderArrow")
            arrow.setIcon(images.asset_pixmap("chevron-right.svg", 14))
            arrow.setIconSize(QSize(14, 14))
            arrow.setFixedSize(20, SLIDER_ROW_HEIGHT)
            arrow.setToolTip("Sound")
            arrow.clicked.connect(lambda: self._show_page(page))
            line.addWidget(arrow)
        return wrap

    def _page_header(
        self, parent: QWidget, title: str, switch: QuickSwitch | None = None
    ) -> QWidget:
        """Back arrow, title, and optional toggle for one subpage."""
        row = QWidget(parent)
        row.setObjectName("QuickPageHeader")
        row.setFixedHeight(HEADER_HEIGHT)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        back = QPushButton(row)
        back.setObjectName("QuickBack")
        back.setIcon(images.asset_pixmap("chevron-left.svg", 14))
        back.setIconSize(QSize(14, 14))
        back.setToolTip("Back")
        # 28px content + 1px borders = 30px total: matches the header row, so
        # no outline gets clipped.
        back.setFixedSize(30, 30)
        back.clicked.connect(self._back)
        line.addWidget(back)
        label = QLabel(title, row)
        label.setObjectName("QuickSubTitle")
        line.addWidget(label, 1)
        if switch is not None:
            line.addWidget(switch)
        return row

    @staticmethod
    def _arrow() -> QPushButton:
        button = QPushButton()
        button.setObjectName("QuickTileArrow")
        button.setIcon(images.asset_pixmap("chevron-right.svg", 14))
        button.setFlat(True)
        return button

    def _tile(
        self,
        key: str,
        text: str,
        icon_name: str,
        action,
        page: str | None,
        checkable: bool = True,
    ) -> QWidget:
        item = QuickTile(
            key, text, icon_name, action, self.viewport, checkable=checkable
        )
        item.setFixedHeight(TILE_HEIGHT)
        self._tiles[key] = item

        if page is not None:
            arrow = self._arrow()
            arrow.setProperty("active", "false")
            # As tall as the row: it is its own outlined button now, not a
            # strip inside the body's frame.
            arrow.setFixedSize(TILE_ARROW_WIDTH, TILE_HEIGHT)
            arrow.clicked.connect(lambda: self._show_page(page))
            item.layout().addWidget(arrow)
            self._arrows[key] = arrow
        return item

    def _tile_spec(
        self, key: str
    ) -> tuple[str, str, object, str | None, bool] | None:
        """The panel behaviour behind one catalog tile id."""
        tile = quick_settings.TILE_BY_ID.get(key)
        if tile is None:
            return None
        definitions = {
            "wifi": (self._toggle_wifi, "wifi", True),
            "bluetooth": (self._toggle_bluetooth, "bluetooth", True),
            "power": (self._cycle_profile, "power", True),
            "night": (self._toggle_night, None, True),
            "airplane": (self._toggle_airplane, None, True),
            "dnd": (self._toggle_dnd, None, True),
            "output": (self._cycle_output, None, False),
            "mic": (self._toggle_mic, "sound", True),
            "touchpad": (self._toggle_touchpad, None, True),
            "wwan": (self._toggle_wwan, None, True),
            "stay-awake": (self._toggle_stay_awake, None, True),
        }
        action, page, checkable = definitions.get(
            key, (self._no_tile_action, None, False)
        )
        return tile.title, tile.icon, action, page, checkable

    def _no_tile_action(self) -> None:
        pass

    def _populate_tiles(self) -> None:
        """(Re)build the tile grid from the remembered order."""
        for row_widget, _keys in self._tile_rows:
            self._tile_grid_layout.removeWidget(row_widget)
            row_widget.hide()
            row_widget.setParent(None)
            row_widget.deleteLater()
        self._tile_rows = []
        self._tiles = {}
        self._arrows = {}

        specs = []
        for key in quick_settings.tiles():
            spec = self._tile_spec(key)
            if spec is not None:
                title, icon_name, action, page, checkable = spec
                specs.append((key, title, icon_name, action, page, checkable))
        for start in range(0, len(specs), 2):
            row_specs = specs[start : start + 2]
            row_widget = QWidget(self._tile_grid_widget)
            row_widget.setObjectName("QuickTileRow")
            line = QHBoxLayout(row_widget)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(TILE_GAP)
            keys: list[str] = []
            for key, title, icon_name, action, page, checkable in row_specs:
                keys.append(key)
                line.addWidget(
                    self._tile(
                        key, title, icon_name, action, page, checkable=checkable
                    ),
                    1,
                )
            self._tile_grid_layout.addWidget(row_widget)
            self._tile_rows.append((row_widget, tuple(keys)))
        self._tile_grid_widget.setVisible(bool(specs))

    def _quick_config_changed(self, _directory: str = "") -> None:
        if str(self._config_dir) not in self._config_watch.directories():
            try:
                self._config_watch.addPath(str(self._config_dir))
            except OSError:
                pass
        order = tuple(quick_settings.tiles())
        if order == self._tiles_order:
            return
        self._tiles_order = order
        self._reload_tiles()

    def _reload_tiles(self) -> None:
        self._populate_tiles()
        state = self._last_state
        if state is not None:
            self._apply_state("main", state, snap_sizes=False, cached=True)
            backlight = state.get("brightness") is not None
            sound = state.get("sound_available", True)
            rows = self._rows_for_state(state)
        else:
            from oxide_settings import display as _display

            backlight = _safe(_display.brightness) is not None
            sound = True
            rows = self._visible_main_rows()
        self._fit_viewport(backlight, sound, rows=rows)
        if self.is_open():
            self.panel.update_mask()

    def _subpage(
        self, title: str, switch: QuickSwitch | None = None
    ) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget(self.viewport)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(PAGE_SPACING)
        layout.addWidget(self._page_header(page, title, switch))
        return page, layout

    def _wifi_page(self) -> QWidget:
        self.wifi_switch = QuickSwitch()
        self.wifi_switch.toggled.connect(self._toggle_wifi)
        page, layout = self._subpage("Wi-Fi", self.wifi_switch)
        self._wifi_networks = QListWidget()
        self._wifi_networks.setObjectName("QuickList")
        self._wifi_networks.itemClicked.connect(
            lambda item: _safe(lambda: self._connect_wifi(item.text()))
        )
        layout.addWidget(self._wifi_networks)
        return page

    def _bluetooth_page(self) -> QWidget:
        self.bluetooth_switch = QuickSwitch()
        self.bluetooth_switch.toggled.connect(self._toggle_bluetooth)
        page, layout = self._subpage("Bluetooth", self.bluetooth_switch)
        self._bluetooth_devices = QListWidget()
        self._bluetooth_devices.setObjectName("QuickList")
        self._bluetooth_devices.itemClicked.connect(
            lambda item: self._connect_device(item.text())
        )
        layout.addWidget(self._bluetooth_devices)
        return page

    def _power_page(self) -> QWidget:
        page, layout = self._subpage("Power Mode")
        self._profiles: dict[str, QPushButton] = {}
        group = QButtonGroup(page)
        group.setExclusive(True)
        # One menu plate, not three separate buttons: the actions are flat
        # rows with a hairline rule between them.
        menu = QFrame(page)
        menu.setObjectName("MenuList")
        rows_layout = QVBoxLayout(menu)
        rows_layout.setContentsMargins(0, 0, 0, 0)
        rows_layout.setSpacing(0)
        for index, (key, label) in enumerate(
            (
                ("power-saver", "Power Saver"),
                ("balanced", "Balanced"),
                ("performance", "Performance"),
            )
        ):
            if index:
                separator = QFrame(menu)
                separator.setObjectName("MenuSeparator")
                separator.setFixedHeight(1)
                rows_layout.addWidget(separator)
            row = QPushButton(menu)
            row.setObjectName("MenuRow")
            row.setFlat(True)
            row.setCheckable(True)
            row.setFixedHeight(44)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 1, 10, 1)
            row_layout.setSpacing(10)
            dot = QuickRadio(row)
            dot.setChecked(False)
            row.toggled.connect(dot.setChecked)
            row_layout.addWidget(dot)
            text = QLabel(label, row)
            text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            row_layout.addWidget(text, 1)
            row.clicked.connect(
                lambda _checked=False, mode=key: self._set_profile(mode)
            )
            group.addButton(row)
            self._profiles[key] = row
            rows_layout.addWidget(row)
        layout.addWidget(menu)
        # Without a stretch the box spreads the slack between the fixed rows.
        layout.addStretch(1)
        return page

    def _sound_page(self) -> QWidget:
        page, layout = self._subpage("Sound")
        # Tight inside a device's label/combo/slider group, air between the
        # two groups. One uniform gap made the pairs hard to read.
        layout.setSpacing(16)

        self._output_combo = QuickCombo()
        self._output_combo.setObjectName("QuickCombo")
        self._output_combo.currentIndexChanged.connect(self._set_default_output)
        self._output = self._slider()
        self._output.valueChanged.connect(self._set_volume)
        self._output_group = self._device_group(
            page, "Output", self._output_combo, self._output, "volume.svg"
        )
        layout.addWidget(self._output_group)

        self._input_combo = QuickCombo()
        self._input_combo.setObjectName("QuickCombo")
        self._input_combo.currentIndexChanged.connect(self._set_default_input)
        self._input = self._slider()
        self._input.valueChanged.connect(self._set_input)
        self._input_group = self._device_group(
            page, "Microphone", self._input_combo, self._input, "microphone.svg"
        )
        layout.addWidget(self._input_group)
        layout.addStretch(1)
        return page

    def _device_group(
        self, parent: QWidget, title: str, combo: QWidget, slider: QSlider, icon: str
    ) -> QWidget:
        group = QWidget(parent)
        group.setObjectName("QuickDeviceGroup")
        rows = QVBoxLayout(group)
        # Inset the whole group: the label gets air on the left and the framed
        # slider keeps the same air on the right.
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(8)
        label = QLabel(title, group)
        label.setObjectName("QuickLabel")
        rows.addWidget(label)
        rows.addWidget(combo)
        rows.addWidget(self._slider_strip(group, icon, slider))
        return group

    def _session_page(self) -> QWidget:
        """The launcher's answer, as a page: big icon, question, two answers."""
        page, layout = self._subpage("Session")
        self.confirm_icon = QLabel(page)
        self.confirm_icon.setObjectName("QuickConfirmIcon")
        self.confirm_icon.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.confirm_icon)
        self.confirm_question = QLabel(page)
        self.confirm_question.setObjectName("DialogQuestion")
        self.confirm_question.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.confirm_question)
        layout.addStretch(1)

        answers = QWidget(page)
        answers_row = QHBoxLayout(answers)
        answers_row.setContentsMargins(0, 0, 0, 0)
        answers_row.setSpacing(10)
        cancel = QPushButton("Cancel", answers)
        cancel.setObjectName("DialogButton")
        cancel.setFlat(True)
        cancel.clicked.connect(self._back)
        answers_row.addWidget(cancel)
        answers_row.addStretch(1)
        self.confirm_cancel = cancel
        self.confirm_button = QPushButton("Log out", answers)
        self.confirm_button.setObjectName("DialogButton")
        self.confirm_button.setProperty("kind", "confirm")
        self.confirm_button.clicked.connect(self._confirm_action)
        answers_row.addWidget(self.confirm_button)
        layout.addWidget(answers)
        return page

    # ------------------------------------------------------------ transitions

    def _show_page(self, name: str) -> None:
        if name == self._current or name not in self.pages:
            return
        if not self._page_availability.get(name, True):
            # The tile is hidden; nothing may route here either.
            return
        # Commit synchronously: a Back pressed mid-slide must act on the
        # real target, not be swallowed by the early return above.
        self._page_serial += 1
        serial = self._page_serial
        self._stop_animations()
        # The outgoing page is whatever is on screen: the settled page, or
        # the incoming page of an interrupted transition.
        old = self.pages[self._current]
        self._current = name
        new = self.pages[name]
        old_view_w = self.viewport.width()
        new_plate_w, new_view_h = self._page_size(name)
        new_view_w = self._content_width(new_plate_w)
        # Slide by the wider frame: with different page sizes the old width
        # alone leaves a sliver of the outgoing page on screen.
        step = max(old_view_w, new_view_w)
        if name == "main":
            step = -step

        self._refresh_page(name)
        old_plate_w = self.plate.width()
        old_view_h = self.viewport.height()
        # Pages keep their own size mid-flight; only the frame morphs around
        # them. Resizing the pages to the moving frame is what squeezed the
        # content until it settled.
        new.setGeometry(step, 0, new_view_w, new_view_h)
        for pg in self.pages.values():
            if pg is not old and pg is not new:
                pg.hide()
                pg.resize(new_view_w, new_view_h)
            else:
                pg.show()
        old.raise_()

        def slide(widget: QWidget, start: QPoint, end: QPoint) -> QPropertyAnimation:
            animation = QPropertyAnimation(widget, b"pos", self.plate)
            animation.setStartValue(start)
            animation.setEndValue(end)
            animation.setDuration(220)
            animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
            return animation

        # Start from live positions so an interrupted slide continues
        # smoothly instead of snapping back to the beginning.
        animations = [
            slide(old, old.pos(), QPoint(-step, 0)),
            slide(new, new.pos(), QPoint(0, 0)),
        ]
        if (old_plate_w, old_view_h) != (new_plate_w, new_view_h):
            # The plate grows or shrinks around the sliding pages on the
            # same clock and curve, so size and position stay one motion.
            morph = QVariantAnimation(self.plate)
            morph.setStartValue(0.0)
            morph.setEndValue(1.0)
            morph.setDuration(220)
            morph.setEasingCurve(QEasingCurve.Type.InOutQuad)

            def apply(
                t: float,
                ow: int = old_plate_w,
                oh: int = old_view_h,
                nw: int = new_plate_w,
                nh: int = new_view_h,
            ) -> None:
                w = round(ow + (nw - ow) * t)
                h = round(oh + (nh - oh) * t)
                self._anchor(w, h)

            morph.valueChanged.connect(apply)
            animations.append(morph)

        def finished() -> None:
            if serial != self._page_serial:
                return
            old.hide()
            new.raise_()

        animations[-1].finished.connect(finished)
        self._animations = animations
        for animation in animations:
            animation.start()

    def _stop_animations(self) -> None:
        """Stop every running page animation without running its cleanup."""
        for animation in self._animations:
            try:
                animation.stop()
            except RuntimeError:
                pass
        self._animations = []

    def _back(self) -> None:
        self._show_page("main")

    # ---------------------------------------------------------------- state

    def open_at(self) -> None:
        self._page_serial += 1
        self._stop_animations()
        for page in self.pages.values():
            if page is self.pages["main"]:
                page.show()
                page.setGeometry(
                    0, 0, self.viewport.width(), self.viewport.height()
                )
            else:
                page.hide()
        self._current = "main"
        self._confirmation = None
        session = getattr(self.panel, "session", None)
        closing = session is not None and session.is_closing()
        self._set_confirming(closing)
        # The prefetched state already carries the answers; pay the sysfs
        # read only when the prefetch has not landed yet.
        from oxide_settings import display as _display

        state = self._last_state
        has_backlight = (
            state["brightness"] is not None
            if state is not None
            else _safe(_display.brightness) is not None
        )
        has_sound = state.get("sound_available", True) if state is not None else True
        self._fit_viewport(has_backlight, has_sound, rows=self._rows_for_state(state))
        # Activate the layout tree so the viewport rect is real; without this
        # the pages below are sized from its pre-layout width on first open.
        self.plate.adjustSize()
        # Final sizes are known only after the plate has settled.
        for page in self.pages.values():
            page.setGeometry(0, 0, self.viewport.width(), self.viewport.height())
        self._anchor(self.plate.width(), self.viewport.height())
        self._refresh_page("main", snap_sizes=True)
        super().open_at()
        self._poll.start()

    def prewarm(self) -> None:
        """Size and render the plate at its open geometry, minus the opens.

        The quick menu is the one surface whose open-time size depends on a
        read (is there a backlight), so its prewarm mirrors `open_at`'s
        geometry without touching the channel — and decodes the status-icon
        variants that the first paint would otherwise decode mid-click.
        """
        from oxide_settings import display as _display

        state = self._last_state
        has_backlight = (
            state["brightness"] is not None
            if state is not None
            else _safe(_display.brightness) is not None
        )
        has_sound = state.get("sound_available", True) if state is not None else True
        self._fit_viewport(has_backlight, has_sound, rows=self._rows_for_state(state))
        self.plate.adjustSize()
        for page in self.pages.values():
            page.setGeometry(0, 0, self.viewport.width(), self.viewport.height())
        self._anchor(self.plate.width(), self.viewport.height())
        self.ensurePolished()
        self.plate.ensurePolished()
        if state is not None:
            images.asset_pixmap(
                _wifi_icon(
                    state["wifi_enabled"], state["wifi_active"], state["wifi_strength"]
                ),
                22,
            )
            snapshot = state["snapshot"]
            if snapshot is not None:
                output = snapshot.default_output
                percent = next(
                    (
                        device.volume
                        for device in snapshot.outputs
                        if device.name == output
                    ),
                    0,
                )
                muted = next(
                    (
                        device.muted
                        for device in snapshot.outputs
                        if device.name == output
                    ),
                    False,
                )
                images.asset_pixmap(_volume_icon(muted, percent), 18)
        self.plate.grab()

    @staticmethod
    def _fill_combo(combo: QComboBox, devices: list, default: str | None) -> None:
        # No "Default" row: this page is where the default gets picked, so a
        # choice called Default would be circular. List the real devices with
        # the current default selected.
        combo.blockSignals(True)
        combo.clear()
        for device in devices:
            combo.addItem(device.description or device.name, device.name)
        if devices:
            combo.setEnabled(True)
            index = combo.findData(default or "")
            combo.setCurrentIndex(index if index >= 0 else 0)
        else:
            combo.setEnabled(False)
            combo.addItem("No devices")
            combo.setCurrentIndex(0)
        combo.blockSignals(False)

    def _set_default_output(self, index: int) -> None:
        from oxide_settings import sound

        name = self._output_combo.itemData(index)
        if name:
            # Invalidate stale reads too: one started before this choice could
            # otherwise repopulate the cache with the old default device.
            self._refresh_serial += 1
            self._live_target.pop("volume", None)
            self._writer.submit(
                "default-output",
                lambda: _safe(lambda: sound.set_default(sound.OUTPUT, name)),
            )

    def _set_default_input(self, index: int) -> None:
        from oxide_settings import sound

        name = self._input_combo.itemData(index)
        if name:
            self._refresh_serial += 1
            self._live_target.pop("input", None)
            self._writer.submit(
                "default-input",
                lambda: _safe(lambda: sound.set_default(sound.INPUT, name)),
            )

    def _set_tile(self, key: str, checked: bool, text: str | None = None) -> None:
        tile = self._tiles.get(key)
        if tile is None:
            return
        tile.set_checked(checked)
        if text is not None:
            tile.set_title(text)
        arrow = self._arrows.get(key)
        if arrow is not None:
            arrow.setProperty("active", "true" if checked else "false")
            arrow.style().unpolish(arrow)
            arrow.style().polish(arrow)
            arrow.update()

    def _visible_main_rows(self) -> int:
        """How many tile rows are actually on the main page right now."""
        if not hasattr(self, "_tile_rows"):
            return GRID_ROWS
        return sum(1 for row, _keys in self._tile_rows if not row.isHidden())

    def _presence_for_state(self, state: dict) -> dict[str, bool]:
        snapshot = state.get("snapshot")
        return {
            "wifi": bool(state.get("wifi_available", True)),
            "bluetooth": bool(state.get("bt_available", True)),
            "power": bool(state.get("power_available", True)),
            "night": True,
            "airplane": state.get("airplane") is not None,
            "dnd": True,
            "output": bool(
                snapshot is not None and getattr(snapshot, "outputs", None)
            ),
            "mic": bool(
                snapshot is not None and getattr(snapshot, "inputs", None)
            ),
            "touchpad": bool(state.get("touchpad_available", False)),
            "wwan": bool(state.get("wwan_available", False)),
            "stay-awake": True,
        }

    def _rows_for_state(self, state: dict | None) -> int:
        """How many tile rows a state's hardware leaves visible."""
        if state is None:
            return self._visible_main_rows()
        present = self._presence_for_state(state)
        return sum(
            1
            for _row, keys in self._tile_rows
            if any(present.get(key, True) for key in keys)
        )

    def _fit_viewport(
        self, backlight: bool, sound: bool = True, rows: int | None = None
    ) -> None:
        """Snap the plate to the main size: full width, height to fit."""
        if rows is None:
            rows = self._visible_main_rows()
        height = self._main_height(backlight, sound, rows)
        if (
            self.plate.width() == WIDTH
            and self.viewport.height() == height
        ):
            return
        self._anchor(WIDTH, height)
        for page in self.pages.values():
            page.setGeometry(0, 0, self.viewport.width(), height)

    @staticmethod
    def _main_height(
        backlight: bool, sound: bool = True, rows: int | None = None
    ) -> int:
        """The main page's height for whichever slider rows and tile rows exist."""
        if rows is None:
            rows = GRID_ROWS
        rows = max(0, int(rows))
        height = STATUS_HEIGHT
        if sound:
            height += PAGE_SPACING + SLIDER_ROW_HEIGHT
        if backlight:
            height += PAGE_SPACING + SLIDER_ROW_HEIGHT
        if rows:
            height += PAGE_SPACING + rows * TILE_HEIGHT + (rows - 1) * TILE_GAP
        return height

    @staticmethod
    def _content_width(plate_w: int) -> int:
        """Viewport (and page) width inside a plate of `plate_w`."""
        return plate_w - 2 * PLATE_MARGIN - 2 * PLATE_BORDER

    def _page_size(self, name: str) -> tuple[int, int]:
        """Plate width and viewport height for one page.

        Compact pages size to their own content; the rest keep the full
        plate with room for the backlight row when one exists.
        """
        from oxide_settings import display

        if name in COMPACT_WIDTH:
            hint = self.pages[name].sizeHint().height()
            height = max(120, min(hint, VIEWPORT_FULL))
            return COMPACT_WIDTH[name], height
        state = self._last_state
        if state is not None:
            has_backlight = state.get("brightness") is not None
            has_sound = state.get("sound_available", True)
            main_rows = self._rows_for_state(state)
        else:
            has_backlight = _safe(display.brightness) is not None
            has_sound = True
            main_rows = self._visible_main_rows()
        rows = main_rows if name == "main" else max(GRID_ROWS, main_rows)
        height = self._main_height(has_backlight, has_sound, rows)
        return WIDTH, height

    def _anchor(self, plate_w: int, view_h: int) -> None:
        """Size the plate around the viewport and pin it to the bar's corner."""
        plate_h = view_h + 2 * PLATE_MARGIN
        self.plate.setFixedWidth(plate_w)
        self.plate.setFixedHeight(plate_h)
        self.viewport.setFixedHeight(view_h)
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        x = window.width() - plate_w - PLATE_EDGE_GAP
        if self.panel.panel_position == "bottom":
            y = bar.top() - plate_h - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.place(QPoint(x, y))

    def _apply_availability(self, state: dict) -> None:
        """Hardware that is not there does not get a tile, a page or a glyph.

        Runs on every paint: the flags are cheap to set, the page guard keeps
        hidden hardware unreachable, and the bar's glyphs follow the same
        truth. Layout space collapses by itself — a hidden widget leaves its
        row, and its row-mate simply takes the width.
        """
        wifi = state.get("wifi_available", True)
        bluetooth = state.get("bt_available", True)
        power = state.get("power_available", True)
        sound = state.get("sound_available", True)
        presence = self._presence_for_state(state)
        for key, tile in self._tiles.items():
            present = presence.get(key, True)
            tile.setVisible(present)
            arrow = self._arrows.get(key)
            if arrow is not None:
                arrow.setVisible(present)
        # An empty row must leave the layout too, otherwise its fixed tile
        # height still reserves a blank band in the plate.
        for row_widget, keys in self._tile_rows:
            row_widget.setVisible(any(presence.get(key, True) for key in keys))
        self.volume_row.setVisible(sound)
        self._page_availability = {
            "wifi": wifi,
            "bluetooth": bluetooth,
            "power": power,
            "sound": sound,
        }
        status_bar = getattr(self.panel, "bar", None)
        if status_bar is not None:
            for name, present in (
                ("set_wifi_present", wifi),
                ("set_volume_present", sound),
                ("set_battery_present", state.get("battery_pct") is not None),
            ):
                setter = getattr(status_bar, name, None)
                if setter is not None:
                    setter(present)

    def _poll_state(self) -> None:
        """While the menu is up, the truth keeps arriving.

        The poll rides the same serial-guarded refresh as the open, so a late
        answer can never overwrite a toggle the person just made, and sliders
        being dragged are left alone.
        """
        if not self.isVisible():
            # Every close path lands here eventually, including the ones that
            # bypass `dismissed`.
            self._poll.stop()
            return
        # Hardware presence can change while the menu is open; let the main
        # page shrink or grow to match it.
        self._refresh_page(self._current, snap_sizes=self._current == "main")

    def _prefetch_state(self) -> None:
        """Read the truth into the cache while the plate is closed.

        Uses the same generation counter as live refreshes, so an open or a
        write always wins over a prefetch still in flight.
        """
        self._refresh_serial += 1
        serial = self._refresh_serial
        tasks.run_async(
            lambda: self._collect_state(),
            done=lambda state: self._cache_state(serial, state),
            failed=lambda _err: None,
        )

    def _cache_state(self, serial: int, state: dict | None) -> None:
        if serial != self._refresh_serial or state is None:
            return
        self._last_state = state

    def _refresh_page(
        self, name: str, *, snap_sizes: bool = False, reuse_cache: bool = True
    ) -> None:
        """Paint the menu from the last known state, then re-read the truth.

        The menu never waits for daemons: _collect_state runs off the GUI
        thread while the plate keeps animating, and _apply_state paints when
        the numbers arrive. Stale answers lose to newer requests.

        A write-triggered refresh passes reuse_cache=False: the click has
        already flipped the tile/switch, and repainting the cached (pre-click)
        state here would visibly flip it back before the fresh read arrives.
        """
        self._refresh_serial += 1
        serial = self._refresh_serial
        if reuse_cache and self._last_state is not None:
            self._apply_state(name, self._last_state, snap_sizes, cached=True)
        tasks.run_async(
            lambda: self._collect_state(),
            done=lambda state: self._got_state(name, serial, state, snap_sizes),
            failed=lambda _err: None,
        )

    def _got_state(
        self, name: str, serial: int, state: dict | None, snap_sizes: bool
    ) -> None:
        if serial != self._refresh_serial or state is None:
            return
        self._last_state = state
        self._apply_state(name, state, snap_sizes)

    @staticmethod
    def _collect_state() -> dict:
        """Every daemon read for one refresh; runs off the GUI thread."""
        from oxide_settings import bluetooth, display, network, peripherals, power, sound

        networks = _safe(lambda: network.wifi_networks(False), []) or []
        adapters = _safe(bluetooth.adapters, []) or []
        devices = _safe(bluetooth.devices, []) or []
        profiles, active_profile = _safe(power.profiles, ([], None)) or ([], None)
        snapshot = _safe(sound.snapshot)
        battery = _safe(_battery)
        airplane = _safe(network.airplane_mode)
        _mouse, touchpad = _safe(peripherals.hardware, (False, False)) or (
            False,
            False,
        )
        touchpad_input = _safe(peripherals.current)
        wwan_available, wwan_enabled = _safe(network.wwan_status, (False, False)) or (
            False,
            False,
        )
        active_network = next((item for item in networks if item.active), None)
        return {
            # Hardware presence, decided from data this read already had
            # wherever it could be: a tile for a machine's missing radio is
            # a ghost, and ghosts are the one thing this menu must not show.
            "wifi_available": _safe(network.wifi_available, False),
            "bt_available": bool(adapters),
            "power_available": bool(profiles),
            "sound_available": snapshot is not None,
            "airplane": airplane,
            "wifi_enabled": _safe(network.wifi_enabled, False),
            "wifi_active": active_network.ssid if active_network is not None else "",
            "wifi_strength": active_network.strength if active_network is not None else 0,
            "wifi_networks": [item.ssid for item in networks if item.ssid],
            "bt_powered": bool(adapters) and bool(adapters[0].powered),
            "bt_connected": next(
                (
                    device.name or device.address
                    for device in devices
                    if device.connected
                ),
                "",
            ),
            "bt_devices": [device.name or device.address for device in devices],
            "power_active": active_profile,
            "snapshot": snapshot,
            "brightness": _safe(display.brightness),
            "battery_pct": battery.percent if battery is not None else None,
            "dnd": _safe(quick_settings.do_not_disturb, False),
            "touchpad_available": bool(touchpad),
            "touchpad_tap": bool(
                getattr(touchpad_input, "touchpad_tap_to_click", True)
            ),
            "wwan_available": bool(wwan_available),
            "wwan_enabled": bool(wwan_enabled),
            "stay_awake": _safe(quick_settings.stay_awake, False),
        }

    def _apply_state(
        self, name: str, state: dict, snap_sizes: bool, cached: bool = False
    ) -> None:
        if name in ("main", "wifi"):
            enabled = state["wifi_enabled"]
            active = state["wifi_active"]
            icon = _wifi_icon(enabled, active, state["wifi_strength"])
            wifi_tile = self._tiles.get("wifi")
            if wifi_tile is not None:
                wifi_tile.set_icon_pixmap(images.asset_pixmap(icon, 22))
                self._set_tile("wifi", enabled, "Wi-Fi")
                wifi_tile.set_subtitle(active)
                wifi_tile.setToolTip(active or "Wi-Fi off")
            status_bar = getattr(self.panel, "bar", None)
            if status_bar is not None and hasattr(status_bar, "set_wifi_icon"):
                status_bar.set_wifi_icon(icon)
            self.wifi_switch.set_checked(enabled)
            if name == "wifi":
                self._wifi_networks.clear()
                for ssid in state["wifi_networks"]:
                    self._wifi_networks.addItem(ssid)

        if name == "main":
            airplane = state.get("airplane")
            self._set_tile("airplane", bool(airplane), "Airplane Mode")
            airplane_tile = self._tiles.get("airplane")
            if airplane_tile is not None:
                airplane_tile.set_subtitle("All radios off" if airplane else "")
                airplane_tile.setToolTip(
                    "Radios are off" if airplane else "Airplane Mode"
                )

        if name in ("main", "bluetooth"):
            powered = state["bt_powered"]
            connected = state["bt_connected"]
            self._set_tile("bluetooth", powered, "Bluetooth")
            bluetooth_tile = self._tiles.get("bluetooth")
            if bluetooth_tile is not None:
                bluetooth_tile.set_subtitle(connected)
                bluetooth_tile.setToolTip(connected or "Bluetooth off")
            self.bluetooth_switch.set_checked(powered)
            if name == "bluetooth":
                self._bluetooth_devices.clear()
                for text in state["bt_devices"]:
                    self._bluetooth_devices.addItem(text)

        if name in ("main", "power"):
            active = state["power_active"]
            label = {
                "power-saver": "Power Saver",
                "balanced": "Balanced",
                "performance": "Performance",
            }.get(active or "", "Balanced")
            self._set_tile("power", active not in (None, "balanced"), "Power Mode")
            power_tile = self._tiles.get("power")
            if power_tile is not None:
                power_tile.set_subtitle(label)
                power_tile.setToolTip(f"Power Mode: {label}")
            if name == "power":
                for key, button in self._profiles.items():
                    button.setChecked(key == active)

        if name in ("main", "sound"):
            snapshot = state["snapshot"]
            output = snapshot.default_output if snapshot is not None else None
            percent = next(
                (
                    device.volume
                    for device in snapshot.outputs
                    if device.name == output
                ),
                0,
            ) if snapshot is not None else 0
            muted = (
                next(
                    (
                        device.muted
                        for device in snapshot.outputs
                        if device.name == output
                    ),
                    False,
                )
                if snapshot is not None
                else False
            )
            # The bar's volume glyph follows the real level, like Wi-Fi.
            icon_name = (
                _volume_icon(muted, percent) if snapshot is not None else "volume.svg"
            )
            for label in self._volume_icons:
                label.setPixmap(images.asset_pixmap(icon_name, 18))
            status_bar = getattr(self.panel, "bar", None)
            if status_bar is not None and hasattr(status_bar, "set_volume_icon"):
                status_bar.set_volume_icon(icon_name)
            output_tile = self._tiles.get("output")
            if output_tile is not None and snapshot is not None:
                output_device = next(
                    (
                        device
                        for device in snapshot.outputs
                        if device.name == output
                    ),
                    None,
                )
                if output_device is not None:
                    detail = output_device.description or output_device.name
                else:
                    detail = "No output"
                output_tile.set_subtitle(detail)
                output_tile.setToolTip("Switch audio output")
            # The microphone is the input side; its mute state is independent
            # of the output slider.
            input_name = snapshot.default_input if snapshot is not None else None
            input_device = next(
                (
                    device
                    for device in snapshot.inputs
                    if device.name == input_name
                ),
                None,
            ) if snapshot is not None else None
            input_muted = bool(input_device.muted) if input_device is not None else False
            input_percent = int(input_device.volume) if input_device is not None else 0
            self._set_tile("mic", input_muted, "Microphone")
            mic_tile = self._tiles.get("mic")
            if mic_tile is not None and snapshot is not None:
                mic_tile.set_subtitle(
                    "Muted" if input_muted else f"Input {input_percent}%"
                )
                mic_tile.setToolTip(
                    "Unmute microphone" if input_muted else "Mute microphone"
                )
            # A cached snapshot predates the user's last volume change. Never
            # paint it over the sliders or the chosen device: only a fresh read
            # is allowed to move them. This is what made full volume jump back
            # to 99% every time the menu opened.
            if not cached:
                self._live_target["volume"] = output
                if not self.volume.isSliderDown():
                    self.volume.blockSignals(True)
                    self.volume.setValue(percent)
                    self.volume.blockSignals(False)
                if not self._output.isSliderDown():
                    self._output.blockSignals(True)
                    self._output.setValue(percent)
                    self._output.blockSignals(False)
                if name == "sound" and snapshot is not None:
                    self._fill_combo(
                        self._output_combo, snapshot.outputs, snapshot.default_output
                    )
                    self._fill_combo(
                        self._input_combo, snapshot.inputs, snapshot.default_input
                    )
                    input_name = snapshot.default_input
                    self._live_target["input"] = input_name
                    if not self._input.isSliderDown():
                        self._input.blockSignals(True)
                        self._input.setValue(
                            next(
                                (
                                    device.volume
                                    for device in snapshot.inputs
                                    if device.name == input_name
                                ),
                                0,
                            )
                        )
                        self._input.blockSignals(False)

        self._apply_availability(state)

        level = state["brightness"]
        self.backlight_row.setVisible(level is not None)
        if level is not None and not self.backlight.isSliderDown():
            self.backlight.blockSignals(True)
            self.backlight.setValue(level)
            self.backlight.blockSignals(False)
        # Snap sizes only on an explicit live refresh of the open page. A
        # transition preloads the next page's data first and animates to its
        # size, so a snap here would undo the morph mid-flight.
        if snap_sizes and not self._transition_running():
            self._fit_viewport(
                level is not None,
                state.get("sound_available", True),
                rows=self._rows_for_state(state),
            )

        if name == "main":
            pct = state["battery_pct"]
            self.battery.setVisible(pct is not None)
            if pct is not None:
                self.battery.setText(f" {pct}%")
                self.battery.setIcon(images.asset_pixmap("battery.svg", 14))
            night_on = quick_settings.night_light()
            self._set_tile("night", night_on, "Night Light")
            night_tile = self._tiles.get("night")
            if night_tile is not None:
                night_tile.set_subtitle("On" if night_on else "Off")
                night_tile.setToolTip("Night Light on" if night_on else "Night Light off")
            dnd_on = bool(state.get("dnd", quick_settings.do_not_disturb()))
            self._set_tile("dnd", dnd_on, "Do Not Disturb")
            dnd_tile = self._tiles.get("dnd")
            if dnd_tile is not None:
                dnd_tile.set_subtitle("On" if dnd_on else "Off")
                dnd_tile.setToolTip(
                    "Silencing notifications" if dnd_on else "Notifications on"
                )
            tap_on = bool(state.get("touchpad_tap", True))
            self._set_tile("touchpad", tap_on, "Touchpad")
            touchpad_tile = self._tiles.get("touchpad")
            if touchpad_tile is not None:
                touchpad_tile.set_subtitle("Tap to click" if tap_on else "Tap off")
                touchpad_tile.setToolTip(
                    "Tap to click on" if tap_on else "Tap to click off"
                )
            wwan_on = bool(state.get("wwan_enabled", False))
            self._set_tile("wwan", wwan_on, "Mobile Network")
            wwan_tile = self._tiles.get("wwan")
            if wwan_tile is not None:
                wwan_tile.set_subtitle("On" if wwan_on else "Off")
                wwan_tile.setToolTip(
                    "Mobile data on" if wwan_on else "Mobile data off"
                )
            awake_on = bool(state.get("stay_awake", quick_settings.stay_awake()))
            self._set_tile("stay-awake", awake_on, "Stay Awake")
            awake_tile = self._tiles.get("stay-awake")
            if awake_tile is not None:
                awake_tile.set_subtitle("On" if awake_on else "Off")
                awake_tile.setToolTip(
                    "Screen stays on" if awake_on else "Normal screen timeout"
                )

    def _transition_running(self) -> bool:
        """Whether a page slide or size morph is still playing."""
        return any(
            animation.state() == QAbstractAnimation.State.Running
            for animation in self._animations
        )

    # --------------------------------------------------------------- actions

    def _backend_then_refresh(self, key, work, *, snap_sizes: bool = False) -> None:
        """Run daemon work serially off the GUI thread, then re-read truth."""
        # The click has already flipped the checkable tile/switch. The cached
        # snapshot still describes the old state: forget it so this refresh
        # (and any page switch in the meantime) cannot paint it back over the
        # user's choice. Bump the generation too, so a read already in flight
        # from before the click is discarded when it lands. The fresh read
        # started after the write restores the truth.
        self._refresh_serial += 1
        self._last_state = None
        refresh = lambda _result: self._refresh_page(
            "main", snap_sizes=snap_sizes, reuse_cache=False
        )
        # A toggle/connect is an action, not a value: two quick clicks must
        # both reach the daemon, in order, instead of collapsing latest-wins.
        self._writer.submit(key, work, coalesce=False, done=refresh, failed=refresh)

    def _toggle_wifi(self, checked: bool | None = None) -> None:
        from oxide_settings import network

        tile = self._tiles.get("wifi")
        if checked is None:
            checked = (
                tile.body.isChecked()
                if tile is not None
                else not _safe(network.wifi_enabled, False)
            )
        # Qt has already flipped the checkable main button; bring its
        # connected arrow along now, not a daemon read later.
        self._set_tile("wifi", bool(checked))

        def work() -> None:
            _safe(lambda: network.set_wifi_enabled(bool(checked)))

        self._backend_then_refresh("wifi-toggle", work, snap_sizes=True)

    def _connect_wifi(self, ssid: str) -> None:
        from oxide_settings import network

        self._backend_then_refresh(
            "wifi-connect", lambda: _safe(lambda: network.connect_wifi(ssid))
        )

    def _toggle_bluetooth(self, checked: bool | None = None) -> None:
        from oxide_settings import bluetooth

        tile = self._tiles.get("bluetooth")
        if checked is None:
            checked = tile.body.isChecked() if tile is not None else True
        # The body and its connected arrow change together, on the click.
        self._set_tile("bluetooth", bool(checked))

        def work() -> None:
            adapters = _safe(bluetooth.adapters, []) or []
            if adapters:
                _safe(
                    lambda: bluetooth.set_powered(adapters[0].path, bool(checked))
                )

        self._backend_then_refresh("bluetooth-toggle", work, snap_sizes=True)

    def _connect_device(self, text: str) -> None:
        from oxide_settings import bluetooth

        def work() -> None:
            for device in _safe(bluetooth.devices, []) or []:
                if (device.name or device.address) == text:
                    _safe(
                        lambda: (
                            bluetooth.disconnect(device.path)
                            if device.connected
                            else bluetooth.connect(device.path)
                        )
                    )
                    break

        self._backend_then_refresh("bluetooth-connect", work)

    def _cycle_profile(self, _checked: bool = False) -> None:
        def work() -> None:
            from oxide_settings import power

            profiles, active = _safe(power.profiles, ([], None)) or ([], None)
            names = [profile.name for profile in profiles]
            if not names:
                return
            if active in names:
                next_name = names[(names.index(active) + 1) % len(names)]
            else:
                next_name = names[0]
            _safe(lambda: power.set_profile(next_name))

        self._backend_then_refresh("power-cycle", work)

    def _set_profile(self, mode: str) -> None:
        from oxide_settings import power

        # Same pair as the other tiles: the main button and its arrow change
        # on the click, before the daemon confirms the profile.
        self._set_tile("power", mode != "balanced")
        self._backend_then_refresh(
            "power-profile",
            lambda: _safe(lambda: power.set_profile(mode)),
            snap_sizes=True,
        )

    def _toggle_night(self, checked: bool | None = None) -> None:
        tile = self._tiles.get("night")
        if checked is None:
            checked = tile.body.isChecked() if tile is not None else (
                _pref("night-light") != "on"
            )
        _set_pref("night-light", "on" if checked else "off")
        self._set_tile("night", bool(checked), "Night Light")
        if tile is not None:
            tile.set_subtitle("On" if checked else "Off")
            tile.setToolTip("Night Light on" if checked else "Night Light off")

    def _toggle_airplane(self, checked: bool | None = None) -> None:
        from oxide_settings import network

        tile = self._tiles.get("airplane")
        if checked is None:
            checked = (
                tile.body.isChecked()
                if tile is not None
                else not bool(_safe(network.airplane_mode, False))
            )

        def work() -> None:
            _safe(lambda: network.set_airplane_mode(bool(checked)))

        self._backend_then_refresh("airplane", work)

    def _cycle_output(self) -> None:
        def work() -> None:
            from oxide_settings import sound

            snapshot = _safe(sound.snapshot)
            if snapshot is None or not snapshot.outputs:
                return
            names = [device.name for device in snapshot.outputs]
            if not names:
                return
            try:
                index = names.index(snapshot.default_output)
            except ValueError:
                index = -1
            next_name = names[(index + 1) % len(names)]
            _safe(lambda: sound.set_default(sound.OUTPUT, next_name))

        self._backend_then_refresh("output-cycle", work)

    def _toggle_mic(self, checked: bool | None = None) -> None:
        from oxide_settings import sound

        tile = self._tiles.get("mic")
        if checked is None:
            checked = tile.body.isChecked() if tile is not None else True
        self._set_tile("mic", bool(checked), "Microphone")
        self._backend_then_refresh(
            "mic-toggle",
            lambda: _safe(lambda: sound.set_input_muted(bool(checked))),
        )

    def _toggle_dnd(self, checked: bool | None = None) -> None:
        tile = self._tiles.get("dnd")
        if checked is None:
            checked = tile.body.isChecked() if tile is not None else True
        enabled = bool(checked)
        self._set_tile("dnd", enabled, "Do Not Disturb")
        if tile is not None:
            tile.set_subtitle("On" if enabled else "Off")
            tile.setToolTip(
                "Silencing notifications" if enabled else "Notifications on"
            )
        try:
            quick_settings.set_do_not_disturb(enabled)
        except OSError:
            pass
        if self._last_state is not None:
            self._last_state = {**self._last_state, "dnd": enabled}

    def _toggle_touchpad(self, checked: bool | None = None) -> None:
        from oxide_settings import peripherals

        tile = self._tiles.get("touchpad")
        if checked is None:
            checked = tile.body.isChecked() if tile is not None else True
        enabled = bool(checked)
        self._set_tile("touchpad", enabled, "Touchpad")
        if tile is not None:
            tile.set_subtitle("Tap to click" if enabled else "Tap off")
            tile.setToolTip(
                "Tap to click on" if enabled else "Tap to click off"
            )
        self._backend_then_refresh(
            "touchpad-tap",
            lambda: _safe(
                lambda: peripherals.set_value("touchpad-tap-to-click", enabled)
            ),
        )

    def _toggle_wwan(self, checked: bool | None = None) -> None:
        from oxide_settings import network

        tile = self._tiles.get("wwan")
        if checked is None:
            checked = tile.body.isChecked() if tile is not None else True
        enabled = bool(checked)
        self._set_tile("wwan", enabled, "Mobile Network")
        if tile is not None:
            tile.set_subtitle("On" if enabled else "Off")
            tile.setToolTip("Mobile data on" if enabled else "Mobile data off")
        self._backend_then_refresh(
            "wwan-toggle",
            lambda: _safe(lambda: network.set_wwan_enabled(enabled)),
        )

    def _restore_stay_awake(self) -> None:
        def work():
            from oxide_settings import power

            return power.inhibit_idle()

        def done(cookie) -> None:
            if cookie is None:
                self._stay_awake_cookie = None
                try:
                    quick_settings.set_stay_awake(False)
                except OSError:
                    pass
                self._set_tile("stay-awake", False, "Stay Awake")
                awake_tile = self._tiles.get("stay-awake")
                if awake_tile is not None:
                    awake_tile.set_subtitle("Off")
                if self._last_state is not None:
                    self._last_state = {**self._last_state, "stay_awake": False}
                return
            self._stay_awake_cookie = int(cookie)

        tasks.run_async(work, done, lambda _error: done(None))

    def _toggle_stay_awake(self, checked: bool | None = None) -> None:
        tile = self._tiles.get("stay-awake")
        if checked is None:
            checked = tile.body.isChecked() if tile is not None else True
        enabled = bool(checked)
        self._set_tile("stay-awake", enabled, "Stay Awake")
        if tile is not None:
            tile.set_subtitle("On" if enabled else "Off")
            tile.setToolTip(
                "Screen stays on" if enabled else "Normal screen timeout"
            )
        outcome: dict[str, int | None] = {"cookie": None}

        def work() -> None:
            from oxide_settings import power

            if enabled:
                outcome["cookie"] = _safe(power.inhibit_idle)
                return
            cookie = self._stay_awake_cookie
            self._stay_awake_cookie = None
            if cookie is not None:
                _safe(lambda: power.release_idle(cookie))

        def done(_result) -> None:
            actual = False
            if enabled:
                cookie = outcome["cookie"]
                if cookie is None:
                    self._stay_awake_cookie = None
                    self._set_tile("stay-awake", False, "Stay Awake")
                    failed_tile = self._tiles.get("stay-awake")
                    if failed_tile is not None:
                        failed_tile.set_subtitle("Off")
                        failed_tile.setToolTip("Normal screen timeout")
                else:
                    self._stay_awake_cookie = int(cookie)
                    actual = True
            try:
                quick_settings.set_stay_awake(actual)
            except OSError:
                pass
            if self._last_state is not None:
                self._last_state = {**self._last_state, "stay_awake": actual}

        self._writer.submit(
            "stay-awake",
            work,
            coalesce=False,
            done=done,
            failed=lambda _error: done(None),
        )

    def _set_volume(self) -> None:
        # Live, like GNOME's StreamSlider: the thumb mirrors instantly on the
        # GUI thread while the coalescing writer applies values off of it.
        # The default output comes from the last refresh, so a drag never
        # pays for a snapshot per pixel.
        source = self.sender()
        value = (
            source.value()
            if isinstance(source, QSlider)
            else self.volume.value()
        )
        for slider in (self.volume, self._output):
            if slider.value() != value:
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
        from oxide_settings import sound

        name = self._live_target.get("volume")
        if name is None:
            self._writer.submit(
                "volume", lambda: self._write_volume_unknown(value)
            )
        else:
            self._writer.submit(
                "volume",
                lambda: _safe(lambda: sound.set_volume(sound.OUTPUT, name, value)),
            )

    def _write_volume_unknown(self, value: int) -> None:
        """Resolve the default output once, then write; runs off the GUI thread."""
        from oxide_settings import sound

        snapshot = _safe(sound.snapshot)
        if snapshot is None or snapshot.default_output is None:
            return
        name = snapshot.default_output
        self._live_target["volume"] = name
        _safe(lambda: sound.set_volume(sound.OUTPUT, name, value))

    def _write_input_unknown(self, value: int) -> None:
        from oxide_settings import sound

        snapshot = _safe(sound.snapshot)
        if snapshot is None or snapshot.default_input is None:
            return
        name = snapshot.default_input
        self._live_target["input"] = name
        _safe(lambda: sound.set_volume(sound.INPUT, name, value))

    def _set_input(self) -> None:
        source = self.sender()
        value = (
            source.value() if isinstance(source, QSlider) else self._input.value()
        )
        from oxide_settings import sound

        name = self._live_target.get("input")
        if name is None:
            self._writer.submit("input", lambda: self._write_input_unknown(value))
        else:
            self._writer.submit(
                "input",
                lambda: _safe(lambda: sound.set_volume(sound.INPUT, name, value)),
            )

    def _set_backlight(self) -> None:
        source = self.sender()
        value = (
            source.value()
            if isinstance(source, QSlider)
            else self.backlight.value()
        )
        from oxide_settings import display

        self._writer.submit(
            "backlight", lambda: _safe(lambda: display.set_brightness(value))
        )

    def _lock(self) -> None:
        begin = getattr(self.panel, "begin_lock", None)
        if begin is not None:
            begin()
        self.dismissed()

    def _ask_confirm(self, what: str) -> None:
        self._confirmation = what
        icon = "logout.svg" if what == "logout" else "power.svg"
        self.confirm_icon.setPixmap(images.asset_pixmap(icon, 64))
        self.confirm_icon_name = icon
        self.confirm_question.setText(
            "Log out now?" if what == "logout" else "Shut down now?"
        )
        self.confirm_button.setText("Log out" if what == "logout" else "Shut down")
        self._show_page("session")

    def _set_confirming(self, confirming: bool) -> None:
        """Gray out (or restore) the session page's own answers."""
        self.confirm_cancel.setEnabled(not confirming)
        self.confirm_button.setEnabled(not confirming)

    def _confirm_action(self) -> None:
        what = self._confirmation
        if what is None:
            return
        self._confirmation = None
        # The menu stays up with grayed-out answers while the session quits;
        # the closing dialog only appears if something stalls.
        self._set_confirming(True)
        self.panel.confirm_session(what, None)

    def _open_settings(self) -> None:
        import subprocess

        try:
            subprocess.Popen(["oxide-settings-qt"])
        except OSError:
            pass
        self.dismissed()

    def dismissed(self) -> None:
        # Keep the cache warm while closed so the next open paints truth in
        # its very first frame instead of construction defaults.
        self._poll.stop()
        self._prefetch_state()
        self.close_surface()

    def reposition(self) -> None:
        """The output changed size: pin the plate to the bar's corner again."""
        if not self.is_open():
            return
        self._anchor(self.plate.width(), self.viewport.height())

    def close_for_session_end(self) -> None:
        """Close the menu as the session's exit animation starts.

        No prefetch here: nothing will open again after the session ends.
        """
        self._poll.stop()
        self.close_surface()

    def session_stayed(self) -> None:
        """A refused shutdown: restore the answers the confirm click grayed."""
        self._set_confirming(False)


def _battery():
    from oxide_settings import power

    return power.battery()


class MonthView(QWidget):
    """A month grid with our own day cells, not the stock calendar widget.

    The stock widget brings its own header, table and scroll area, none of
    which follow the panel's palette. Drawing the six-week grid here keeps one
    look: a quiet month title, a weekday row, and rounded day cells whose
    today/selected states are plain style properties.
    """

    WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    ROWS = 6

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarMonthView")
        today = QDate.currentDate()
        self.month = QDate(today.year(), today.month(), 1)
        self.selected = today
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        self.previous = QPushButton(self)
        self.previous.setObjectName("CalendarNav")
        self.previous.setIcon(images.asset_pixmap("chevron-left.svg", 16))
        self.previous.setIconSize(QSize(16, 16))
        self.previous.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.previous.clicked.connect(lambda: self._step(-1))
        self.title = QLabel(self)
        self.title.setObjectName("CalendarTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.next = QPushButton(self)
        self.next.setObjectName("CalendarNav")
        self.next.setIcon(images.asset_pixmap("chevron-right.svg", 16))
        self.next.setIconSize(QSize(16, 16))
        self.next.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.next.clicked.connect(lambda: self._step(1))
        header.addWidget(self.previous)
        header.addWidget(self.title, 1)
        header.addWidget(self.next)
        outer.addLayout(header)

        weekdays = QHBoxLayout()
        weekdays.setContentsMargins(0, 0, 0, 0)
        weekdays.setSpacing(2)
        for day in self.WEEKDAYS:
            label = QLabel(day, self)
            label.setObjectName("CalendarWeekday")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            weekdays.addWidget(label, 1)
        outer.addLayout(weekdays)

        self.cells = QGridLayout()
        self.cells.setContentsMargins(0, 0, 0, 0)
        self.cells.setSpacing(2)
        outer.addLayout(self.cells)
        self._render()

    def _step(self, months: int) -> None:
        self.month = self.month.addMonths(months)
        self._render()

    def _choose(self, date: QDate) -> None:
        self.selected = date
        self.month = QDate(date.year(), date.month(), 1)
        self._render()

    def _render(self) -> None:
        while self.cells.count():
            item = self.cells.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.title.setText(self.month.toString("MMMM yyyy"))
        today = QDate.currentDate()
        offset = (self.month.dayOfWeek() - 1) % 7  # Monday is the first column
        first = self.month.addDays(1 - self.month.day() - offset)
        for index in range(self.ROWS * 7):
            date = first.addDays(index)
            button = QPushButton(str(date.day()), self)
            button.setObjectName("CalendarDay")
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setProperty("outside", date.month() != self.month.month())
            button.setProperty("today", date == today)
            button.setProperty("selected", date == self.selected)
            button.clicked.connect(
                lambda _checked=False, chosen=date: self._choose(chosen)
            )
            self.cells.addWidget(button, index // 7, index % 7)


class Calendar(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("CalendarPlate")
        self.plate.setFixedWidth(WIDTH)
        self.set_content(self.plate)
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)
        self.grid = MonthView(self.plate)
        outer.addWidget(self.grid)
        separator = QFrame(self.plate)
        separator.setObjectName("HeaderSeparator")
        separator.setFixedHeight(1)
        outer.addWidget(separator)
        self.notifications = QListWidget(self.plate)
        self.notifications.setObjectName("CalendarNotifications")
        self.notifications.setFixedHeight(150)
        self.notifications.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self.notifications.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        outer.addWidget(self.notifications)

    def open_at(self) -> None:
        self.notifications.clear()
        stack = getattr(self.panel, "notification_stack", None)
        if stack is not None:
            for index in range(stack.column.count()):
                card = stack.column.itemAt(index).widget()
                if card is None:
                    continue
                labels = [
                    label.text()
                    for label in card.findChildren(QLabel)
                    if label.text()
                ]
                if labels:
                    self.notifications.addItem(" - ".join(labels[:2]))
        if self.notifications.count() == 0:
            empty = QListWidgetItem("No notifications")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.notifications.addItem(empty)
        self.plate.adjustSize()
        self._place()
        super().open_at()

    def _place(self) -> None:
        window = self.panel.window_size()
        bar = self.panel.bar_rect()
        if self.panel.panel_position == "bottom":
            y = bar.top() - self.plate.height() - MENU_GAP
        else:
            y = bar.bottom() + 1 + MENU_GAP
        self.place(QPoint(window.width() - WIDTH - 10, y))

    def reposition(self) -> None:
        if self.is_open():
            self._place()

    def dismissed(self) -> None:
        self.close_surface()
