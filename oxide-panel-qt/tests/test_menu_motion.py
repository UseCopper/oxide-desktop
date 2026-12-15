"""The preview row moves the way the bar does when a window leaves.

A window closing between two others used to fade in place and then let the
survivors jump over the gap while only the plate eased. The bar keeps its old
row shape during the fade and then slides the neighbours across; the menu now
does the same.
"""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSize  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt import menu  # noqa: E402
from oxide_panel_qt.animation import Driver  # noqa: E402


class Channel:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, message: str) -> None:
        self.messages.append(message)


class Context:
    def is_open(self) -> bool:
        return False

    def is_closing(self) -> bool:
        return False


class Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.panel_position = "top"
        self.channel = Channel()
        self.context = Context()

    def window_size(self) -> QSize:
        return QSize(1000, 40)

    def bar_rect(self) -> QRect:
        return QRect(0, 0, 1000, 32)

    def update_mask(self) -> None:
        pass

    def tooltips_suppressed(self, _value: bool) -> None:
        pass

    def preview_entered(self) -> None:
        pass

    def preview_left(self) -> None:
        pass


def window(identifier: int) -> SimpleNamespace:
    return SimpleNamespace(
        id=identifier, title=f"Window {identifier}", focused=False, app_id="app"
    )


class Reveal(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_the_menu_reveals_when_the_first_capture_lands(self) -> None:
        # Waiting for every window (or the 250ms fallback) held the whole menu
        # back behind the slowest capture; the first image is enough, and the
        # rest pop in as they arrive.
        panel = Panel()
        panel.show()
        preview = menu.PreviewMenu(panel, Driver(panel))
        preview._icon = 500
        preview._build_entries([window(1), window(2)], settled=True)
        preview._waiting_for_reveal = True
        preview._reveal_started = preview.driver.now()
        preview._tick(0.001)
        self.assertTrue(preview._waiting_for_reveal)
        self.assertFalse(preview.isVisible())
        preview.set_image(1, QImage(64, 32, QImage.Format.Format_ARGB32))
        self.assertFalse(preview._waiting_for_reveal)
        self.assertTrue(preview.isVisible())
        preview.hide()
        preview.deleteLater()


class ClosingRow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.panel = Panel()
        self.menu = menu.PreviewMenu(self.panel, Driver(self.panel))
        self.menu._icon = 500
        self.menu._build_entries([window(1), window(2), window(3)], settled=True)
        self.menu._relayout()
        self.panel.show()
        self.menu.show()

    def tearDown(self) -> None:
        self.menu.hide()
        self.menu.deleteLater()

    def step(self, milliseconds: float) -> None:
        self.menu._tick(milliseconds / 1000.0)

    def cells(self) -> dict[int, int]:
        return {
            identifier: cell.x()
            for identifier, cell in zip(self.menu.order, self.menu._cells)
        }

    def test_survivors_hold_still_then_slide_across_the_gap(self) -> None:
        self.assertEqual(self.cells(), {1: 6, 2: 132, 3: 258})
        self.menu.update_windows([window(1), window(3)])

        # Fade the middle card where it stands: the neighbours do not move.
        for _ in range(40):
            self.step(16)
            if self.menu.stage == menu.Stage.TRIMMING:
                break
            self.assertEqual(self.cells()[3], 258)

        self.assertEqual(self.menu.stage, menu.Stage.TRIMMING)
        # The first trim frame starts from the old row, not the new one.
        self.assertEqual(self.cells(), {1: 6, 3: 258})

        seen: list[int] = []
        for _ in range(40):
            self.step(16)
            seen.append(self.cells()[3])
            for cell in self.menu._cells:
                # The plate closes around the cards: a card that outran the
                # easing would be clipped by its own menu.
                self.assertLessEqual(cell.right(), self.menu._plate.right())
            if self.menu.stage == menu.Stage.IDLE:
                break

        self.assertEqual(self.menu.stage, menu.Stage.IDLE)
        self.assertEqual(self.cells(), {1: 6, 3: 132})
        # It slides left the whole way, with intermediate positions on screen.
        self.assertTrue(any(132 < x < 258 for x in seen), seen)
        self.assertEqual(seen, sorted(seen, reverse=True))

    def test_the_plate_and_the_cards_finish_together(self) -> None:
        self.menu.update_windows([window(1), window(3)])
        trimmed = False
        for _ in range(100):
            self.step(16)
            if self.menu.stage == menu.Stage.TRIMMING:
                trimmed = True
            elif trimmed and self.menu.stage == menu.Stage.IDLE:
                break
        self.assertTrue(trimmed)
        self.assertEqual(self.menu.width(), self.menu._plate.width())
        self.assertEqual(self.menu.width(), 258)


if __name__ == "__main__":
    unittest.main()
