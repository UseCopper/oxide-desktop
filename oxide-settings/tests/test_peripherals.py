import os
import tempfile
import unittest
from unittest import mock

from oxide_settings import oxide, peripherals


class PeripheralsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-config-")
        self.previous = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self.directory.name

    def tearDown(self):
        if self.previous is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self.previous
        self.directory.cleanup()

    def test_missing_settings_use_the_desktop_defaults(self):
        self.assertEqual(peripherals.current(), peripherals.DEFAULTS)

    def test_values_are_read_and_clamped(self):
        oxide.write_setting("mouse-speed", "0.5")
        oxide.write_setting("touchpad-tap-to-click", "false")
        oxide.write_setting("keyboard-delay", "9999")
        current = peripherals.current()
        self.assertEqual(current.mouse_speed, 0.5)
        self.assertFalse(current.touchpad_tap_to_click)
        self.assertEqual(current.keyboard_delay, 1000)

    def test_without_a_session_the_file_is_written(self):
        with mock.patch.object(peripherals, "_desktop_available", return_value=False):
            self.assertEqual(peripherals.set_value("mouse-speed", 0.25), "0.25")
        self.assertEqual(oxide.read_settings()["mouse-speed"], "0.25")

    def test_values_are_formatted_for_the_desktop(self):
        self.assertEqual(peripherals._format("mouse-speed", 0.25), "0.25")
        self.assertEqual(
            peripherals._format("touchpad-disable-while-typing", True), "true"
        )
        self.assertEqual(peripherals._format("keyboard-delay", 10), "100")
        self.assertEqual(peripherals._format("keyboard-rate", 999), "100")
