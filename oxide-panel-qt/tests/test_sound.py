"""The hardware watcher survives a machine without udevadm."""

from __future__ import annotations

import os
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from oxide_panel_qt import sound  # noqa: E402


class WatchHardware(unittest.TestCase):
    def test_missing_udevadm_does_not_kill_the_thread(self) -> None:
        with mock.patch.object(
            sound.subprocess, "Popen", side_effect=OSError("no udevadm")
        ):
            thread = threading.Thread(
                target=sound._watch_hardware, daemon=True
            )
            thread.start()
            # Unguarded, Popen raises and the thread is already dead here.
            # Guarded, it is backed off in time.sleep waiting to retry.
            thread.join(timeout=5)
            self.assertTrue(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
