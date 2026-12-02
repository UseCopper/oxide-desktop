"""The Alt+Tab sheet paints through the painter Qt already opened.

The canvas used to create a second `QPainter` on itself from inside its
`paintEvent`. Qt refuses that, and the failure corrupted the panel's shared
backing store: the session question then painted with its right side missing.
"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt.switcher import Switcher  # noqa: E402


class Driver:
    def now(self) -> float:
        return 0.0

    def add(self, _callback) -> None:
        pass


class SwitcherPainting(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_the_painter_it_is_given_is_still_active(self) -> None:
        panel = QWidget()
        switcher = Switcher(panel, Driver(), panel)
        image = QImage(200, 120, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        switcher.paint(painter)
        self.assertTrue(painter.isActive(), "paint() must not end Qt's painter")
        painter.end()


if __name__ == "__main__":
    unittest.main()
