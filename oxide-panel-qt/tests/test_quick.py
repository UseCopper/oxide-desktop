"""The quick settings and calendar plates open on the bar's side."""

from __future__ import annotations

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSize  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt import theme  # noqa: E402
from oxide_panel_qt.animation import Driver  # noqa: E402
from oxide_panel_qt.quick import Calendar, QuickSettings  # noqa: E402


class Channel:
    def send(self, _message: str) -> None:
        pass


class Panel(QWidget):
    def __init__(self, position: str) -> None:
        super().__init__()
        self.panel_position = position
        self.channel = Channel()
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


class QuickPlacement(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
