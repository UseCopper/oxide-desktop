"""The lock plate: its formatting, its fade painting, and its answers."""

from __future__ import annotations

import ctypes
import gc
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "oxide-settings"))

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication, QBoxLayout  # noqa: E402

from oxide_lock_qt import app as lock  # noqa: E402
from oxide_lock_qt import pam  # noqa: E402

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
    _ENV_DIR = tempfile.TemporaryDirectory(prefix="oxide-lock-tests-")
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
    # Finish collecting Python widget wrappers before PySide walks its list.
    gc.collect()
    app = QApplication.instance()
    if app is not None:
        for widget in list(QApplication.allWidgets()):
            timer = getattr(widget, "_clock_timer", None)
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


class Stages(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def window(self) -> lock.LockWindow:
        return LockWindowForTest()

    def test_the_board_shows_the_date_time_and_account_together(self) -> None:
        from datetime import datetime

        window = self.window()
        now = datetime(2026, 12, 13, 14, 13)
        self.assertEqual(lock.date_text(now), "Sunday, December 13")
        self.assertEqual(window.date_label.text(), lock.date_text(datetime.now()))
        self.assertTrue(window.time_label.text())
        self.assertEqual(window.user_label.text(), window._user())

    def test_the_halves_stack_when_the_plate_is_narrow(self) -> None:
        window = self.window()
        window._plate_geometry = lambda: QRect(0, 0, 1400, 800)
        window._apply_direction()
        self.assertEqual(
            window.board_layout.direction(), QBoxLayout.Direction.LeftToRight
        )
        window._plate_geometry = lambda: QRect(0, 0, 600, 800)
        window._apply_direction()
        self.assertEqual(
            window.board_layout.direction(), QBoxLayout.Direction.TopToBottom
        )

    def test_a_display_change_relays_out_the_plate(self) -> None:
        window = self.window()
        window._plate_geometry = lambda: QRect(0, 0, 1200, 700)
        window._screens_changed()
        self.assertEqual(window.board.geometry(), QRect(0, 0, 1200, 700))

    def test_the_account_screen_shows_the_user_and_the_password(self) -> None:
        window = self.window()
        self.assertEqual(window.user_label.text(), window._user())
        self.assertTrue(window.entry.placeholderText())
        self.assertEqual(window.button.toolTip(), "Unlock")

    def test_leaving_takes_the_same_half_second_as_arriving(self) -> None:
        window = self.window()
        window._unlocked = True
        window._finish()
        self.assertEqual(window._content_animation.duration(), lock.FADE_OUT_MS)
        self.assertEqual(lock.FADE_OUT_MS, lock.FADE_IN_MS)
        self.assertEqual(lock.FADE_OUT_MS, lock.FADE_TO_BLACK_MS)

    def test_a_blurred_wallpaper_is_fitted_to_the_size(self) -> None:
        from PySide6.QtCore import QRect

        settings = lock.wallpaper_settings()
        if settings is None:
            self.skipTest("no wallpaper configured")
        path, mode = settings
        pixmap = lock.blurred_wallpaper(path, [QRect(0, 0, 320, 200)], mode)
        self.assertIsNotNone(pixmap)
        self.assertEqual(pixmap.size().width(), 320)
        self.assertEqual(pixmap.size().height(), 200)

    def test_the_fits_match_the_compositors_arithmetic(self) -> None:
        # The same numbers src/background.rs asserts: a square picture on a
        # wide output is cropped to the middle band, not squeezed.
        source, drawn = lock.wallpaper_placement((1000, 1000), (800, 400), "fill")
        self.assertEqual(drawn, (800, 400))
        self.assertEqual((source.width(), source.height()), (1000.0, 500.0))
        self.assertEqual((source.x(), source.y()), (0.0, 250.0))

        # Fit letterboxes, keeping the whole picture.
        source, drawn = lock.wallpaper_placement((1000, 1000), (800, 400), "fit")
        self.assertEqual((source.width(), source.height()), (1000.0, 1000.0))
        self.assertEqual(drawn, (400, 400))

        # Stretch fills the output with the whole picture.
        source, drawn = lock.wallpaper_placement((1000, 1000), (800, 400), "stretch")
        self.assertEqual((source.width(), source.height()), (1000.0, 1000.0))
        self.assertEqual(drawn, (800, 400))

        # Center never enlarges and crops what does not fit.
        source, drawn = lock.wallpaper_placement((1000, 1000), (800, 400), "center")
        self.assertEqual(drawn, (800, 400))
        self.assertEqual((source.x(), source.y()), (100.0, 300.0))

    def test_every_output_gets_its_own_fit(self) -> None:
        from PySide6.QtCore import QRect

        if lock.wallpaper_settings() is None:
            self.skipTest("no wallpaper configured")
        path, mode = lock.wallpaper_settings()
        rects = [QRect(0, 0, 320, 200), QRect(320, 0, 320, 200)]
        pixmap = lock.blurred_wallpaper(path, rects, mode)
        self.assertEqual(pixmap.size().width(), 640)


def LockWindowForTest() -> lock.LockWindow:
    return lock.LockWindow(
        authenticator=FakeAuthenticator(True),
        screens=QApplication.screens(),
    )


class Plate(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def window(self, auth: FakeAuthenticator | None = None) -> lock.LockWindow:
        return lock.LockWindow(auth or FakeAuthenticator(True))

    def test_the_plate_fades_in_after_the_compositor_goes_black(self) -> None:
        window = self.window()
        window.begin()
        try:
            # The black is the compositor's; the plate waits for it.
            self.assertEqual(window._effect.opacity(), 0.0)
            self.assertIsNone(window._content_animation)
            window._reveal()
            self.assertEqual(window._content_animation.duration(), lock.FADE_IN_MS)
        finally:
            window._content_animation.stop()
            window._unlocked = True
            window.close()

    def test_a_restart_skips_the_wait(self) -> None:
        window = self.window()
        window.begin(from_black=True)
        self.assertEqual(window._content_animation.duration(), lock.FADE_IN_MS)
        window._content_animation.stop()
        window._unlocked = True
        window.close()

    def test_the_window_paints_a_black_surface_of_its_own(self) -> None:
        # The compositor draws the visible black, but the surface must not be
        # empty: an empty surface can end up with no input region, and a lock
        # you can click through is not a lock.
        window = self.window()
        image = QImage(40, 40, QImage.Format.Format_ARGB32)
        image.fill(0)
        window.resize(40, 40)
        window.render(image)
        colour = image.pixelColor(20, 20)
        self.assertEqual((colour.red(), colour.green(), colour.blue()), (0, 0, 0))
        self.assertGreaterEqual(colour.alpha(), 1)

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
