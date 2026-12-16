"""Configurable quick-setting tiles: ordering, live reload, and new controls."""

from __future__ import annotations

import os
import sys
import tempfile
import time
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
    _ENV_DIR = tempfile.TemporaryDirectory(prefix="oxide-tile-tests-env-")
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


class Channel:
    def send(self, _message: str) -> None:
        pass


class Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.panel_position = "top"
        self.channel = Channel()
        self.resized = 0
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


def base_state() -> dict:
    return {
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
        "wwan_available": False,
        "wwan_enabled": False,
        "stay_awake": False,
    }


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
            except Exception:  # noqa: BLE001 - the temporary dir may be gone
                pass
            quick.hide()
        # Let the writer/pump deliver callbacks while the temporary XDG tree
        # is still in place.
        self.settle(0.1)
        self.app.processEvents()
        self.patch.stop()
        self.directory.cleanup()

    def settle(self, seconds: float = 0.08) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def quick(self, panel: Panel | None = None) -> QuickSettings:
        owner = panel or Panel()
        quick = QuickSettings(owner, Driver(owner))
        quick.setGeometry(0, 0, 1280, 800)
        quick.hide()
        self.widgets.append(quick)
        return quick

    def test_opening_shows_the_plate_immediately_while_it_slides(self) -> None:
        quick_settings.set_tiles(["wifi"])
        quick = self.quick()
        quick._last_state = base_state()
        quick.open_at()
        self.assertEqual(quick._effect.opacity(), 1.0)
        self.assertEqual(quick._slide, -20)
        quick.dismissed()

    def test_the_closed_menu_refreshes_its_cache(self) -> None:
        quick = self.quick()
        calls: list[int] = []
        quick._prefetch_state = lambda: calls.append(1)  # type: ignore[method-assign]
        quick.warm_cache()
        self.assertEqual(calls, [1])
        quick.show()
        quick.warm_cache()
        self.assertEqual(calls, [1])
        quick.hide()

    def test_the_grid_follows_the_saved_order_and_checkability(self) -> None:
        quick_settings.set_tiles(["wifi", "dnd", "touchpad", "stay-awake"])
        quick = self.quick()
        self.assertEqual(
            list(quick._tiles), ["wifi", "dnd", "touchpad", "stay-awake"]
        )
        self.assertEqual(len(quick._tile_rows), 2)
        self.assertTrue(quick._tiles["wifi"].body.isCheckable())
        self.assertTrue(quick._tiles["dnd"].body.isCheckable())
        self.assertTrue(quick._tiles["stay-awake"].body.isCheckable())
        # Wi-Fi has its detail page; the others are self-contained.
        self.assertIn("wifi", quick._arrows)
        self.assertNotIn("dnd", quick._arrows)

    def test_changing_the_config_rebuilds_the_grid_live(self) -> None:
        quick_settings.set_tiles(["wifi", "bluetooth"])
        quick = self.quick()
        self.assertEqual(list(quick._tiles), ["wifi", "bluetooth"])
        quick_settings.set_tiles(["wwan", "touchpad", "stay-awake"])
        quick._quick_config_changed(str(quick_settings.config_path().parent))
        self.assertEqual(
            list(quick._tiles), ["wwan", "touchpad", "stay-awake"]
        )
        self.assertEqual(len(quick._tile_rows), 2)
        self.assertTrue(quick._tiles["stay-awake"].body.isCheckable())
        self.assertNotIn("wifi", quick._tiles)

    def test_dnd_and_stay_awake_actions_work_from_tiles(self) -> None:
        quick_settings.set_tiles(["dnd", "stay-awake"])
        quick = self.quick()
        quick._apply_state("main", base_state(), snap_sizes=False)
        quick._tiles["dnd"].body.click()
        self.assertTrue(quick_settings.do_not_disturb())
        self.assertEqual(quick._tiles["dnd"].subtitle_label.text(), "On")
        quick._tiles["dnd"].body.click()
        self.assertFalse(quick_settings.do_not_disturb())

        calls: list[tuple] = []
        with mock.patch(
            "oxide_settings.power.inhibit_idle",
            side_effect=lambda: calls.append(("inhibit", 7)) or 7,
        ), mock.patch(
            "oxide_settings.power.release_idle",
            side_effect=lambda cookie: calls.append(("release", cookie)),
        ):
            quick._tiles["stay-awake"].body.click()
            quick._writer.drain()
            self.settle()
            self.assertTrue(quick_settings.stay_awake())
            self.assertEqual(quick._stay_awake_cookie, 7)
            self.assertEqual(quick._tiles["stay-awake"].subtitle_label.text(), "On")
            quick._tiles["stay-awake"].body.click()
            quick._writer.drain()
            self.settle()
            self.assertFalse(quick_settings.stay_awake())
            self.assertIsNone(quick._stay_awake_cookie)
        self.assertEqual(calls, [("inhibit", 7), ("release", 7)])

    def test_power_mode_tile_cycles_profiles(self) -> None:
        quick_settings.set_tiles(["power"])
        quick = self.quick()
        profiles = [
            SimpleNamespace(name="power-saver"),
            SimpleNamespace(name="balanced"),
            SimpleNamespace(name="performance"),
        ]
        applied: list[str] = []
        with mock.patch(
            "oxide_settings.power.profiles", return_value=(profiles, "balanced")
        ), mock.patch(
            "oxide_settings.power.set_profile", side_effect=applied.append
        ):
            quick._cycle_profile()
            quick._writer.drain()
        self.assertEqual(applied, ["performance"])

    def test_the_microphone_gets_its_own_slider_row_under_volume(self) -> None:
        quick = self.quick()
        self.assertTrue(quick.mic_row.isHidden())
        output = SimpleNamespace(
            name="out", description="Speakers", volume=60, muted=False
        )
        mic = SimpleNamespace(
            name="in", description="Built-in Mic", volume=40, muted=False
        )
        snapshot = SimpleNamespace(
            outputs=[output],
            inputs=[mic],
            default_output="out",
            default_input="in",
        )
        state = base_state()
        state.update(sound_available=True, snapshot=snapshot)
        quick._last_state = state
        quick._apply_state("main", state, snap_sizes=True)
        self.assertFalse(quick.mic_row.isHidden())
        self.assertEqual(quick.mic.value(), 40)
        self.assertEqual(quick._input.value(), 40)
        # It is a split slider row whose arrow opens the Sound page.
        from PySide6.QtWidgets import QPushButton, QSlider

        self.assertIsInstance(
            quick.mic_row.findChild(QSlider, "QuickSlider") or quick.mic, QSlider
        )
        arrow = quick.mic_row.findChild(QPushButton, "QuickSliderArrow")
        self.assertIsNotNone(arrow)
        self.assertEqual(arrow.toolTip(), "Sound")

        calls: list[tuple] = []
        with mock.patch(
            "oxide_settings.sound.set_volume",
            side_effect=lambda *args: calls.append(args),
        ):
            quick.mic.setValue(55)
            quick._writer.drain()
        self.assertEqual(quick._input.value(), 55)
        self.assertEqual(calls[-1], ("source", "in", 55))

    def test_new_hardware_tiles_hide_when_their_hardware_is_missing(self) -> None:
        quick_settings.set_tiles(["wwan", "touchpad", "dnd", "stay-awake"])
        quick = self.quick()
        state = base_state()
        quick._last_state = state
        quick._apply_state("main", state, snap_sizes=True)
        self.app.processEvents()
        for key in ("wwan", "touchpad"):
            self.assertTrue(quick._tiles[key].isHidden(), key)
        self.assertFalse(quick._tiles["dnd"].isHidden())
        self.assertFalse(quick._tiles["stay-awake"].isHidden())
        self.assertTrue(quick.mic_row.isHidden())
        self.assertEqual(
            quick.viewport.height(),
            quick._main_height(False, False, 1, False),
        )

    def test_new_tile_states_are_painted_from_the_state(self) -> None:
        quick_settings.set_tiles(["wwan", "touchpad", "dnd", "stay-awake"])
        quick = self.quick()
        state = base_state()
        state.update(
            wwan_available=True,
            wwan_enabled=True,
            touchpad_available=True,
            touchpad_tap=False,
            dnd=True,
            stay_awake=True,
        )
        quick._last_state = state
        quick._apply_state("main", state, snap_sizes=True)
        self.assertTrue(quick._tiles["wwan"].body.isChecked())
        self.assertEqual(quick._tiles["wwan"].title_label.text(), "Cellular Data")
        self.assertEqual(quick._tiles["wwan"].subtitle_label.text(), "On")
        self.assertFalse(quick._tiles["touchpad"].body.isChecked())
        self.assertEqual(quick._tiles["touchpad"].subtitle_label.text(), "Tap off")
        self.assertTrue(quick._tiles["dnd"].body.isChecked())
        self.assertTrue(quick._tiles["stay-awake"].body.isChecked())
        self.assertEqual(quick._tiles["stay-awake"].subtitle_label.text(), "On")


if __name__ == "__main__":
    unittest.main()
