"""The keyboard grab survives a compositor reconnect.

If the socket drops after "grab 1" was queued but before it arrived, the
compositor never held a grab. The panel must forget the stale flag on
disconnect and re-send whatever the open surfaces want on reconnect.
"""

from __future__ import annotations

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_panel_qt.app import PanelWindow  # noqa: E402


def settle(app: QApplication, seconds: float = 0.3) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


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
            window.close()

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
            window.close()


if __name__ == "__main__":
    unittest.main()
