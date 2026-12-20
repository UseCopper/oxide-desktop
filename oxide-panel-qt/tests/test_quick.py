"""The quick settings and calendar plates open on the bar's side."""

from __future__ import annotations

import gc
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSize  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QWidget  # noqa: E402

from oxide_panel_qt import easings, theme  # noqa: E402
from oxide_panel_qt.animation import Driver  # noqa: E402
from oxide_panel_qt.quick import Calendar, MonthView, QuickSettings  # noqa: E402

_ENV_KEYS = (
    "HOME",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
)
_ENV_DIR: tempfile.TemporaryDirectory | None = None
_ENV_SAVED: dict[str, str | None] = {}


def setUpModule() -> None:
    """Isolate config paths, and make hardware presence deterministic.

    The machine running the suite may have no Wi-Fi, no Bluetooth, no
    battery — and the menu correctly hides those tiles when it does not. The
    tests navigate the pages, so every read is forced to answer "present";
    the hiding itself is covered by the availability tests below. Every test
    runs against a temporary home/config tree: the real user's settings must
    never be read or written by a test.
    """
    global _ENV_DIR, _ENV_SAVED
    _ENV_DIR = tempfile.TemporaryDirectory(prefix="oxide-panel-tests-")
    root = Path(_ENV_DIR.name)
    _ENV_SAVED = {key: os.environ.get(key) for key in _ENV_KEYS}
    os.environ["HOME"] = str(root)
    for key, sub in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_CACHE_HOME", "cache"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
    ):
        path = root / sub
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)
    real = QuickSettings._collect_state

    def collect() -> dict:
        state = real()
        if state is None:
            return state
        state = dict(state)
        state.update(
            wifi_available=True,
            bt_available=True,
            power_available=True,
            sound_available=True,
            airplane=False,
        )
        return state

    QuickSettings._collect_state = staticmethod(collect)


def tearDownModule() -> None:
    global _ENV_DIR
    # See test_panel_intro: finish collecting half-dead Python widget
    # wrappers before PySide walks its widget list.
    gc.collect()
    app = QApplication.instance()
    if app is not None:
        for widget in list(QApplication.allWidgets()):
            timer = getattr(widget, "_clock_timer", None)
            if timer is not None:
                timer.stop()
        close_stray_menus()
        app.processEvents()
    for key, value in _ENV_SAVED.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    _ENV_SAVED.clear()
    if _ENV_DIR is not None:
        _ENV_DIR.cleanup()
        _ENV_DIR = None


setup_module = setUpModule
teardown_module = tearDownModule


def close_stray_menus() -> None:
    """Shut every quick menu a test left open and stop its watchers/timers.

    A visible menu polls the daemons every few seconds, and one left open by
    an earlier test keeps collecting into whatever fake the *current* test
    installed. The real app only ever has one menu open; the tests are the
    only place strays happen.
    """
    gc.collect()
    app = QApplication.instance()
    for widget in list(QApplication.allWidgets()):
        if isinstance(widget, QuickSettings):
            try:
                widget._poll.stop()
                widget._hidden_refresh.stop()
            except RuntimeError:
                continue
            try:
                widget._writer.drain()
            except Exception:  # noqa: BLE001 - an already torn-down writer
                pass
            try:
                widget._config_watch.removePaths(
                    widget._config_watch.files()
                    + widget._config_watch.directories()
                )
            except Exception:  # noqa: BLE001 - the temp dir may be gone
                pass
            try:
                widget.hide()
            except RuntimeError:
                pass
    if app is not None:
        app.processEvents()


class Channel:
    def send(self, _message: str) -> None:
        pass


class Panel(QWidget):
    def __init__(self, position: str) -> None:
        super().__init__()
        self.panel_position = position
        self.channel = Channel()
        self.confirmed: list[str] = []
        self.resize(1280, 800)

    def bar_rect(self) -> QRect:
        if self.panel_position == "bottom":
            return QRect(0, 760, 1280, 40)
        return QRect(0, 0, 1280, 40)

    def window_size(self) -> QSize:
        return QSize(1280, 800)

    def update_mask(self) -> None:
        pass

    def tooltips_suppressed(self, _value: bool) -> None:
        pass

    def grab_keyboard(self, _value: bool) -> None:
        pass

    def confirm_session(self, what: str, _launcher) -> None:
        self.confirmed.append(what)


class QuickPlacement(unittest.TestCase):
    def tearDown(self) -> None:
        close_stray_menus()

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(theme.stylesheet(theme.Accent(230, 97, 0)))

    def _settle(self) -> None:
        end = time.monotonic() + 0.4
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def test_top_bar_plates_open_below_the_bar(self) -> None:
        panel = Panel("top")
        panel.show()
        for surface in (QuickSettings(panel, Driver(panel)), Calendar(panel, Driver(panel))):
            surface.setGeometry(0, 0, 1280, 800)
            surface.hide()
            surface.open_at()
            self._settle()
            self.assertGreater(surface.plate.y(), panel.bar_rect().bottom())
            surface.dismissed()
            self._settle()
            self.assertFalse(surface.isVisible())

    def test_tile_arrow_slides_to_a_subpage_and_back(self) -> None:
        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()

        quick._show_page("wifi")
        self._settle()
        self.assertEqual(quick._current, "wifi")
        self.assertTrue(quick.pages["wifi"].isVisible())
        self.assertFalse(quick.pages["main"].isVisible())

        quick._back()
        self._settle()
        self.assertEqual(quick._current, "main")

    def test_bottom_bar_plates_open_above_the_bar(self) -> None:
        panel = Panel("bottom")
        panel.show()
        for surface in (QuickSettings(panel, Driver(panel)), Calendar(panel, Driver(panel))):
            surface.setGeometry(0, 0, 1280, 800)
            surface.hide()
            surface.open_at()
            self._settle()
            self.assertLess(surface.plate.y() + surface.plate.height(), panel.bar_rect().top())
            surface.dismissed()
            self._settle()

    def test_tile_arrow_keeps_its_width_when_active(self) -> None:
        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        arrow = quick._arrows["wifi"]
        normal_width = arrow.width()
        quick._set_tile("wifi", True)
        self.assertEqual(arrow.width(), normal_width)
        self.assertEqual(arrow.property("active"), "true")
        quick._set_tile("wifi", False)
        self.assertEqual(arrow.width(), normal_width)

    def test_tile_has_icon_title_subtext_and_right_arrow(self) -> None:
        from oxide_panel_qt.quick import QuickTile

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        tile = quick._tiles["wifi"]
        self.assertIsInstance(tile, QuickTile)

        icon = tile.body.findChild(type(tile.title_label), "QuickTileIcon")
        self.assertIsNotNone(icon)
        # Layout order is the body button, then the arrow button on the right.
        items = [tile.layout().itemAt(i).widget() for i in range(tile.layout().count())]
        self.assertIs(items[0], tile.body)
        self.assertIs(items[1], quick._arrows["wifi"])
        # The body holds icon then text.
        body_items = [
            tile.body.layout().itemAt(i).widget()
            for i in range(tile.body.layout().count())
        ]
        self.assertIs(body_items[0], icon)
        self.assertIs(body_items[1], tile.title_label.parentWidget())

        tile.set_subtitle("USC5CD3")
        self.assertFalse(tile.subtitle_label.isHidden())
        self.assertEqual(tile.subtitle_label.text(), "USC5CD3")
        tile.set_subtitle("")
        self.assertTrue(tile.subtitle_label.isHidden())

        tile.set_checked(True)
        self.assertTrue(tile.body.isChecked())

    def test_outlines_are_not_clipped_by_their_own_layout(self) -> None:
        from PySide6.QtWidgets import QPushButton

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()
        status = quick.pages["main"].findChild(QWidget, "QuickStatusRow")
        for button in quick.plate.findChildren(QPushButton):
            if button.objectName() == "QuickTopButton":
                self.assertLessEqual(
                    button.geometry().bottom() + 1, status.height()
                )
        for key, arrow in quick._arrows.items():
            tile = quick._tiles[key]
            body = tile.body
            self.assertEqual(arrow.height(), tile.height())
            # Connected split buttons: no gap, the arrow sits flush against
            # the body and its left border is the divider.
            self.assertEqual(arrow.geometry().left() - body.geometry().right(), 1)
            self.assertLessEqual(arrow.geometry().right(), tile.width())

    def test_slider_rows_are_framed(self) -> None:
        from PySide6.QtWidgets import QFrame, QPushButton, QWidget

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()
        rows = [
            child
            for child in quick.viewport.findChildren(QFrame)
            if child.objectName() == "QuickSliderRow"
        ]
        self.assertGreaterEqual(len(rows), 2)
        # The main volume row is connected split buttons: the arrow sits
        # flush against the main frame with no gap between them.
        wrap = next(
            child
            for child in quick.pages["main"].findChildren(QWidget)
            if child.objectName() == "QuickSliderSplit"
            and child.findChild(QPushButton, "QuickSliderArrow") is not None
        )
        main = wrap.findChild(QFrame, "QuickSliderRow")
        arrow = wrap.findChild(QPushButton, "QuickSliderArrow")
        # Connected split buttons: the arrow sits flush against the main
        # frame with no gap; both keep their full outlines.
        self.assertEqual(arrow.geometry().left() - main.geometry().right(), 1)

    def test_page_header_slides_with_its_page(self) -> None:
        from PySide6.QtWidgets import QLabel

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()
        quick._show_page("sound")
        end = time.monotonic() + 0.06
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        # The header is inside the page, so it moves with it: mid-slide the
        # incoming page (and its title) are on screen, never swapped or
        # hidden.
        header = quick.pages["sound"].findChild(QWidget, "QuickPageHeader")
        title = header.findChild(QLabel, "QuickSubTitle")
        self.assertEqual(title.text(), "Sound")
        self.assertGreater(quick.pages["sound"].x(), 0)
        self.assertLess(quick.pages["sound"].x(), quick.viewport.width())
        self._settle()
        self.assertEqual(quick._current, "sound")

    def test_viewport_shrinks_without_a_backlight(self) -> None:
        from oxide_panel_qt import quick as quick_module

        panel = Panel("top")
        panel.show()
        surface = QuickSettings(panel, Driver(panel))
        surface.setGeometry(0, 0, 1280, 800)
        surface.hide()
        surface._fit_viewport(False)
        self.assertEqual(surface.viewport.height(), quick_module.VIEWPORT_NO_BACKLIGHT)
        for page in surface.pages.values():
            self.assertEqual(page.height(), quick_module.VIEWPORT_NO_BACKLIGHT)
        surface._fit_viewport(True)
        self.assertEqual(surface.viewport.height(), quick_module.VIEWPORT_FULL)

    def test_construction_warms_every_worker_import(self) -> None:
        """Building the plate must import what the workers touch.

        A worker thread performing the first import of the settings
        backends — or of the lazily-imported bus bindings behind them —
        races the GUI thread inside the import machinery and segfaults
        (through PySide's import hook while Qt is active). Construction
        happens on the GUI thread, so warming here keeps every later
        worker import a cache hit.
        """
        panel = Panel("top")
        panel.show()
        QuickSettings(panel, Driver(panel))
        for name in (
            "oxide_settings.bluetooth",
            "oxide_settings.display",
            "oxide_settings.network",
            "oxide_settings.power",
            "oxide_settings.sound",
        ):
            self.assertIn(name, sys.modules)
        try:
            import gi  # noqa: F401 - warmed by construction, if installed
        except ImportError:
            self.skipTest("PyGObject is not installed")
        self.assertIn("gi", sys.modules)
        self.assertIn("gi.repository.Gio", sys.modules)
        self.assertIn("gi.repository.GLib", sys.modules)


class QuickIcons(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_gear_and_bluetooth_assets_are_real_icons(self) -> None:
        from oxide_panel_qt import images

        gear = images.asset_pixmap("settings.svg", 24)
        bluetooth = images.asset_pixmap("bluetooth.svg", 24)
        self.assertFalse(gear.isNull())
        self.assertFalse(bluetooth.isNull())
        # A missing asset renders as the flat grey placeholder; these two must
        # have real artwork with transparent corners.
        self.assertEqual(gear.toImage().pixelColor(0, 0).alpha(), 0)
        self.assertEqual(bluetooth.toImage().pixelColor(0, 0).alpha(), 0)

    def test_status_icons_have_spacing(self) -> None:
        from oxide_panel_qt import images

        spaced = images.status_pixmap(16, True)
        self.assertGreater(spaced.width(), 16 * 3)
        no_battery = images.status_pixmap(16, False)
        self.assertEqual(no_battery.width(), 16 * 2 + 3)

    def test_volume_icon_follows_the_level(self) -> None:
        from oxide_panel_qt.quick import _volume_icon

        self.assertEqual(_volume_icon(True, 80), "volume-off.svg")
        self.assertEqual(_volume_icon(False, 0), "volume-off.svg")
        self.assertEqual(_volume_icon(False, 10), "volume-1.svg")
        self.assertEqual(_volume_icon(False, 50), "volume-2.svg")
        self.assertEqual(_volume_icon(False, 90), "volume.svg")


class QuickDropdowns(unittest.TestCase):
    def tearDown(self) -> None:
        close_stray_menus()

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_dropdown_theme_is_dark_and_scoped(self) -> None:
        style = theme.stylesheet(theme.Accent(230, 97, 0))
        self.assertIn("QComboBox#QuickCombo QListView", style)
        self.assertIn("QComboBox#QuickCombo::down-arrow", style)

    def test_dropdown_popup_matches_combo_width(self) -> None:
        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        quick._show_page("sound")
        combo = quick._output_combo
        for item in ("Default", "One", "Two"):
            combo.addItem(item)
        combo.showPopup()
        self.app.processEvents()
        popup = combo.view().window()
        self.assertIsNot(popup, combo)
        self.assertEqual(popup.width(), combo.width())
        combo.hidePopup()


class QuickSession(unittest.TestCase):
    def tearDown(self) -> None:
        close_stray_menus()

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(theme.stylesheet(theme.Accent(230, 97, 0)))

    def setUp(self) -> None:
        from unittest import mock

        from oxide_settings import network as network_module
        from oxide_settings import power as power_module
        from oxide_settings import sound as sound_module

        # These tests move the real volume sliders and click wired controls;
        # never let a test change the person's sound, Wi-Fi radio, or power
        # profile.
        for module, names in (
            (sound_module, ("set_volume", "set_mute", "set_default")),
            (network_module, ("set_wifi_enabled", "set_wwan_enabled", "set_airplane_mode")),
            (power_module, ("set_profile",)),
        ):
            for name in names:
                patcher = mock.patch.object(module, name)
                patcher.start()
                self.addCleanup(patcher.stop)

    def _settle(self) -> None:
        end = time.monotonic() + 0.4
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def _quick(self) -> tuple[Panel, QuickSettings]:
        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()
        return panel, quick

    def test_top_row_has_logout_and_shutdown_buttons(self) -> None:
        _panel, quick = self._quick()
        tips = [
            button.toolTip()
            for button in quick.plate.findChildren(
                __import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton
            )
            if button.objectName() == "QuickTopButton"
        ]
        self.assertIn("Log out", tips)
        self.assertIn("Shut down", tips)

    def test_subpage_headers_have_title_and_toggle(self) -> None:
        from oxide_panel_qt.quick import QuickSwitch
        from PySide6.QtWidgets import QLabel

        def title(page: str) -> str:
            header = quick.pages[page].findChild(QWidget, "QuickPageHeader")
            return header.findChild(QLabel, "QuickSubTitle").text()

        _panel, quick = self._quick()
        quick._show_page("wifi")
        self._settle()
        self.assertEqual(title("wifi"), "Wi-Fi")
        self.assertIsInstance(quick.wifi_switch, QuickSwitch)
        self.assertEqual(
            quick.wifi_switch.parentWidget(),
            quick.pages["wifi"].findChild(QWidget, "QuickPageHeader"),
        )

        quick._show_page("bluetooth")
        self._settle()
        self.assertEqual(title("bluetooth"), "Bluetooth")
        self.assertEqual(
            quick.bluetooth_switch.parentWidget(),
            quick.pages["bluetooth"].findChild(QWidget, "QuickPageHeader"),
        )

        quick._show_page("sound")
        self._settle()
        self.assertEqual(title("sound"), "Sound")

    def test_switch_geometry_and_animation(self) -> None:
        _panel, quick = self._quick()
        switch = quick.wifi_switch
        self.assertEqual(switch.width(), 40)
        self.assertEqual(switch.height(), 22)
        self.assertEqual(switch._animation.duration(), 130)
        switch.set_checked(False)
        self.assertFalse(switch.isChecked())
        switch.set_checked(True)
        self.assertTrue(switch.isChecked())
        self._settle()
        self.assertEqual(round(switch._offset), 1)
        self.assertEqual(round(3 + switch._offset * 18), 21)

    def test_tile_body_press_moves_content_with_it(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        _panel, quick = self._quick()
        tile = quick._tiles["wifi"]
        body = tile.body
        arrow = quick._arrows["wifi"]
        base_tile = tile.pos()
        base_body = body.pos()
        base_arrow = arrow.pos()
        title_y = tile.title_label.mapTo(quick.plate, QPoint(0, 0)).y()
        arrow_y = arrow.mapTo(quick.plate, QPoint(0, 0)).y()
        QTest.mousePress(body, Qt.MouseButton.LeftButton, pos=body.rect().center())
        self.app.processEvents()
        # The main button dips with its content; the arrow stays put.
        self.assertEqual(body.pos(), base_body + QPoint(0, 2))
        self.assertEqual(
            tile.title_label.mapTo(quick.plate, QPoint(0, 0)).y(), title_y + 2
        )
        self.assertEqual(tile.pos(), base_tile)
        self.assertEqual(arrow.pos(), base_arrow)
        self.assertEqual(arrow.mapTo(quick.plate, QPoint(0, 0)).y(), arrow_y)
        QTest.mouseRelease(body, Qt.MouseButton.LeftButton, pos=body.rect().center())
        self.app.processEvents()
        self.assertEqual(body.pos(), base_body)

    def test_every_subpage_header_has_a_back_button(self) -> None:
        from PySide6.QtWidgets import QPushButton

        _panel, quick = self._quick()
        quick._show_page("sound")
        self._settle()
        for name in ("wifi", "bluetooth", "power", "sound", "session"):
            header = quick.pages[name].findChild(QWidget, "QuickPageHeader")
            back = header.findChild(QPushButton, "QuickBack")
            self.assertEqual(back.text(), "")
            self.assertFalse(back.icon().isNull())

    def test_logout_button_opens_the_confirmation_page(self) -> None:
        _panel, quick = self._quick()
        quick._ask_confirm("logout")
        self._settle()
        self.assertEqual(quick._current, "session")
        self.assertEqual(quick.confirm_question.text(), "Log out now?")
        self.assertEqual(quick.confirm_button.text(), "Log out")
        self.assertEqual(quick.confirm_icon_name, "logout.svg")
        self.assertFalse(quick.confirm_icon.pixmap().isNull())
        header = quick.pages["session"].findChild(QWidget, "QuickPageHeader")
        title = header.findChild(QLabel, "QuickSubTitle")
        self.assertEqual(title.text(), "Session")

    def test_power_button_opens_the_shutdown_confirmation(self) -> None:
        _panel, quick = self._quick()
        quick._ask_confirm("shutdown")
        self._settle()
        self.assertEqual(quick.confirm_question.text(), "Shut down now?")
        self.assertEqual(quick.confirm_button.text(), "Shut down")
        self.assertEqual(quick.confirm_icon_name, "power.svg")

    def test_confirm_hands_the_answer_to_the_panel(self) -> None:
        panel, quick = self._quick()
        quick._ask_confirm("logout")
        self._settle()
        quick._confirm_action()
        self.assertEqual(panel.confirmed, ["logout"])

    def test_power_page_header_sits_at_top_with_even_rows(self) -> None:
        from PySide6.QtWidgets import QWidget

        _panel, quick = self._quick()
        quick._show_page("power")
        self._settle()
        page = quick.pages["power"]
        header = page.findChild(QWidget, "QuickPageHeader")
        self.assertEqual(header.geometry().top(), 0)
        tops = [button.geometry().top() for button in quick._profiles.values()]
        heights = [button.geometry().height() for button in quick._profiles.values()]
        gaps = [b - a for a, b in zip(tops, tops[1:])]
        self.assertTrue(all(gap == gaps[0] for gap in gaps))
        # The profile menu is one plate: rows touch, divided by a hairline.
        self.assertEqual(gaps[0] - heights[0], 1)
        separators = [
            child
            for child in quick.pages["power"].findChildren(QFrame, "MenuSeparator")
        ]
        self.assertEqual(len(separators), 2)

    def test_power_rows_use_settings_style_radio_dots(self) -> None:
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt
        from oxide_panel_qt.quick import QuickRadio

        _panel, quick = self._quick()
        quick._show_page("power")
        self._settle()
        dots = [
            w
            for w in quick.pages["power"].findChildren(QuickRadio)
        ]
        self.assertEqual(len(dots), 3)
        for dot in dots:
            self.assertEqual((dot.width(), dot.height()), (22, 22))
        # The dots mirror their rows, and exactly one profile is active.
        for key, row in quick._profiles.items():
            dot = next(
                d for d in dots if d.parentWidget() is row
            )
            self.assertEqual(dot.isChecked(), row.isChecked())
        self.assertEqual(
            sum(1 for row in quick._profiles.values() if row.isChecked()), 1
        )
        # Clicking a row moves the dot through the exclusive group.
        target = next(
            key for key, row in quick._profiles.items() if not row.isChecked()
        )
        QTest.mouseClick(quick._profiles[target], Qt.MouseButton.LeftButton)
        self._settle()
        self.assertTrue(quick._profiles[target].isChecked())
        dot = next(
            d
            for d in dots
            if d.parentWidget() is quick._profiles[target]
        )
        self.assertTrue(dot.isChecked())

    def test_toggle_keeps_the_default_cursor(self) -> None:
        from PySide6.QtCore import Qt

        _panel, quick = self._quick()
        self.assertEqual(
            quick.wifi_switch.cursor().shape(), Qt.CursorShape.ArrowCursor
        )

    def test_pages_carry_their_own_sizes(self) -> None:
        _panel, quick = self._quick()
        # First open: pages already span the real viewport, not the
        # pre-layout width.
        for name, page in quick.pages.items():
            self.assertEqual(
                (name, page.width()), (name, quick.viewport.width())
            )
        self.assertEqual(quick.plate.width(), 360)
        main_w, main_h = quick._page_size("main")
        self.assertEqual(main_w, quick.plate.width())
        session_w, session_h = quick._page_size("session")
        self.assertLess(session_w, main_w)
        self.assertLess(session_h, main_h)
        for name in ("wifi", "bluetooth", "power", "sound"):
            self.assertEqual(quick._page_size(name)[0], main_w)

    def test_session_menu_shrinks_with_the_transition_easing(self) -> None:
        from PySide6.QtCore import QEasingCurve
        from PySide6.QtCore import QPropertyAnimation, QVariantAnimation

        _panel, quick = self._quick()
        quick._show_page("session")
        morphs = [
            a
            for a in quick._animations
            if isinstance(a, QVariantAnimation)
            and not isinstance(a, QPropertyAnimation)
            and a.parent() is quick.plate
        ]
        self.assertEqual(len(morphs), 1)
        self.assertEqual(morphs[0].duration(), 220)
        self.assertEqual(
            morphs[0].easingCurve().type(),
            QEasingCurve.Type.InOutQuad,
        )
        self._settle()
        self.assertEqual(quick.plate.width(), quick._page_size("session")[0])
        self.assertEqual(
            quick.viewport.height(), quick._page_size("session")[1]
        )
        # Right edge stays pinned while the plate shrinks.
        self.assertEqual(
            quick.plate.x() + quick.plate.width(), 1280 - 10
        )

    def test_back_mid_slide_lands_on_main(self) -> None:
        _panel, quick = self._quick()
        quick._show_page("wifi")
        # Back 50ms in, long before the 220ms slide finishes.
        end = time.monotonic() + 0.05
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertEqual(quick._current, "wifi")
        quick._show_page("main")
        self._settle()
        self.assertEqual(quick._current, "main")
        self.assertTrue(quick.pages["main"].isVisible())
        self.assertFalse(quick.pages["wifi"].isVisible())

    def test_rapid_navigation_leaves_one_page(self) -> None:
        _panel, quick = self._quick()
        for name in ("wifi", "bluetooth", "power"):
            quick._show_page(name)
        self._settle()
        self.assertEqual(quick._current, "power")
        for name, page in quick.pages.items():
            self.assertEqual(page.isVisible(), name == "power")

    def test_back_slide_covers_the_wider_frame(self) -> None:
        from PySide6.QtCore import QPoint

        _panel, quick = self._quick()
        quick._ask_confirm("logout")
        self._settle()
        narrow = quick.viewport.width()
        quick._back()
        from oxide_panel_qt import quick as quick_module

        full_view_w = quick_module.WIDTH - 2 * quick_module.PLATE_MARGIN - 2 * quick_module.PLATE_BORDER
        incoming = quick.pages["main"]
        slide = quick._animations[1]
        self.assertEqual(slide.startValue(), QPoint(-full_view_w, 0))
        self.assertEqual(slide.endValue(), QPoint(0, 0))
        self.assertGreater(incoming.width(), narrow)
        # The outgoing compact page is untouched mid-flight.
        self.assertEqual(
            quick.pages["session"].width(), narrow
        )

    def test_confirm_grays_answers_and_keeps_menu_open(self) -> None:
        _panel, quick = self._quick()
        quick._ask_confirm("logout")
        self._settle()
        self.assertTrue(quick.confirm_cancel.isEnabled())
        self.assertTrue(quick.confirm_button.isEnabled())
        quick._confirm_action()
        self.assertFalse(quick.confirm_cancel.isEnabled())
        self.assertFalse(quick.confirm_button.isEnabled())
        self.assertTrue(quick.isVisible())
        self.assertEqual(quick._current, "session")

    def test_hardware_that_is_not_there_gets_no_tile_page_or_row(self) -> None:
        """The menu does not advertise radios the machine does not have."""
        _panel, quick = self._quick()
        state = dict(quick._last_state or {})
        state.update(
            wifi_available=False,
            bt_available=False,
            power_available=False,
            sound_available=False,
            airplane=None,
        )
        quick._apply_state("main", state, snap_sizes=False)
        for key in ("wifi", "bluetooth", "power", "airplane"):
            self.assertFalse(quick._tiles[key].isVisible(), key)
            arrow = quick._arrows.get(key)
            if arrow is not None:
                self.assertFalse(arrow.isVisible(), key)
        self.assertFalse(quick.volume_row.isVisible())
        # And nothing may route to a page whose hardware is gone.
        quick._show_page("wifi")
        self.assertEqual(quick._current, "main")
        quick._show_page("power")
        self.assertEqual(quick._current, "main")

    def test_the_airplane_tile_follows_rfkill(self) -> None:
        _panel, quick = self._quick()
        state = dict(quick._last_state or {})
        state["airplane"] = True
        quick._apply_state("main", state, snap_sizes=False)
        self.assertTrue(quick._tiles["airplane"].body.isChecked())
        self.assertEqual(
            quick._tiles["airplane"].subtitle_label.text(), "All radios off"
        )
        state["airplane"] = False
        quick._apply_state("main", state, snap_sizes=False)
        self.assertFalse(quick._tiles["airplane"].body.isChecked())
        self.assertEqual(quick._tiles["airplane"].subtitle_label.text(), "")

    def test_the_plate_sizes_for_whichever_rows_exist(self) -> None:
        from oxide_panel_qt.quick import (
            VIEWPORT_FULL,
            VIEWPORT_NO_BACKLIGHT,
            VIEWPORT_NO_SOUND,
        )

        _panel, quick = self._quick()
        self.assertEqual(quick._main_height(True, True), VIEWPORT_FULL)
        self.assertEqual(quick._main_height(False, True), VIEWPORT_NO_BACKLIGHT)
        self.assertEqual(quick._main_height(False, False), VIEWPORT_NO_SOUND)
        self.assertLess(VIEWPORT_NO_SOUND, VIEWPORT_NO_BACKLIGHT)

    def test_the_plate_shrinks_when_hardware_tiles_are_missing(self) -> None:
        from oxide_panel_qt import quick as quick_module

        _panel, quick = self._quick()
        state = dict(quick._last_state or {})
        state.update(
            wifi_available=False,
            bt_available=False,
            power_available=True,
            airplane=None,
            brightness=None,
            sound_available=True,
        )
        quick._last_state = state
        quick._apply_state("main", state, snap_sizes=True)
        self._settle()
        # Only the Power Mode / Night Light row survives: one tile row.
        expected = quick._main_height(
            False, True, 1, quick._mic_present(state)
        )
        self.assertEqual(quick.viewport.height(), expected)
        self.assertEqual(
            quick.plate.height(), expected + 2 * quick_module.PLATE_MARGIN
        )
        self.assertTrue(quick._tile_rows[0][0].isHidden())
        self.assertFalse(quick._tile_rows[1][0].isHidden())
        self.assertTrue(quick._tile_rows[2][0].isHidden())
        self.assertFalse(quick.volume_row.isHidden())
        self.assertTrue(quick.backlight_row.isHidden())
        # Subpages keep enough height for their lists and controls.
        self.assertEqual(quick._page_size("main")[1], expected)
        self.assertGreater(quick._page_size("power")[1], expected)

        # A machine with neither sound nor a power profile still has the
        # Night Light row: no sliders, one row.
        state.update(power_available=False, sound_available=False, snapshot=None)
        quick._last_state = state
        quick._apply_state("main", state, snap_sizes=True)
        self._settle()
        expected = quick._main_height(False, False, 1, False)
        self.assertEqual(quick.viewport.height(), expected)
        self.assertEqual(
            quick.plate.height(), expected + 2 * quick_module.PLATE_MARGIN
        )
        self.assertTrue(quick.volume_row.isHidden())
        self.assertTrue(quick._tile_rows[1][0].isVisible())
        self.assertFalse(quick._tile_rows[1][0].isHidden())

    def test_the_menu_polls_while_open_and_stops_when_hidden(self) -> None:
        _panel, quick = self._quick()
        self.assertTrue(quick._poll.isActive())
        # A hidden menu stops its own poll, whichever path closed it.
        quick.hide()
        quick._poll_state()
        self.assertFalse(quick._poll.isActive())
        # Opening arms it again.
        quick.open_at()
        self._settle()
        self.assertTrue(quick._poll.isActive())

    def test_a_refused_shutdown_restores_the_answers(self) -> None:
        _panel, quick = self._quick()
        quick._ask_confirm("logout")
        self._settle()
        quick._confirm_action()
        self.assertFalse(quick.confirm_button.isEnabled())
        quick.session_stayed()
        self.assertTrue(quick.confirm_cancel.isEnabled())
        self.assertTrue(quick.confirm_button.isEnabled())

    def test_reopen_regrays_while_closing_runs(self) -> None:
        from types import SimpleNamespace

        panel = Panel("top")
        panel.show()
        panel.session = SimpleNamespace(is_closing=lambda: True)
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()
        self.assertFalse(quick.confirm_cancel.isEnabled())
        self.assertFalse(quick.confirm_button.isEnabled())

    def test_reopening_restores_the_full_menu_size(self) -> None:
        _panel, quick = self._quick()
        full = (quick.plate.width(), quick.viewport.height())
        quick._show_page("session")
        self._settle()
        self.assertNotEqual(
            (quick.plate.width(), quick.viewport.height()), full
        )
        quick.dismissed()
        self._settle()
        quick.open_at()
        self._settle()
        self.assertEqual(
            (quick.plate.width(), quick.viewport.height()), full
        )
        from oxide_panel_qt.quick import QuickSettings

        class Device:
            def __init__(self, name: str, description: str) -> None:
                self.name = name
                self.description = description

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        devices = [
            Device("alsa_output.pci", "K2 Digital Stereo"),
            Device("bluez_output.abc", "Headphones"),
        ]
        quick._fill_combo(quick._output_combo, devices, "bluez_output.abc")
        texts = [
            quick._output_combo.itemText(i)
            for i in range(quick._output_combo.count())
        ]
        self.assertNotIn("Default", texts)
        self.assertEqual(texts, ["K2 Digital Stereo", "Headphones"])
        self.assertEqual(quick._output_combo.currentIndex(), 1)

    def test_device_combo_says_no_devices_when_empty(self) -> None:
        from oxide_panel_qt.quick import QuickSettings

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick._fill_combo(quick._output_combo, [], None)
        self.assertFalse(quick._output_combo.isEnabled())
        self.assertEqual(quick._output_combo.itemText(0), "No devices")

    def test_drag_writes_through_with_one_resolve(self) -> None:
        """The thumb mirrors instantly; the backend follows without re-querying."""
        from oxide_settings import sound as sound_module

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()
        quick._live_target.pop("volume", None)

        class FakeDevice:
            def __init__(self, name: str, volume: int) -> None:
                self.name = name
                self.description = name
                self.volume = volume
                self.muted = False

        class FakeSnapshot:
            outputs = [FakeDevice("out", 30)]
            inputs: list = []
            default_output = "out"
            default_input = None

        snapshots = 0
        calls: list[int] = []
        original_snapshot = sound_module.snapshot
        original_set_volume = sound_module.set_volume

        def fake_snapshot() -> FakeSnapshot:
            nonlocal snapshots
            snapshots += 1
            return FakeSnapshot()

        sound_module.snapshot = fake_snapshot  # type: ignore[method-assign]
        sound_module.set_volume = lambda *args: calls.append(args[2])  # type: ignore[method-assign]
        try:
            other = lambda v: (v + 40) % 101
            first = other(quick.volume.value())
            quick.volume.setValue(first)
            # The mirror follows the thumb instantly, on the GUI thread.
            self.assertEqual(quick._output.value(), first)
            quick._writer.drain()
            self.assertEqual(calls, [first])
            self.assertEqual(snapshots, 1)
            # A settled drag writes straight through again, no re-resolve.
            second = other(first)
            quick.volume.setValue(second)
            quick._writer.drain()
            self.assertEqual(calls, [first, second])
            self.assertEqual(snapshots, 1)
        finally:
            sound_module.snapshot = original_snapshot  # type: ignore[method-assign]
            sound_module.set_volume = original_set_volume  # type: ignore[method-assign]

    def test_changing_default_drops_the_cached_device(self) -> None:
        from oxide_settings import sound as sound_module

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()
        quick._live_target.pop("volume", None)

        class FakeDevice:
            def __init__(self, name: str, volume: int) -> None:
                self.name = name
                self.description = name
                self.volume = volume
                self.muted = False

        class FakeSnapshot:
            outputs = [
                FakeDevice("out", 30),
                FakeDevice("headphones", 40),
            ]
            inputs: list = []
            default_input = None

            def __init__(self, default_output: str | None) -> None:
                self.default_output = default_output

        snapshots = 0
        original_snapshot = sound_module.snapshot
        original_set_volume = sound_module.set_volume
        original_set_default = sound_module.set_default
        current = ["out"]
        calls: list[tuple] = []

        def fake_snapshot() -> FakeSnapshot:
            nonlocal snapshots
            snapshots += 1
            return FakeSnapshot(current[0])

        def fake_set_default(kind: object, name: str) -> None:
            if kind == sound_module.OUTPUT:
                current[0] = name

        sound_module.snapshot = fake_snapshot  # type: ignore[method-assign]
        sound_module.set_volume = lambda *args: calls.append(args[1:])  # type: ignore[method-assign]
        sound_module.set_default = fake_set_default  # type: ignore[method-assign]
        try:
            # Start cold so the drag has to resolve the device itself.
            quick._live_target.pop("volume", None)
            first = (quick.volume.value() + 40) % 101
            quick.volume.setValue(first)
            quick._writer.drain()
            self.assertEqual(snapshots, 1)
            self.assertEqual(calls[-1][0], "out")
            quick._fill_combo(
                quick._output_combo, FakeSnapshot.outputs, "out"
            )
            quick._output_combo.setCurrentIndex(
                quick._output_combo.findData("headphones")
            )
            # Wait for the default switch to land before dragging again.
            quick._writer.drain()
            # Picking a new default drops the cached device name...
            self.assertNotIn("volume", quick._live_target)
            second = (quick.volume.value() + 40) % 101
            quick.volume.setValue(second)
            quick._writer.drain()
            # ...so the next drag resolves (once) and writes to it.
            self.assertEqual(snapshots, 2)
            self.assertEqual(calls[-1][0], "headphones")
        finally:
            sound_module.snapshot = original_snapshot  # type: ignore[method-assign]
            sound_module.set_volume = original_set_volume  # type: ignore[method-assign]
            sound_module.set_default = original_set_default  # type: ignore[method-assign]

    def test_refresh_resets_thumb_silently_and_caches_device(self) -> None:
        from oxide_settings import sound as sound_module

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()

        class FakeDevice:
            def __init__(self, name: str, volume: int) -> None:
                self.name = name
                self.description = name
                self.volume = volume
                self.muted = False

        class FakeSnapshot:
            outputs = [FakeDevice("out", 30)]
            inputs: list = []
            default_output = "out"
            default_input = None

        snapshots = 0
        calls: list[int] = []
        original_snapshot = sound_module.snapshot
        original_set_volume = sound_module.set_volume

        def fake_snapshot() -> FakeSnapshot:
            nonlocal snapshots
            snapshots += 1
            return FakeSnapshot()

        sound_module.snapshot = fake_snapshot  # type: ignore[method-assign]
        sound_module.set_volume = lambda *args: calls.append(args[2])  # type: ignore[method-assign]
        try:
            # Start cold so the drag has to resolve the device itself.
            quick._live_target.pop("volume", None)
            first = (quick.volume.value() + 40) % 101
            quick.volume.setValue(first)
            quick._writer.drain()
            self.assertEqual(calls, [first])
            self.assertEqual(snapshots, 1)
            quick._refresh_page("main")
            self._settle()
            # Programmatic reset moves the thumb without writing, and caches
            # the default device for the next drag.
            self.assertEqual(quick.volume.value(), 30)
            self.assertEqual(calls, [first])
            self.assertEqual(quick._live_target.get("volume"), "out")
            second = (quick.volume.value() + 40) % 101
            quick.volume.setValue(second)
            quick._writer.drain()
            self.assertEqual(calls, [first, second])
            self.assertEqual(snapshots, 2)
        finally:
            sound_module.snapshot = original_snapshot  # type: ignore[method-assign]
            sound_module.set_volume = original_set_volume  # type: ignore[method-assign]

    def test_first_open_paints_the_warm_cache(self) -> None:
        """The plate opens with real values, not construction defaults."""
        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        self._settle()
        # Construction prefetches the truth while the plate is hidden.
        self.assertIsNotNone(quick._last_state)
        cached = quick._last_state
        painted: list[dict] = []
        original_apply = quick._apply_state
        quick._apply_state = lambda name, state, snap, cached=False: painted.append(  # type: ignore[method-assign]
            state
        )
        try:
            quick.open_at()
            # paint happens synchronously, in the very first frame; the
            # background re-read may correct it afterwards.
            self.assertEqual(painted, [cached])
        finally:
            quick._apply_state = original_apply  # type: ignore[method-assign]

    def test_write_refresh_does_not_flip_the_clicked_tile_back(self) -> None:
        """A toggle must not repaint the pre-click state over the user's choice."""
        _panel, quick = self._quick()
        # Qt flips the checkable button synchronously on the click.
        quick._tiles["wifi"].set_checked(True)
        stale = dict(quick._last_state)
        stale["wifi_enabled"] = False
        fresh = dict(stale)
        fresh["wifi_enabled"] = True
        quick._last_state = stale
        quick._collect_state = lambda: dict(fresh)  # type: ignore[method-assign]

        applied: list[dict] = []
        original_apply = quick._apply_state

        def record(name, state, snap):
            applied.append(state)
            original_apply(name, state, snap)

        quick._apply_state = record  # type: ignore[method-assign]
        try:
            quick._backend_then_refresh("wifi-toggle", lambda: None)
            quick._writer.drain()
            end = time.monotonic() + 0.15
            while time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
            # Only the fresh state was painted: no stale (pre-click) snapshot
            # was ever applied over the user's choice.
            self.assertEqual(len(applied), 1)
            self.assertIs(applied[0]["wifi_enabled"], True)
            self.assertTrue(quick._tiles["wifi"].body.isChecked())
        finally:
            quick._apply_state = original_apply  # type: ignore[method-assign]

    def test_rapid_toggles_both_reach_the_daemon_in_order(self) -> None:
        """Two quick clicks are two actions, not a latest-wins value."""
        _panel, quick = self._quick()
        applied: list[int] = []
        quick._backend_then_refresh("wifi-toggle", lambda: applied.append(1))
        quick._backend_then_refresh("wifi-toggle", lambda: applied.append(2))
        quick._writer.drain()
        self.assertEqual(applied, [1, 2])

    def test_read_in_flight_at_click_cannot_repaint_the_old_state(self) -> None:
        """A stale read started before a toggle must be discarded on landing."""
        from oxide_settings import sound as sound_module

        _panel, quick = self._quick()
        stale = dict(quick._last_state)
        stale["wifi_enabled"] = False
        fresh = dict(stale)
        fresh["wifi_enabled"] = True

        stale_gate = threading.Event()
        fresh_gate = threading.Event()
        calls = [0]

        def collect() -> dict:
            index = calls[0]
            calls[0] += 1
            (stale_gate if index == 0 else fresh_gate).wait(2)
            return dict(stale if index == 0 else fresh)

        quick._collect_state = collect  # type: ignore[method-assign]
        quick._last_state = dict(stale)
        quick._tiles["wifi"].set_checked(False)
        applied: list[bool] = []
        original_apply = quick._apply_state

        def record(name, state, snap, cached=False):
            applied.append(state["wifi_enabled"])
            original_apply(name, state, snap, cached)

        quick._apply_state = record  # type: ignore[method-assign]
        try:
            quick._refresh_page("main")  # read started before the click
            applied.clear()  # the pre-click cached paint is expected
            quick._tiles["wifi"].set_checked(True)
            quick._backend_then_refresh("wifi-toggle", lambda: None)
            stale_gate.set()
            end = time.monotonic() + 0.12
            while time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
            # The stale answer was thrown away; no pre-click repaint happened.
            self.assertEqual(applied, [])
            self.assertTrue(quick._tiles["wifi"].body.isChecked())
            fresh_gate.set()
            end = time.monotonic() + 0.12
            while time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertEqual(applied, [True])
        finally:
            stale_gate.set()
            fresh_gate.set()
            quick._apply_state = original_apply  # type: ignore[method-assign]

    def test_refresh_does_not_yank_the_thumb_during_a_drag(self) -> None:
        """A daemon read landing mid-drag must not move the slider."""
        from oxide_settings import sound as sound_module

        panel = Panel("top")
        panel.show()
        quick = QuickSettings(panel, Driver(panel))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        quick.open_at()
        self._settle()

        class FakeDevice:
            def __init__(self, name: str, volume: int) -> None:
                self.name = name
                self.description = name
                self.volume = volume
                self.muted = False

        class FakeSnapshot:
            outputs = [FakeDevice("out", 30)]
            inputs: list = []
            default_output = "out"
            default_input = None

        original = sound_module.snapshot
        sound_module.snapshot = FakeSnapshot  # type: ignore[method-assign]
        try:
            # Move the thumb without going through the write path: this test
            # is about the refresh, not about the sound server.
            quick.volume.blockSignals(True)
            quick.volume.setSliderDown(True)
            quick.volume.setValue(80)
            quick.volume.blockSignals(False)
            quick._refresh_page("main")
            self._settle()
            self.assertEqual(quick.volume.value(), 80)
            quick.volume.setSliderDown(False)
            # After release the next refresh may correct the thumb again.
            quick._refresh_page("main")
            self._settle()
            self.assertEqual(quick.volume.value(), 30)
        finally:
            sound_module.snapshot = original  # type: ignore[method-assign]


    def test_context_menu_is_one_plate_with_separated_rows(self) -> None:
        from types import SimpleNamespace

        from oxide_panel_qt.context import ContextMenu

        panel = Panel("top")
        panel.show()
        rows = [
            ("pin", "Pin to panel", "pin.svg", True),
            ("launch", "Launch another", "apps.svg", True),
            ("quit", "Quit", "close.svg", True),
        ]
        panel.bar = SimpleNamespace(context_rows=lambda _square: rows)
        menu = ContextMenu(panel, Driver(panel))
        menu._fill(object())
        buttons = menu.plate.findChildren(QPushButton, "ContextRow")
        separators = menu.plate.findChildren(QFrame, "MenuSeparator")
        self.assertEqual(len(buttons), 3)
        self.assertEqual(len(separators), 2)
        order = [menu.rows.itemAt(i).widget().objectName() for i in range(menu.rows.count())]
        self.assertEqual(
            order,
            [
                "ContextRow",
                "MenuSeparator",
                "ContextRow",
                "MenuSeparator",
                "ContextRow",
            ],
        )

    def test_both_right_menus_close_on_the_same_accelerating_curve(self) -> None:
        """The quick plate and the calendar leave the way they came in, reversed."""
        panel = Panel("top")
        panel.show()
        for surface in (QuickSettings(panel, Driver(panel)), Calendar(panel, Driver(panel))):
            surface.setGeometry(0, 0, 1280, 800)
            surface.show()
            curves: dict[str, object] = {}
            fade, move = surface._fade, surface._move
            surface._fade = (  # type: ignore[method-assign]
                lambda start, end, duration, curve=None, on_done=None: curves.update(
                    fade=curve
                )
            )
            surface._move = (  # type: ignore[method-assign]
                lambda to, duration, curve=None, on_done=None: curves.update(move=curve)
            )
            try:
                surface.close_surface()
            finally:
                surface._fade, surface._move = fade, move
            self.assertEqual(curves, {"fade": easings.ease_in, "move": easings.ease_in})
            # Actually take it down: no live surface or writer may outlive the
            # test, or a later test's event loop hits a half-freed widget.
            surface.close_surface()
            self._settle()

    def test_calendar_is_a_custom_month_with_an_empty_state(self) -> None:
        panel = Panel("top")
        panel.show()
        calendar = Calendar(panel, Driver(panel))
        self.assertIsInstance(calendar.grid, MonthView)
        days = calendar.grid.findChildren(QPushButton, "CalendarDay")
        self.assertEqual(len(days), 42)
        self.assertTrue(
            any(button.property("today") for button in days)
        )
        title = calendar.grid.title.text()
        calendar.grid.next.click()
        self.assertNotEqual(calendar.grid.title.text(), title)
        calendar.grid.previous.click()
        self.assertEqual(calendar.grid.title.text(), title)
        calendar.open_at()
        self.assertEqual(calendar.notifications.item(0).text(), "No notifications")

    def test_wifi_icon_follows_strength_and_connection(self) -> None:
        from oxide_panel_qt.quick import _wifi_icon

        self.assertEqual(_wifi_icon(False, "Home", 80), "wifi-off.svg")
        self.assertEqual(_wifi_icon(True, "", 80), "wifi-off.svg")
        self.assertEqual(_wifi_icon(True, "Home", 80), "wifi.svg")
        self.assertEqual(_wifi_icon(True, "Home", 50), "wifi-2.svg")
        self.assertEqual(_wifi_icon(True, "Home", 15), "wifi-1.svg")

    def test_session_end_closes_the_menu_without_a_prefetch(self) -> None:
        """The exit animation takes the question down; nothing reopens."""
        _panel, quick = self._quick()
        quick._ask_confirm("logout")
        quick._confirm_action()
        self.assertTrue(quick.is_open())
        prefetches = [0]
        quick._prefetch_state = lambda: prefetches.__setitem__(0, prefetches[0] + 1)  # type: ignore[method-assign]
        quick.close_for_session_end()
        self._settle()
        self.assertFalse(quick.isVisible())
        self.assertEqual(prefetches, [0])


    def test_tile_body_and_arrow_highlight_together(self) -> None:
        """The connected arrow must not lag the main button on a click."""
        _panel, quick = self._quick()
        # No daemon work: the test is only about the two buttons' state.
        quick._backend_then_refresh = lambda *args, **kwargs: None  # type: ignore[method-assign]
        tile = quick._tiles["wifi"]
        arrow = quick._arrows["wifi"]
        quick._set_tile("wifi", False)
        self.assertFalse(tile.body.isChecked())
        self.assertEqual(arrow.property("active"), "false")

        tile.body.click()
        self.assertTrue(tile.body.isChecked())
        self.assertEqual(arrow.property("active"), "true")

        tile.body.click()
        self.assertFalse(tile.body.isChecked())
        self.assertEqual(arrow.property("active"), "false")


if __name__ == "__main__":
    unittest.main()
