"""The keyboard grab survives a compositor reconnect.

If the socket drops after "grab 1" was queued but before it arrived, the
compositor never held a grab. The panel must forget the stale flag on
disconnect and re-send whatever the open surfaces want on reconnect.
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_panel_qt.app import PanelWindow  # noqa: E402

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
    _ENV_DIR = tempfile.TemporaryDirectory(prefix="oxide-panel-grab-tests-")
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


def settle(app: QApplication, seconds: float = 0.3) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def cleanup_window(window: PanelWindow, app: QApplication) -> None:
    quick = getattr(window, "quick", None)
    if quick is not None:
        quick._poll.stop()
        quick._hidden_refresh.stop()
        try:
            quick._writer.drain()
        except Exception:  # noqa: BLE001
            pass
        try:
            quick._config_watch.removePaths(
                quick._config_watch.files()
                + quick._config_watch.directories()
            )
        except Exception:  # noqa: BLE001
            pass
    window.close()
    window.deleteLater()
    settle(app, 0.05)


class GrabReconnect(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_disconnect_clears_stale_grab(self) -> None:
        window = PanelWindow()
        window.setGeometry(0, 0, 1280, 800)
        window.show()
        settle(self.app)
        sent: list[str] = []
        window.channel.send = sent.append  # type: ignore[method-assign]
        try:
            window._grab_active = True
            window._disconnected()
            self.assertFalse(window._grab_active)
        finally:
            cleanup_window(window, self.app)

    def test_reconnect_reasserts_the_wanted_grab(self) -> None:
        window = PanelWindow()
        window.setGeometry(0, 0, 1280, 800)
        window.show()
        settle(self.app)
        sent: list[str] = []
        window.channel.send = sent.append  # type: ignore[method-assign]
        window.channel.is_connected = lambda: True  # type: ignore[method-assign]
        try:
            window.launcher.show()
            self.assertTrue(window.launcher.isVisible())
            window._connected()
            self.assertIn("grab\t1", sent)
            self.assertTrue(window._grab_active)
            sent.clear()
            window._disconnected()
            self.assertFalse(window._grab_active)
            # The launcher is still up, so the reconnect re-sends grab 1.
            window._connected()
            self.assertIn("grab\t1", sent)
            sent.clear()
            window.launcher.hide()
            window._connected()
            self.assertIn("grab\t0", sent)
            self.assertNotIn("grab\t1", sent)
            self.assertFalse(window._grab_active)
        finally:
            cleanup_window(window, self.app)


if __name__ == "__main__":
    unittest.main()
