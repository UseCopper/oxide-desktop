import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oxide_settings import clock, power, printers, sound


class SoundTests(unittest.TestCase):
    def test_volume_is_the_average_of_the_channels(self):
        self.assertEqual(
            sound._volume_percent(
                {"front-left": {"value": 65536}, "front-right": {"value": 32768}}
            ),
            75,
        )

    def test_monitors_are_not_devices(self):
        payload = [
            {
                "name": "speakers",
                "description": "Speakers",
                "mute": False,
                "volume": {"mono": {"value": 65536}},
                "properties": {},
            },
            {
                "name": "speakers.monitor",
                "description": "Monitor of Speakers",
                "mute": False,
                "volume": {"mono": {"value": 0}},
                "properties": {"device.class": "monitor"},
            },
        ]

        def fake_run(*args):
            if args[:2] == ("--format=json", "list"):
                return json.dumps(payload)
            return "speakers\n"

        with patch.object(sound, "_run", side_effect=fake_run):
            snapshot = sound.snapshot()

        self.assertEqual([device.name for device in snapshot.outputs], ["speakers"])
        self.assertTrue(snapshot.outputs[0].is_default)


class PrinterTests(unittest.TestCase):
    def test_printers_and_the_default_are_read_from_one_call(self):
        output = (
            "printer Office is idle.  enabled since Sat 07 Nov 2026\n"
            "printer Lab is printing Office\n"
            "system default destination: Office\n"
        )
        with patch.object(printers, "_run", return_value=output):
            found = printers.printers()

        self.assertEqual([printer.name for printer in found], ["Office", "Lab"])
        self.assertTrue(found[0].is_default)
        self.assertFalse(found[1].is_default)

    def test_no_destinations_is_an_empty_list(self):
        with patch.object(
            printers,
            "_run",
            side_effect=RuntimeError("lpstat: No destinations added."),
        ):
            self.assertEqual(printers.printers(), [])


class ClockTests(unittest.TestCase):
    def test_status_reads_the_key_value_output(self):
        output = (
            "Timezone=Europe/Berlin\n"
            "LocalRTC=no\n"
            "CanNTP=yes\n"
            "NTP=yes\n"
            "NTPSynchronized=yes\n"
        )
        with patch.object(clock, "_run", return_value=output):
            status = clock.status()

        self.assertEqual(status.timezone, "Europe/Berlin")
        self.assertTrue(status.ntp)
        self.assertTrue(status.can_ntp)
        self.assertTrue(status.synchronized)
        self.assertFalse(status.local_rtc)


class PowerTests(unittest.TestCase):
    def test_a_battery_is_read_from_sysfs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            battery = root / "BAT0"
            battery.mkdir()
            (battery / "type").write_text("Battery\n")
            (battery / "capacity").write_text("80\n")
            (battery / "status").write_text("Discharging\n")
            (battery / "energy_now").write_text("40000000\n")
            (battery / "energy_full").write_text("50000000\n")
            (battery / "power_now").write_text("10000000\n")

            with patch.object(power, "BATTERY_ROOT", root):
                found = power.battery()

        self.assertIsNotNone(found)
        self.assertEqual(found.percent, 80)
        self.assertEqual(found.state, "Discharging")
        self.assertEqual(found.seconds_remaining, 4 * 3600)

    def test_no_battery_is_none(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(power, "BATTERY_ROOT", Path(directory)):
                self.assertIsNone(power.battery())


if __name__ == "__main__":
    unittest.main()
