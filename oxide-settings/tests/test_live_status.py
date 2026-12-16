import json
import unittest
from unittest import mock

from oxide_settings import dbus, network, sound


class WifiStatusTests(unittest.TestCase):
    def test_wifi_status_reads_radio_and_active_access_point(self):
        values = {
            (network.NM_PATH, network.NM, "WirelessEnabled"): True,
            ("/dev/wifi", network.WIRELESS, "ActiveAccessPoint"): "/ap/1",
            ("/ap/1", network.ACCESS_POINT, "Ssid"): b"Home",
            ("/ap/1", network.ACCESS_POINT, "Strength"): 72,
        }

        def get_property(_connection, _destination, path, interface, name):
            return values[(path, interface, name)]

        with mock.patch.object(network, "available", return_value=True), \
                mock.patch.object(network, "_bus", return_value=object()), \
                mock.patch.object(network, "_wifi_device_paths", return_value=["/dev/wifi"]), \
                mock.patch.object(network.dbus, "get_property", side_effect=get_property):
            self.assertEqual(network.wifi_status(), (True, True, "Home", 72))

    def test_no_radio_and_radio_off_are_distinct(self):
        with mock.patch.object(network, "available", return_value=False):
            self.assertEqual(network.wifi_status(), (False, False, "", 0))
        with mock.patch.object(network, "available", return_value=True), \
                mock.patch.object(network, "_bus", return_value=object()), \
                mock.patch.object(network, "_wifi_device_paths", return_value=["/dev/wifi"]), \
                mock.patch.object(network.dbus, "get_property", return_value=False):
            self.assertEqual(network.wifi_status(), (True, False, "", 0))

    def test_a_bus_error_is_reported_as_no_wifi(self):
        with mock.patch.object(network, "available", return_value=True), \
                mock.patch.object(network, "_bus", return_value=object()), \
                mock.patch.object(
                    network, "_wifi_device_paths", side_effect=dbus.DBusError("gone")
                ):
            self.assertEqual(network.wifi_status(), (False, False, "", 0))


class OutputStatusTests(unittest.TestCase):
    def test_output_status_picks_the_default_sink(self):
        payload = json.dumps(
            [
                {
                    "name": "speakers",
                    "description": "Speakers",
                    "mute": False,
                    "volume": {"front-left": {"value": 65536}},
                },
                {
                    "name": "headphones",
                    "description": "Headphones",
                    "mute": True,
                    "volume": {"front-left": {"value": 32768}},
                },
            ]
        )

        def run(*args):
            if args == ("get-default-sink",):
                return "headphones\n"
            if args == ("--format=json", "list", "sinks"):
                return payload
            raise AssertionError(args)

        with mock.patch.object(sound, "_run", side_effect=run):
            self.assertEqual(sound.output_status(), (True, True, 50))

    def test_output_status_is_none_when_the_server_is_unavailable(self):
        with mock.patch.object(sound, "_run", side_effect=RuntimeError("no server")):
            self.assertIsNone(sound.output_status())

    def test_no_outputs_on_a_running_server_is_still_present(self):
        def run(*args):
            if args == ("get-default-sink",):
                return "\n"
            return "[]"

        with mock.patch.object(sound, "_run", side_effect=run):
            self.assertEqual(sound.output_status(), (True, False, 0))


if __name__ == "__main__":
    unittest.main()
