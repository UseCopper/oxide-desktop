"""The bar's startup slide starts when the panel is first drawn.

The panel installs notifications, polkit and sounds before its event loop turns.
That can take longer than the 250 ms intro, so starting the clock when the
animation was scheduled made the slide finish before a frame was shown. The
bar is now put on its edge before the window is shown, and the clock starts on
the first frame.
"""

from __future__ import annotations

import gc
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDateTime, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt.bar import Bar  # noqa: E402
from oxide_panel_qt.quick import Calendar  # noqa: E402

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
    global _ENV_DIR, _ENV_SAVED
    _ENV_DIR = tempfile.TemporaryDirectory(prefix="oxide-panel-intro-tests-")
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


def tearDownModule() -> None:
    global _ENV_DIR
    # Collect test-created widget cycles before asking Qt for its widget list:
    # a half-collected Python subclass wrapper makes PySide's allWidgets()
    # wrapper lookup crash while recreating it.
    gc.collect()
    app = QApplication.instance()
    if app is not None:
        for widget in list(QApplication.allWidgets()):
            for name in ("_clock_timer", "_hidden_refresh", "_poll"):
                timer = getattr(widget, name, None)
                if timer is not None:
                    try:
                        timer.stop()
                    except RuntimeError:
                        pass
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


class Clock:
    def __init__(self) -> None:
        self.time = 100.0
        self.items: list = []

    def now(self) -> float:
        return self.time

    def add(self, callback) -> None:
        self.items.append(callback)


class Layout:
    def pinned_without_windows(self, _running) -> list[str]:
        return []

    def arrange(self, keys) -> list[str]:
        return list(keys)


class Panel(QWidget):
    def __init__(self, position: str) -> None:
        super().__init__()
        self.panel_position = position
        self.layout_conf = Layout()
        self.mask_updates = 0
        self.sent: list[str] = []
        self.channel = SimpleNamespace(send=self.sent.append)
        self.resize(1000, 800)

    def update_mask(self) -> None:
        self.mask_updates += 1

    def menus_are_open(self) -> bool:
        return False


class Intro(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def bar(self, position: str) -> tuple[Bar, Clock]:
        panel = Panel(position)
        driver = Clock()
        bar = Bar(panel, driver, panel)
        bar.setFixedHeight(40)
        if position == "top":
            bar.move(0, 0)
        else:
            bar.move(0, panel.height() - bar.height())
        return bar, driver

    def test_a_top_bar_starts_above_its_edge_and_slides_down(self) -> None:
        bar, driver = self.bar("top")
        bar.play_intro()
        # The first frame is already tucked away, before the window is shown.
        self.assertEqual(bar.y(), -40)

        # Startup took a second: the intro must still be at its beginning.
        driver.time += 1.0
        self.assertTrue(driver.items[0](0.016))
        self.assertEqual(bar.y(), -40)

        driver.time += 0.125
        driver.items[0](0.016)
        self.assertLess(bar.y(), 0)
        self.assertGreater(bar.y(), -40)

        driver.time += 0.5
        driver.items[0](0.016)
        self.assertEqual(bar.y(), 0)

    def test_a_bottom_bar_starts_below_its_edge_and_slides_up(self) -> None:
        bar, driver = self.bar("bottom")
        bar.play_intro()
        self.assertEqual(bar.y(), 800)

        driver.time += 1.0
        driver.items[0](0.016)
        self.assertEqual(bar.y(), 800)

        driver.time += 0.125
        driver.items[0](0.016)
        self.assertLess(bar.y(), 800)
        self.assertGreater(bar.y(), 760)

        driver.time += 0.5
        driver.items[0](0.016)
        self.assertEqual(bar.y(), 760)

    def test_the_input_region_follows_the_bar_and_lands_on_its_strip(self) -> None:
        bar, driver = self.bar("top")
        before = bar.panel.mask_updates
        bar.play_intro()
        self.assertGreater(bar.panel.mask_updates, before)

        driver.time += 1.0
        driver.items[0](0.016)
        before = bar.panel.mask_updates
        driver.time += 0.125
        driver.items[0](0.016)
        self.assertGreater(bar.panel.mask_updates, before)

        before = bar.panel.mask_updates
        driver.time += 0.5
        driver.items[0](0.016)
        self.assertEqual(bar._start_offset, 0)
        # The last move republished the resting strip, so the icons can be hit.
        self.assertGreater(bar.panel.mask_updates, before)

    def test_the_bar_hides_glyphs_for_hardware_that_is_not_there(self) -> None:
        from oxide_panel_qt import images

        bar, _driver = self.bar("top")
        bar.set_battery_present(True)
        bar.set_wifi_present(True)
        bar.set_volume_present(True)
        full = bar._quick_button._pixmap.width()
        self.assertEqual(
            full,
            images.status_pixmap(20, True, "wifi-off.svg", "volume.svg").width(),
        )
        bar.set_wifi_present(False)
        bar.set_volume_present(False)
        bar.set_battery_present(False)
        bare = bar._quick_button._pixmap.width()
        self.assertLess(bare, full)
        self.assertEqual(bare, 20)

    def test_leaving_slides_the_bar_back_out_with_the_reverse_curve(self) -> None:
        bar, driver = self.bar("top")
        bar.play_outro()
        # It starts at rest, unlike the intro which starts off-screen.
        self.assertEqual(bar.y(), 0)
        driver.items[0](0.016)  # start the clock
        self.assertEqual(bar.y(), 0)
        # The reverse of an ease-out back-loads: barely moved at mid-clock.
        driver.time += 0.125
        driver.items[0](0.016)
        self.assertGreaterEqual(bar.y(), -8)
        self.assertLess(bar.y(), 0)
        driver.time += 0.5
        driver.items[0](0.016)
        self.assertEqual(bar.y(), -40)

    def test_a_refused_shutdown_brings_the_bar_back(self) -> None:
        bar, driver = self.bar("bottom")
        bar.play_outro()
        driver.items[0](0.016)
        driver.time += 0.125
        driver.items[0](0.016)
        self.assertGreater(bar.y(), 760)
        bar.cancel_outro()
        self.assertEqual(bar.y(), 760)
        # The old outro must not resume after the cancellation.
        driver.time += 0.5
        for tick in list(driver.items):
            tick(0.016)
        self.assertEqual(bar.y(), 760)


    def test_dock_positions_are_published_to_the_compositor(self) -> None:
        from oxide_panel_qt.bar import Square

        panel = Panel("top")
        driver = Clock()
        bar = Bar(panel, driver, panel)
        panel.resize(1280, 800)
        bar.resize(1280, 40)
        bar._order = ["firefox", "code"]
        for key in bar._order:
            bar._squares[key] = Square(bar, key, bar)
        panel.sent.clear()
        bar._send_dock_positions()
        frame = panel.sent[-1]
        fields = frame.split("\t")
        self.assertEqual(fields[0], "dock")
        self.assertEqual(int(fields[1]), 2)
        self.assertEqual((fields[2], fields[5]), ("firefox", "code"))
        # The clock tick calls this every second: an unchanged row is not
        # re-sent, and a reconnect asks for it again.
        bar._send_dock_positions()
        self.assertEqual(len(panel.sent), 1)
        bar._order.append("third")
        bar._squares["third"] = Square(bar, "third", bar)
        bar._send_dock_positions()
        self.assertEqual(len(panel.sent), 2)
        bar.reset_dock_positions()
        bar._send_dock_positions()
        self.assertEqual(len(panel.sent), 3)

    def test_the_clock_slot_never_changes_width_with_the_time(self) -> None:
        bar, _driver = self.bar("top")
        bar._clock.set_now(QDateTime(2026, 12, 7, 1, 2, 3))
        narrow = bar._clock.width()
        bar._clock.set_now(QDateTime(2026, 12, 7, 11, 11, 11))
        self.assertEqual(narrow, bar._clock.width())
        self.assertEqual(
            bar._clock.time_label.alignment(),
            Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter,
        )
        # The default is a 12-hour clock without seconds: time only, no date.
        self.assertEqual(bar._clock.time_label.text(), "11:11 AM")
        self.assertFalse(hasattr(bar._clock, "date_label"))

    def test_clock_honours_the_configured_format(self) -> None:
        bar, _driver = self.bar("top")
        now = QDateTime(2026, 12, 7, 16, 5, 9)
        for use_24h, seconds, expected in (
            (False, False, "4:05 PM"),
            (False, True, "4:05:09 PM"),
            (True, False, "16:05"),
            (True, True, "16:05:09"),
        ):
            bar._clock.configure(use_24h, seconds)
            bar._clock.set_now(now)
            self.assertEqual(bar._clock.time_label.text(), expected)

    def test_right_cluster_fits_inside_the_bar(self) -> None:
        bar, _driver = self.bar("top")
        bar.resize(1280, 40)
        bar._tick_clock()
        # The strip is flush with the right edge; only the left side keeps the
        # bar's padding.
        self.assertEqual(
            bar._status.geometry().x() + bar._status.geometry().width(), 1280
        )
        self.assertGreater(bar._status.width(), 0)
        self.assertLessEqual(bar._status.width(), 1280)
        self.assertGreaterEqual(bar._right_width, bar._status.width())
        # The hover fill must reach the bar's top and bottom edges, not sit in
        # a 30px button centred in a 40px bar.
        bar._status.layout().activate()
        self.assertEqual(bar._clock.height(), bar.height())
        self.assertEqual(bar._quick_button.height(), bar.height())
        self.assertGreater(bar.tray.width(), 0)
        self.assertIsInstance(bar._quick_button, QWidget)
        self.assertIsNot(bar._quick_button, bar._clock)


class Prewarm(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_the_effect_is_recreated_only_when_the_plate_resized(self) -> None:
        # Re-creating it on every open dropped the cached source pixmap, and
        # re-rendering a whole plate is most of what a first open cost.
        panel = Panel("top")
        calendar = Calendar(panel, Clock(), panel)
        calendar._refresh_effect()
        kept = calendar._effect
        calendar._refresh_effect()
        self.assertIs(calendar._effect, kept, "same size, same effect")
        calendar.plate.setFixedSize(calendar.plate.width() + 40, calendar.plate.height())
        calendar._refresh_effect()
        self.assertIsNot(calendar._effect, kept, "a resize means a fresh effect")

    def test_prewarm_pays_the_cost_without_opening(self) -> None:
        # The first open's polish/layout/paint happens at idle instead; the
        # surface stays hidden and says nothing to the compositor.
        panel = Panel("top")
        calendar = Calendar(panel, Clock(), panel)
        calendar.prewarm()
        self.assertFalse(calendar.isVisible())
        self.assertEqual(panel.sent, [])


class StartupSquares(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def bar(self) -> Bar:
        panel = Panel("top")
        bar = Bar(panel, Clock(), panel)
        bar.setFixedHeight(40)
        return bar

    def test_apps_open_at_startup_are_already_opaque(self) -> None:
        bar = self.bar()
        bar._pending_override = {"firefox", "terminal"}
        windows = [
            SimpleNamespace(app_id="firefox", id=1, title="Firefox", focused=False),
            SimpleNamespace(app_id="terminal", id=2, title="Terminal", focused=False),
        ]
        bar.sync(windows)
        self.assertEqual(bar._squares["firefox"].alpha, 1.0)
        self.assertEqual(bar._squares["terminal"].alpha, 1.0)
        self.assertFalse(bar._first_population)

        # A window opened after startup still gets the arrival fade.
        bar._pending_override = {"editor"}
        bar.sync(
            windows
            + [SimpleNamespace(app_id="editor", id=3, title="Editor", focused=False)]
        )
        self.assertEqual(bar._squares["editor"].alpha, 0.0)


if __name__ == "__main__":
    unittest.main()
