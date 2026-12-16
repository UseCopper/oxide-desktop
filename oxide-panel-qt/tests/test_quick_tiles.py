"""Configurable quick-setting tiles: ordering, live reload, and new controls."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for package in ("oxide-panel-qt", "oxide-settings"):
    path = str(ROOT / package)
    if path not in sys.path:
        sys.path.insert(0, path)

from PySide6.QtCore import QRect, QSize  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_settings import quick as quick_settings  # noqa: E402
from oxide_panel_qt.animation import Driver  # noqa: E402
from oxide_panel_qt.quick import QuickSettings  # noqa: E402


class Channel:
    def send(self, _message: str) -> None:
        pass


class Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.panel_position = "top"
        self.channel = Channel()
        self.resized = 0
        self.locked = 0
        self.resize(1280, 800)

    def bar_rect(self) -> QRect:
        return QRect(0, 0, 1280, 40)

    def window_size(self) -> QSize:
        return QSize(1280, 800)

    def update_mask(self) -> None:
        self.resized += 1

    def tooltips_suppressed(self, _value: bool) -> None:
        pass

    def grab_keyboard(self, _value: bool) -> None:
        pass

    def begin_lock(self) -> None:
        self.locked += 1


class ConfiguredTiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-panel-tiles-")
        self.patch = mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": self.directory.name}
        )
        self.patch.start()
        self.widgets: list[QuickSettings] = []

    def tearDown(self) -> None:
        for quick in self.widgets:
            quick._poll.stop()
            try:
                quick._config_watch.removePaths(
                    quick._config_watch.files()
                    + quick._config_watch.directories()
                )
            except Exception:  # noqa: BLE001 - the temporary dir may be gone
                pass
            quick.deleteLater()
        self.app.processEvents()
        self.patch.stop()
        self.directory.cleanup()

    def quick(self, panel: Panel | None = None) -> QuickSettings:
        quick = QuickSettings(panel or Panel(), Driver(panel or Panel()))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        self.widgets.append(quick)
        return quick

    def test_the_grid_follows_the_saved_order_and_checkability(self) -> None:
        quick_settings.set_tiles(["wifi", "mute", "dnd", "lock"])
        quick = self.quick()
        self.assertEqual(list(quick._tiles), ["wifi", "mute", "dnd", "lock"])
        self.assertEqual(len(quick._tile_rows), 2)
        self.assertTrue(quick._tiles["wifi"].body.isCheckable())
        self.assertTrue(quick._tiles["mute"].body.isCheckable())
        self.assertFalse(quick._tiles["lock"].body.isCheckable())
        # Wi-Fi and Mute have their detail pages; Do Not Disturb and Lock do not.
        self.assertIn("wifi", quick._arrows)
        self.assertIn("mute", quick._arrows)
        self.assertNotIn("dnd", quick._arrows)
        self.assertNotIn("lock", quick._arrows)

    def test_changing_the_config_rebuilds_the_grid_live(self) -> None:
        quick_settings.set_tiles(["wifi", "bluetooth"])
        quick = self.quick()
        self.assertEqual(list(quick._tiles), ["wifi", "bluetooth"])
        quick_settings.set_tiles(["battery", "settings", "shutdown"])
        quick._quick_config_changed(str(quick_settings.config_path().parent))
        self.assertEqual(list(quick._tiles), ["battery", "settings", "shutdown"])
        self.assertEqual(len(quick._tile_rows), 2)
        self.assertFalse(quick._tiles["battery"].body.isCheckable())
        self.assertFalse(quick._tiles["shutdown"].body.isCheckable())
        self.assertNotIn("wifi", quick._tiles)

    def test_new_actions_work_from_a_tile(self) -> None:
        panel = Panel()
        quick_settings.set_tiles(["dnd", "lock"])
        quick = self.quick(panel)
        quick._apply_state(
            "main",
            {
                "wifi_available": False,
                "bt_available": False,
                "power_available": False,
                "sound_available": False,
                "airplane": None,
                "wifi_enabled": False,
                "wifi_active": "",
                "wifi_strength": 0,
                "wifi_networks": [],
                "bt_powered": False,
                "bt_connected": "",
                "bt_devices": [],
                "power_active": None,
                "snapshot": None,
                "brightness": None,
                "battery_pct": None,
                "dnd": False,
                "touchpad_available": False,
                "touchpad_tap": True,
            },
            snap_sizes=False,
        )
        quick._tiles["dnd"].body.click()
        self.assertTrue(quick_settings.do_not_disturb())
        self.assertEqual(quick._tiles["dnd"].subtitle_label.text(), "On")
        quick._tiles["dnd"].body.click()
        self.assertFalse(quick_settings.do_not_disturb())
        quick._tiles["lock"].body.click()
        self.assertEqual(panel.locked, 1)

    def test_new_hardware_tiles_hide_when_their_hardware_is_missing(self) -> None:
        quick_settings.set_tiles(
            ["mute", "battery", "dnd", "touchpad", "saver", "settings"]
        )
        quick = self.quick()
        state = {
            "wifi_available": False,
            "bt_available": False,
            "power_available": False,
            "sound_available": False,
            "airplane": None,
            "wifi_enabled": False,
            "wifi_active": "",
            "wifi_strength": 0,
            "wifi_networks": [],
            "bt_powered": False,
            "bt_connected": "",
            "bt_devices": [],
            "power_active": None,
            "snapshot": None,
            "brightness": None,
            "battery_pct": None,
            "dnd": False,
            "touchpad_available": False,
            "touchpad_tap": True,
        }
        quick._last_state = state
        quick._apply_state("main", state, snap_sizes=True)
        self.app.processEvents()
        for key in ("mute", "battery", "touchpad", "saver"):
            self.assertTrue(quick._tiles[key].isHidden(), key)
        self.assertFalse(quick._tiles["dnd"].isHidden())
        self.assertFalse(quick._tiles["settings"].isHidden())
        # The visible tiles sit in two different pairs; the empty first row
        # and empty slate rows collapse.
        self.assertEqual(quick.viewport.height(), quick._main_height(False, False, 2))

    def test_new_tile_states_are_painted_from_the_state(self) -> None:
        quick_settings.set_tiles(["mute", "battery", "saver", "touchpad"])
        quick = self.quick()
        device = SimpleNamespace(name="speakers", volume=35, muted=True)
        snapshot = SimpleNamespace(
            outputs=[device],
            inputs=[],
            default_output="speakers",
            default_input=None,
        )
        state = {
            "wifi_available": False,
            "bt_available": False,
            "power_available": True,
            "sound_available": True,
            "airplane": None,
            "wifi_enabled": False,
            "wifi_active": "",
            "wifi_strength": 0,
            "wifi_networks": [],
            "bt_powered": False,
            "bt_connected": "",
            "bt_devices": [],
            "power_active": "power-saver",
            "snapshot": snapshot,
            "brightness": None,
            "battery_pct": 82,
            "battery_state": "Charging",
            "dnd": False,
            "touchpad_available": True,
            "touchpad_tap": False,
        }
        quick._last_state = state
        quick._apply_state("main", state, snap_sizes=True)
        self.assertTrue(quick._tiles["mute"].body.isChecked())
        self.assertEqual(quick._tiles["mute"].subtitle_label.text(), "Muted")
        self.assertEqual(quick._tiles["battery"].subtitle_label.text(), "82% · Charging")
        self.assertTrue(quick._tiles["saver"].body.isChecked())
        self.assertEqual(quick._tiles["saver"].subtitle_label.text(), "On")
        self.assertFalse(quick._tiles["touchpad"].body.isChecked())
        self.assertEqual(quick._tiles["touchpad"].subtitle_label.text(), "Tap off")


if __name__ == "__main__":
    unittest.main()
