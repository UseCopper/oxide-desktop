"""The launcher answers a session question at its own foot."""

from __future__ import annotations

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSize  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

from oxide_panel_qt import theme  # noqa: E402
from oxide_panel_qt.animation import Driver  # noqa: E402
from oxide_panel_qt.launcher import LAUNCHER_HEIGHT, Launcher  # noqa: E402


class Channel:
    def is_connected(self) -> bool:
        return True

    def send(self, _message: str) -> None:
        pass


class Panel(QWidget):
    panel_position = "top"

    def __init__(self) -> None:
        super().__init__()
        self.channel = Channel()
        self.confirmed: list[str] = []
        self.resize(1280, 800)

    def bar_rect(self) -> QRect:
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


class LauncherConfirmation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(theme.stylesheet(theme.Accent(230, 97, 0)))

    def setUp(self) -> None:
        self.panel = Panel()
        self.panel.show()
        self.launcher = Launcher(self.panel, Driver(self.panel), self.panel)
        self.launcher.setGeometry(0, 0, 1280, 800)
        self.launcher.hide()
        self.launcher.open_launcher()
        self._settle()
        buttons = [
            button
            for button in self.launcher.plate.findChildren(QPushButton)
            if button.objectName() == "LauncherAction"
        ]
        self.logout = next(
            button for button in buttons if button.toolTip() == "Log out"
        )

    def tearDown(self) -> None:
        self.launcher.close_now() if hasattr(self.launcher, "close_now") else None
        self.panel.close()

    def _settle(self, seconds: float = 0.4) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def test_the_plate_grows_before_the_answer_appears(self) -> None:
        self.logout.click()
        end = time.monotonic() + 0.06
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

        self.assertGreater(self.launcher.plate.height(), LAUNCHER_HEIGHT)
        self.assertFalse(self.launcher.confirm_widget.isVisible())
        self.assertTrue(self.launcher.growth_widget.isVisible())
        self.assertGreater(self.launcher.growth_widget.height(), 0)

        self._settle()
        self.assertTrue(self.launcher.confirm_widget.isVisible())
        self.assertFalse(self.launcher.growth_widget.isVisible())

    def test_the_answer_keeps_the_menu_above_it_in_place(self) -> None:
        self.logout.click()
        self._settle()
        added = self.launcher.plate.height() - LAUNCHER_HEIGHT
        self.assertEqual(added, self.launcher.confirm_widget.height())

    def test_dismissing_during_the_growth_is_safe(self) -> None:
        self.logout.click()
        end = time.monotonic() + 0.05
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.launcher.dismissed()
        self._settle()
        self.assertFalse(self.launcher.isVisible())

    def test_the_answer_expands_the_menu_and_greys_out_the_button(self) -> None:
        self.assertEqual(self.launcher.plate.height(), LAUNCHER_HEIGHT)
        self.assertFalse(self.launcher.confirm_widget.isVisible())

        self.logout.click()
        self._settle()

        self.assertGreater(self.launcher.plate.height(), LAUNCHER_HEIGHT)
        self.assertTrue(self.launcher.confirm_widget.isVisible())
        self.assertFalse(self.logout.isEnabled())

    def test_cancel_returns_the_menu_to_its_own_height(self) -> None:
        self.logout.click()
        self._settle()
        self.launcher.confirm_cancel.click()

        end = time.monotonic() + 0.2
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertGreater(self.launcher.plate.height(), LAUNCHER_HEIGHT)
        self.assertFalse(self.launcher.confirm_widget.isVisible())
        self.assertTrue(self.launcher.growth_widget.isVisible())

        self._settle()

        self.assertEqual(self.launcher.plate.height(), LAUNCHER_HEIGHT)
        self.assertFalse(self.launcher.confirm_widget.isVisible())
        self.assertFalse(self.launcher.growth_widget.isVisible())
        self.assertTrue(self.logout.isEnabled())

    def test_confirming_hands_the_question_to_the_closing_popup(self) -> None:
        self.logout.click()
        self._settle()
        self.launcher.confirm_button.click()
        self.app.processEvents()

        self.assertEqual(self.panel.confirmed, ["logout"])
        self.assertEqual(self.launcher.plate.height(), LAUNCHER_HEIGHT)
        self.assertFalse(self.launcher.confirm_widget.isVisible())


if __name__ == "__main__":
    unittest.main()
