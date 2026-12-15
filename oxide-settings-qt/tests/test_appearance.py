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
        self.patch = mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": self.directory.name}
        )
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.directory.cleanup()

    def test_toggling_a_switch_saves_it_and_reapplies_the_theme(self) -> None:
        from oxide_settings_qt.pages.appearance import AppearancePage

        page = AppearancePage()
        self.assertTrue(page.gtk_row.get_active())
        self.assertTrue(page.qt_row.get_active())
        applied: list[str] = []
        with mock.patch.object(
            self.app, "apply_accent", side_effect=applied.append, create=True
        ):
            page._gtk_toggled(page.gtk_row, False)
            self.assertEqual(oxide.system_theme_targets(), (False, True))
            page._qt_toggled(page.qt_row, False)
            self.assertEqual(oxide.system_theme_targets(), (False, False))
        self.assertEqual(len(applied), 2)
        self.assertTrue(all(value for value in applied))


if __name__ == "__main__":
    unittest.main()
