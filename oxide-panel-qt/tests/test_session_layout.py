"""Every answer on the session plate sits inside the plate."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect, QSize  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt import theme  # noqa: E402
from oxide_panel_qt.session import SessionDialog  # noqa: E402


class Driver:
    def now(self) -> float:
        return 0.0

    def add(self, _callback) -> None:
        pass


class Channel:
    def send(self, _message: str) -> None:
        pass


class Clock:
    def __init__(self) -> None:
        self.time = 1000.0
        self.items: list = []

    def now(self) -> float:
        return self.time

    def add(self, callback) -> None:
        self.items.append(callback)

    def advance(self, seconds: float) -> None:
        self.time += seconds
        for callback in list(self.items):
            if not callback(seconds):
                self.items.remove(callback)


class Panel(QWidget):
    panel_position = "top"

    def __init__(self) -> None:
        super().__init__()
        self.channel = Channel()

    def window_size(self) -> QSize:
        return QSize(1280, 800)

    def bar_rect(self) -> QRect:
        return QRect(0, 0, 1280, 40)

    def update_mask(self) -> None:
        pass

    def tooltips_suppressed(self, _value: bool) -> None:
        pass

    def grab_keyboard(self, _value: bool) -> None:
        pass

    def menus_are_open(self) -> bool:
        return True


class SessionPlate(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(theme.stylesheet(theme.Accent(230, 97, 0)))

    def test_the_answers_do_not_hang_over_the_plate(self) -> None:
        panel = Panel()
        dialog = SessionDialog(panel, Driver())
        dialog.ask("logout")
        self.app.processEvents()
        plate = dialog.plate
        # The fades are nested effects (plate and content); the content has to
        # cover the plate's interior, or fractional display scales offset the
        # answers to the right.
        self.assertEqual(dialog.content_widget.geometry(), plate.contentsRect())
        for button in (dialog.cancel, dialog.confirm):
            right = button.mapTo(plate, QPoint(0, 0)).x() + button.width()
            self.assertLessEqual(
                right,
                plate.width(),
                f"{button.text()!r} ends at {right}, plate is {plate.width()}",
            )
            self.assertGreater(button.width(), 0)
        dialog.hide()

    def test_content_fades_before_the_plate_moves_and_fades_in_after(self) -> None:
        clock = Clock()
        panel = Panel()
        dialog = SessionDialog(panel, clock)
        dialog.show()
        dialog.plate.resize(300, 100)
        dialog._effect.setOpacity(1.0)

        target = QSize(300, 160)
        start_height = dialog.plate.height()
        dialog._transition_to(target)
        self.assertIsNotNone(dialog._content_effect)
        self.assertEqual(dialog.plate.height(), start_height)

        clock.advance(0.2)
        self.assertEqual(dialog._content_effect.opacity(), 0.0)
        self.assertEqual(dialog.plate.height(), start_height)

        clock.advance(0.09)
        self.assertGreater(dialog.plate.height(), start_height)
        self.assertLess(dialog.plate.height(), target.height())
        self.assertEqual(dialog._content_effect.opacity(), 0.0)

        clock.advance(0.4)
        self.assertEqual(dialog.plate.height(), target.height())
        self.assertEqual(dialog._content_effect.opacity(), 0.0)

        clock.advance(0.2)
        self.assertIsNone(dialog._content_effect)
        self.assertIs(dialog.plate.graphicsEffect(), dialog._effect)
        dialog.hide()


class SessionClosing(unittest.TestCase):
    """The stuck-apps flow: nothing shows until quitting stalls."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self, panel, clock=None):
        from oxide_panel_qt.animation import Driver

        return SessionDialog(panel, clock if clock is not None else Driver())

    def test_begin_closing_stays_hidden_and_silent(self) -> None:
        from types import SimpleNamespace

        panel = Panel()
        panel.windows = [SimpleNamespace(app_id="", id=7, title="Editor")]
        dialog = self._dialog(panel)
        dialog.begin_closing("logout")
        self.app.processEvents()
        self.assertEqual(dialog._state, "closing")
        self.assertFalse(dialog.isVisible())
        self.assertTrue(dialog._stuck.isActive())

    def test_stuck_popup_lists_apps_without_logging_out_text(self) -> None:
        from types import SimpleNamespace

        panel = Panel()
        panel.windows = [SimpleNamespace(app_id="", id=7, title="Editor")]
        dialog = self._dialog(panel)
        dialog.begin_closing("logout")
        dialog._show_stuck()
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.confirm.isVisible())
        self.assertEqual(dialog.confirm.text(), "Log out anyway")
        self.assertTrue(dialog.question.isHidden())
        self.assertNotIn("Logging out", dialog.question.text())
        rows = dialog.apps_widget.findChildren(QWidget, "DialogAppRow")
        self.assertEqual(len(rows), 1)
        dialog.hide()

    def test_stuck_does_nothing_once_resolved(self) -> None:
        from types import SimpleNamespace

        panel = Panel()
        panel.windows = [SimpleNamespace(app_id="", id=7, title="Editor")]
        dialog = self._dialog(panel)
        dialog.begin_closing("logout")
        dialog._state = "none"
        dialog._show_stuck()
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())

    def test_cancel_reenables_the_quick_menu(self) -> None:
        from types import SimpleNamespace

        panel = Panel()
        panel.windows = [SimpleNamespace(app_id="", id=7, title="Editor")]
        confirmed: list[bool] = []
        panel.quick = SimpleNamespace(
            _set_confirming=lambda on: confirmed.append(on)
        )
        dialog = self._dialog(panel)
        dialog.begin_closing("logout")
        dialog._show_stuck()
        dialog.cancel_session()
        self.assertEqual(confirmed, [False])


if __name__ == "__main__":
    unittest.main()
