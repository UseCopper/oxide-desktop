"""The background writer coalesces rapid submits and stays ordered."""

from __future__ import annotations

import os
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_panel_qt.tasks import CoalescingWriter  # noqa: E402


class CoalescingWriterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_rapid_submits_collapse_to_the_latest(self) -> None:
        applied: list[int] = []
        started = threading.Event()
        release = threading.Event()
        writer = CoalescingWriter()
        # Occupy the worker so the three submits below pile up behind it.
        writer.submit("blocker", lambda: (started.set(), release.wait(5)))
        self.assertTrue(started.wait(5))
        for value in (20, 30, 40):
            writer.submit("volume", lambda value=value: applied.append(value))
        release.set()
        writer.drain()
        self.assertEqual(applied, [40])

    def test_serial_order_across_keys(self) -> None:
        applied: list[str] = []
        started = threading.Event()
        release = threading.Event()
        writer = CoalescingWriter()
        writer.submit("blocker", lambda: (started.set(), release.wait(5)))
        self.assertTrue(started.wait(5))
        writer.submit("a", lambda: applied.append("a"), coalesce=False)
        writer.submit("b", lambda: applied.append("b"), coalesce=False)
        release.set()
        writer.drain()
        self.assertEqual(applied, ["a", "b"])


if __name__ == "__main__":
    unittest.main()
