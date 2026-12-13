"""The lock plate: its formatting, its fade painting, and its answers."""

from __future__ import annotations

import ctypes
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "oxide-settings"))

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_lock_qt import app as lock  # noqa: E402
from oxide_lock_qt import pam  # noqa: E402


class FakeAuthenticator:
    def __init__(self, ok: bool, detail: str = "") -> None:
        self.ok = ok
        self.detail = detail
        self.passwords: list[str] = []

    def authenticate(self, password: str) -> tuple[bool, str]:
        self.passwords.append(password)
        return self.ok, self.detail


class ClockFormat(unittest.TestCase):
    def test_the_time_follows_the_desktop_settings(self) -> None:
        from oxide_settings import oxide

        now = datetime(2026, 12, 7, 16, 5, 9)
        for use_24h, seconds, expected in (
            (False, False, "4:05 PM"),
            (False, True, "4:05:09 PM"),
            (True, False, "16:05"),
            (True, True, "16:05:09"),
        ):
            with mock.patch.object(
                oxide, "clock_format", return_value=(use_24h, seconds)
            ):
                self.assertEqual(lock.clock_text(now), expected)

    def test_a_missing_settings_package_keeps_a_working_clock(self) -> None:
        now = datetime(2026, 12, 7, 9, 5, 0)
        with mock.patch.dict(sys.modules, {"oxide_settings": None}):
            self.assertEqual(lock.clock_text(now), "9:05 AM")


class Plate(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def window(self, auth: FakeAuthenticator | None = None) -> lock.LockWindow:
        return lock.LockWindow(auth or FakeAuthenticator(True))

    def test_the_arrival_is_black_first_then_the_plate(self) -> None:
        window = self.window()
        window.begin()
        try:
            # The clock starts on the first painted frame, not at begin().
            window._start_arrival()
            self.assertEqual(window._backdrop_animation.duration(), lock.FADE_TO_BLACK_MS)
            self.assertEqual(window._effect.opacity(), 0.0)
            window._reveal()
            self.assertEqual(window._content_animation.duration(), lock.FADE_IN_MS)
        finally:
            window._backdrop_animation.stop()
            window._content_animation.stop()
            window._unlocked = True
            window.close()

    def test_the_plate_fills_the_window(self) -> None:
        window = self.window()
        window.resize(800, 480)
        window.show()
        window._place_content()
        self.assertEqual(window.content.size(), window.size())

    def test_a_restart_starts_from_black(self) -> None:
        window = self.window()
        window.begin(from_black=True)
        self.assertEqual(window._backdrop, 1.0)
        self.assertEqual(window._content_animation.duration(), lock.FADE_IN_MS)
        window._content_animation.stop()
        window._unlocked = True
        window.close()

    def test_the_backdrop_paints_at_its_fade_value(self) -> None:
        window = self.window()
        image = QImage(40, 40, QImage.Format.Format_ARGB32)
        image.fill(0)
        window.resize(40, 40)
        window._set_backdrop(0.5)
        window.render(image)
        colour = image.pixelColor(20, 20)
        self.assertEqual((colour.red(), colour.green(), colour.blue()), (0, 0, 0))
        self.assertAlmostEqual(colour.alpha(), 128, delta=2)

    def test_a_wrong_password_keeps_the_plate_up(self) -> None:
        auth = FakeAuthenticator(False, "Incorrect password.")
        window = self.window(auth)
        window._answered(False, "Incorrect password.")
        self.assertTrue(window.entry.isEnabled())
        self.assertTrue(window.button.isEnabled())
        self.assertEqual(window.message.text(), "Incorrect password.")
        self.assertFalse(window._unlocked)

    def test_the_right_password_ends_the_lock(self) -> None:
        window = self.window()
        with mock.patch.object(window, "_finish") as finish:
            window._answered(True, "")
        finish.assert_called_once()
        self.assertTrue(window._unlocked)

    def test_submit_checks_the_password_without_showing_it(self) -> None:
        import time

        auth = FakeAuthenticator(False, "Incorrect password.")
        window = self.window(auth)
        window.entry.setText("hunter2")
        window.submit()
        end = time.monotonic() + 1.0
        while not auth.passwords and time.monotonic() < end:
            self.qapp.processEvents()
            time.sleep(0.01)
        self.assertEqual(auth.passwords, ["hunter2"])
        self.assertEqual(window.entry.text(), "")

    def test_an_empty_password_is_not_checked(self) -> None:
        auth = FakeAuthenticator(True)
        window = self.window(auth)
        window.entry.setText("")
        window.submit()
        self.assertEqual(auth.passwords, [])

    def test_the_lock_cannot_be_closed_until_it_is_unlocked(self) -> None:
        window = self.window()
        window.show()
        window.close()
        self.assertTrue(window.isVisible())
        window._unlocked = True
        window.close()
        self.assertFalse(window.isVisible())


class PamConversation(unittest.TestCase):
    def test_prompts_are_answered_and_notices_collected(self) -> None:
        notes: list[str] = []
        conversation = pam._conversation("hunter2", "mej", notes)
        prompt = pam.PamMessage(pam.PAM_PROMPT_ECHO_OFF, b"Password:")
        notice = pam.PamMessage(pam.PAM_TEXT_INFO, b"Account expires soon")
        array = (ctypes.POINTER(pam.PamMessage) * 2)(
            ctypes.pointer(prompt), ctypes.pointer(notice)
        )
        message_pointers = ctypes.cast(
            array, ctypes.POINTER(ctypes.POINTER(pam.PamMessage))
        )
        responses = ctypes.POINTER(pam.PamResponse)()
        status = conversation(2, message_pointers, ctypes.pointer(responses), None)
        self.assertEqual(status, pam.PAM_SUCCESS)
        self.assertEqual(ctypes.string_at(responses[0].resp), b"hunter2")
        self.assertIsNone(responses[1].resp)
        self.assertEqual(notes, ["Account expires soon"])
        # PAM owns this memory in real use; the test hands it back.
        pam._libc.free(responses[0].resp)
        pam._libc.free(ctypes.cast(responses, ctypes.c_void_p))

    def test_an_empty_password_is_refused_before_pam(self) -> None:
        ok, message = pam.Authenticator().authenticate("")
        self.assertFalse(ok)
        self.assertEqual(message, "Enter your password.")


if __name__ == "__main__":
    unittest.main()
