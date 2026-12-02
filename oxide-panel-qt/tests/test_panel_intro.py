"""The bar's startup slide starts when the panel is first drawn.

The panel installs notifications, polkit and sounds before its event loop turns.
That can take longer than the 250 ms intro, so starting the clock when the
animation was scheduled made the slide finish before a frame was shown. The
bar is now put on its edge before the window is shown, and the clock starts on
the first frame.
"""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt.bar import Bar  # noqa: E402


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
