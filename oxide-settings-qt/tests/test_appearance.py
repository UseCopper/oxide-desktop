"""The Appearance page's theme switches: saved and applied at once."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "oxide-settings"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_settings import oxide  # noqa: E402


class ThemeSwitches(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-appearance-")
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

    def test_the_qt_switch_saves_it_and_reapplies_the_theme(self) -> None:
        from oxide_settings_qt.pages.appearance import AppearancePage

        page = AppearancePage()
        self.assertFalse(hasattr(page, "gtk_row"))
        self.assertTrue(page.qt_row.get_active())
        applied: list[str] = []
        with mock.patch.object(
            self.app, "apply_accent", side_effect=applied.append, create=True
        ):
            page._qt_toggled(page.qt_row, False)
            self.assertFalse(oxide.match_other_qt_apps())
            page._qt_toggled(page.qt_row, True)
            self.assertTrue(oxide.match_other_qt_apps())
        self.assertEqual(len(applied), 2)
        self.assertTrue(all(value for value in applied))


if __name__ == "__main__":
    unittest.main()
