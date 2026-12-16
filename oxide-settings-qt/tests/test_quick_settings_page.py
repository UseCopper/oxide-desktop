"""The Quick Settings page: add, remove and arrange panel tiles."""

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

from oxide_settings import quick  # noqa: E402


def titles(group) -> list[str]:
    from oxide_settings_qt import widgets

    result: list[str] = []
    for index in range(group.rows.count()):
        item = group.rows.itemAt(index)
        widget = item.widget()
        if isinstance(widget, widgets.Row):
            result.append(widget.title_label.text())
    return result


class QuickSettingsPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-quick-page-")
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

    def test_the_page_lists_shown_and_available_tiles(self) -> None:
        from oxide_settings_qt.pages.quick import QuickSettingsPage

        page = QuickSettingsPage()
        self.assertEqual(
            titles(page.active_group),
            ["Wi-Fi", "Bluetooth", "Power Mode", "Night Light", "Airplane Mode"],
        )
        available = titles(page.available_group)
        self.assertIn("Do Not Disturb", available)
        self.assertIn("Touchpad", available)
        self.assertIn("Cellular Data", available)
        self.assertIn("Stay Awake", available)
        # No duplicates of the top strip or upper-menu controls.
        for duplicate in (
            "Audio Output", "Microphone", "Mute", "Battery", "Battery Saver",
            "Lock", "Settings", "Log Out", "Shut Down",
        ):
            self.assertNotIn(duplicate, available)

    def test_adding_a_tile_saves_it_and_moves_it_between_groups(self) -> None:
        from oxide_settings_qt.pages.quick import QuickSettingsPage

        page = QuickSettingsPage()
        page._add("dnd")
        self.assertEqual(quick.tiles()[-1], "dnd")
        self.assertIn("Do Not Disturb", titles(page.active_group))
        self.assertNotIn("Do Not Disturb", titles(page.available_group))

    def test_removing_a_tile_saves_it_and_returns_it_available(self) -> None:
        from oxide_settings_qt.pages.quick import QuickSettingsPage

        page = QuickSettingsPage()
        page._remove("wifi")
        self.assertNotIn("wifi", quick.tiles())
        self.assertNotIn("Wi-Fi", titles(page.active_group))
        self.assertIn("Wi-Fi", titles(page.available_group))

    def test_arranging_moves_neighbours_and_stops_at_the_ends(self) -> None:
        from oxide_settings_qt.pages.quick import QuickSettingsPage

        page = QuickSettingsPage()
        page._move("night", -1)
        self.assertEqual(
            quick.tiles(),
            ["wifi", "bluetooth", "night", "power", "airplane"],
        )
        page._move("wifi", -1)
        self.assertEqual(quick.tiles()[0], "wifi")
        page._move("airplane", 1)
        self.assertEqual(quick.tiles()[-1], "airplane")

    def test_reset_returns_the_default_tiles(self) -> None:
        from oxide_settings_qt.pages.quick import QuickSettingsPage

        page = QuickSettingsPage()
        page._remove("wifi")
        page._add("wwan")
        page._reset()
        self.assertEqual(quick.tiles(), quick.default_tiles())
        self.assertEqual(
            titles(page.active_group),
            ["Wi-Fi", "Bluetooth", "Power Mode", "Night Light", "Airplane Mode"],
        )

    def test_empty_active_list_has_a_clear_empty_state(self) -> None:
        from oxide_settings_qt.pages.quick import QuickSettingsPage

        quick.set_tiles([])
        page = QuickSettingsPage()
        self.assertEqual(titles(page.active_group), [])
        self.assertEqual(len(titles(page.available_group)), len(quick.TILES))


if __name__ == "__main__":
    unittest.main()
