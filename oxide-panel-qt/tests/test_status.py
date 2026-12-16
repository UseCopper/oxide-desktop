"""The bar's live status: collection, application, and the always-on monitor."""

from __future__ import annotations

import os
import sys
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

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from oxide_panel_qt import images  # noqa: E402
from oxide_panel_qt.app import debug  # noqa: E402
from oxide_panel_qt.bar import Bar  # noqa: E402
from oxide_panel_qt.status import (  # noqa: E402
    StatusMonitor,
    build_bar_status,
    collect_bar_status,
)


def immediate_runner(work, done=None, failed=None) -> None:
    try:
        value = work()
    except Exception as error:  # noqa: BLE001 - mirrors tasks.run_async
        if failed is not None:
            failed(error)
    else:
        if done is not None:
            done(value)


class FakeBar:
    def __init__(self) -> None:
        self.states: list[dict] = []

    def apply_status(self, state: dict) -> None:
        self.states.append(state)


class StateTests(unittest.TestCase):
    def test_build_status_names_the_glyphs_and_hardware_presence(self) -> None:
        state = build_bar_status(
            (True, True, "Home Net", 52),
            (True, False, 20),
            True,
        )
        self.assertTrue(state["wifi_available"])
        self.assertEqual(state["wifi_icon"], "wifi-2.svg")
        self.assertTrue(state["sound_available"])
        self.assertEqual(state["volume_icon"], "volume-1.svg")
        self.assertTrue(state["battery_present"])

        muted = build_bar_status((True, True, "Home", 90), (True, True, 90), False)
        self.assertEqual(muted["wifi_icon"], "wifi.svg")
        self.assertEqual(muted["volume_icon"], "volume-off.svg")
        self.assertFalse(muted["battery_present"])

        missing = build_bar_status((False, False, "", 0), None, False)
        self.assertFalse(missing["wifi_available"])
        self.assertEqual(missing["wifi_icon"], "wifi-off.svg")
        self.assertFalse(missing["sound_available"])
        self.assertEqual(missing["volume_icon"], "volume.svg")

    def test_collector_reads_the_lightweight_sources(self) -> None:
        from oxide_settings import network, power, sound

        with mock.patch.object(
            network, "wifi_status", return_value=(True, True, "Cafe", 80)
        ), mock.patch.object(
            sound, "output_status", return_value=(True, False, 75)
        ), mock.patch.object(power, "battery", return_value=object()):
            state = collect_bar_status()
        self.assertEqual(state["wifi_icon"], "wifi.svg")
        self.assertEqual(state["volume_icon"], "volume.svg")
        self.assertTrue(state["battery_present"])
        self.assertTrue(state["sound_available"])

    def test_a_missing_daemon_is_a_state_not_an_exception(self) -> None:
        from oxide_settings import network, power, sound

        with mock.patch.object(
            network, "wifi_status", side_effect=RuntimeError("no bus")
        ), mock.patch.object(
            sound, "output_status", side_effect=RuntimeError("no pactl")
        ), mock.patch.object(power, "battery", side_effect=OSError("no sysfs")):
            state = collect_bar_status()
        self.assertFalse(state["wifi_available"])
        self.assertFalse(state["sound_available"])
        self.assertFalse(state["battery_present"])


class Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.panel_position = "top"
        self.channel = SimpleNamespace(send=lambda _message: None)
        self.resize(1280, 800)


class Driver:
    def __init__(self) -> None:
        self.time = 100.0
        self.items: list = []

    def now(self) -> float:
        return self.time

    def add(self, callback) -> None:
        self.items.append(callback)


class BarStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def test_the_bar_applies_every_glyph_and_repositions_the_strip(self) -> None:
        panel = Panel()
        bar = Bar(panel, Driver(), panel)
        bar.setFixedHeight(40)
        bar.resize(1280, 40)
        state = {
            "wifi_available": True,
            "wifi_icon": "wifi-2.svg",
            "sound_available": True,
            "volume_icon": "volume-2.svg",
            "battery_present": True,
        }
        bar.apply_status(state)
        self.assertTrue(bar._wifi_present)
        self.assertTrue(bar._volume_present)
        self.assertTrue(bar._battery_present)
        self.assertEqual(bar._wifi_icon, "wifi-2.svg")
        self.assertEqual(bar._volume_icon, "volume-2.svg")
        expected = images.status_pixmap(20, True, "wifi-2.svg", "volume-2.svg")
        self.assertEqual(bar._quick_button._pixmap.cacheKey(), expected.cacheKey())
        self.assertEqual(
            bar._status.geometry().x() + bar._status.geometry().width(),
            bar.width(),
        )

        bar.apply_status(
            {
                "wifi_available": False,
                "sound_available": False,
                "battery_present": False,
            }
        )
        self.assertFalse(bar._wifi_present)
        self.assertFalse(bar._volume_present)
        self.assertFalse(bar._battery_present)
        self.assertEqual(
            bar._quick_button._pixmap.cacheKey(),
            images.status_pixmap(20, False, None, None).cacheKey(),
        )
        self.assertEqual(
            bar._status.geometry().x() + bar._status.geometry().width(),
            bar.width(),
        )


class MonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def settle(self, seconds: float = 0.08) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.qapp.processEvents()
            time.sleep(0.005)

    def test_the_monitor_reads_and_applies_before_any_menu_opens(self) -> None:
        bar = FakeBar()
        class Warm:
            def __init__(self):
                self.calls = 0
            def warm_cache(self):
                self.calls += 1
        quick = Warm()
        panel = SimpleNamespace(bar=bar, quick=quick)
        state = {"wifi_available": True, "wifi_icon": "wifi.svg"}
        monitor = StatusMonitor(
            panel,
            watch_events=False,
            collector=lambda: dict(state),
            runner=immediate_runner,
            interval_ms=60_000,
        )
        try:
            monitor.start()
            self.assertEqual(bar.states, [state])
            self.assertEqual(quick.calls, 1)
            self.assertTrue(monitor._heartbeat.isActive())
        finally:
            monitor.stop()
        self.assertFalse(monitor._heartbeat.isActive())

    def test_an_event_wakes_a_debounced_refresh(self) -> None:
        bar = FakeBar()
        panel = SimpleNamespace(bar=bar)
        current = {"wifi_icon": "wifi.svg"}
        reads = [0]

        def collect() -> dict:
            reads[0] += 1
            return dict(current)

        monitor = StatusMonitor(
            panel,
            watch_events=False,
            collector=collect,
            runner=immediate_runner,
            debounce_ms=10,
            interval_ms=60_000,
        )
        try:
            monitor.start()
            self.assertEqual(reads[0], 1)
            current["wifi_icon"] = "wifi-1.svg"
            # A watcher nudges the debounce; a burst coalesces into one read.
            monitor._wake.fired.emit()
            monitor._wake.fired.emit()
            self.settle(0.08)
            self.assertEqual(reads[0], 2)
            self.assertEqual(bar.states[-1]["wifi_icon"], "wifi-1.svg")
        finally:
            monitor.stop()

    def test_the_heartbeat_refreshes_even_without_events(self) -> None:
        bar = FakeBar()
        panel = SimpleNamespace(bar=bar)
        current = {"volume_icon": "volume.svg"}
        monitor = StatusMonitor(
            panel,
            watch_events=False,
            collector=lambda: dict(current),
            runner=immediate_runner,
            interval_ms=60_000,
        )
        try:
            monitor.start()
            current["volume_icon"] = "volume-off.svg"
            monitor._heartbeat.timeout.emit()
            self.assertEqual(bar.states[-1]["volume_icon"], "volume-off.svg")
        finally:
            monitor.stop()

    def test_a_read_in_flight_coalesces_another_event_into_one_more_read(self) -> None:
        bar = FakeBar()
        panel = SimpleNamespace(bar=bar)
        calls: list = []

        class DeferredRunner:
            def __call__(self, work, done=None, failed=None) -> None:
                calls.append((work, done, failed))

        monitor = StatusMonitor(
            panel,
            watch_events=False,
            collector=lambda: {"wifi_icon": "wifi.svg"},
            runner=DeferredRunner(),
            debounce_ms=5,
            interval_ms=60_000,
        )
        try:
            monitor.start()
            self.assertEqual(len(calls), 1)
            monitor.refresh()
            monitor._wake.fired.emit()
            self.assertEqual(len(calls), 1)
            work, done, _failed = calls[0]
            done(work())
            self.settle(0.05)
            self.assertEqual(len(calls), 2)
            self.assertEqual(len(bar.states), 1)
        finally:
            monitor.stop()


if __name__ == "__main__":
    unittest.main()
