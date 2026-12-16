"""The Date & Time clock shows time only, in the configured format."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "oxide-settings"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_settings import oxide  # noqa: E402
from oxide_settings_qt.pages.datetime import DateTimePage  # noqa: E402


class ClockDisplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-clock-")
        root = Path(self.directory.name)
        env = {"HOME": str(root)}
        for key, sub in (
            ("XDG_CONFIG_HOME", "config"),
            ("XDG_CACHE_HOME", "cache"),
            ("XDG_DATA_HOME", "data"),
            ("XDG_STATE_HOME", "state"),
        ):
            (root / sub).mkdir(parents=True, exist_ok=True)
            env[key] = str(root / sub)
        self.patch = mock.patch.dict(os.environ, env)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.directory.cleanup()

    def test_time_only_with_a_twelve_hour_default(self) -> None:
        page = DateTimePage()
        now = datetime(2026, 12, 7, 16, 5, 9)
        self.assertEqual(page._time_text(now), "4:05 PM")
        row = page._clock_row()
        labels = row.findChildren(type(page._time_label))
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].text(), page._time_text(datetime.now().astimezone()))

    def test_both_settings_change_the_display(self) -> None:
        page = DateTimePage()
        now = datetime(2026, 12, 7, 16, 5, 9)
        oxide.set_clock_format(True, True)
        self.assertEqual(page._time_text(now), "16:05:09")
        oxide.set_clock_format(False, True)
        self.assertEqual(page._time_text(now), "4:05:09 PM")


if __name__ == "__main__":
    unittest.main()
