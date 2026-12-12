"""The Wi-Fi page's icon follows the radio, not just the signal number."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "oxide-settings"))

from oxide_settings_qt.pages.wifi import wifi_icon_name  # noqa: E402


class WifiIcon(unittest.TestCase):
    def test_a_connected_network_with_no_signal_still_reads_as_connected(self) -> None:
        self.assertEqual(wifi_icon_name(True, 0, True), "wifi-1")
        self.assertEqual(wifi_icon_name(True, 0, False), "wifi-off")

    def test_strength_steps_up_the_bars(self) -> None:
        self.assertEqual(wifi_icon_name(True, 100), "wifi")
        self.assertEqual(wifi_icon_name(True, 67), "wifi")
        self.assertEqual(wifi_icon_name(True, 66), "wifi-2")
        self.assertEqual(wifi_icon_name(True, 34), "wifi-2")
        self.assertEqual(wifi_icon_name(True, 10), "wifi-1")

    def test_the_radio_being_off_wins_over_any_signal(self) -> None:
        self.assertEqual(wifi_icon_name(False, 100, True), "wifi-off")


if __name__ == "__main__":
    unittest.main()
