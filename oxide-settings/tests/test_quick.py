import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oxide_settings import quick, sound


class QuickConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-quick-")
        self.patch = mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": self.directory.name}
        )
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self.directory.cleanup()

    def test_default_tiles_are_the_shipped_order(self) -> None:
        self.assertEqual(
            quick.default_tiles(),
            ["wifi", "bluetooth", "power", "night", "airplane"],
        )
        self.assertEqual(quick.tiles(), quick.default_tiles())
        self.assertIn("mute", quick.TILE_BY_ID)
        self.assertIn("dnd", quick.TILE_BY_ID)
        self.assertIn("touchpad", quick.TILE_BY_ID)

    def test_tiles_are_saved_in_order_and_preserve_other_preferences(self) -> None:
        quick.set_pref("night-light", "on")
        quick.set_pref("dark-mode", "on")
        result = quick.set_tiles(["dnd", "mute", "wifi"])
        self.assertEqual(result, ["dnd", "mute", "wifi"])
        self.assertEqual(quick.tiles(), ["dnd", "mute", "wifi"])
        values = quick.read_values()
        self.assertEqual(values["night-light"], "on")
        self.assertEqual(values["dark-mode"], "on")
        self.assertEqual(values["tiles"], "dnd,mute,wifi")

    def test_unknown_and_duplicate_ids_are_ignored(self) -> None:
        self.assertEqual(
            quick.set_tiles(["wifi", "nope", "wifi", "battery"]),
            ["wifi", "battery"],
        )
        quick.set_pref("tiles", "wifi, ghost ,wifi,lock")
        self.assertEqual(quick.tiles(), ["wifi", "lock"])

    def test_reset_removes_the_tiles_key(self) -> None:
        quick.set_tiles(["mute"])
        quick.set_pref("night-light", "on")
        self.assertEqual(quick.reset_tiles(), quick.default_tiles())
        self.assertNotIn("tiles", quick.read_values())
        self.assertEqual(quick.pref("night-light"), "on")

    def test_do_not_disturb_round_trips(self) -> None:
        self.assertFalse(quick.do_not_disturb())
        quick.set_do_not_disturb(True)
        self.assertTrue(quick.do_not_disturb())
        quick.set_do_not_disturb(False)
        self.assertFalse(quick.do_not_disturb())
        self.assertEqual(quick.read_values()["do-not-disturb"], "off")


class MuteHelperTests(unittest.TestCase):
    def test_muting_resolves_the_default_sink(self) -> None:
        calls: list[tuple] = []
        with mock.patch.object(sound, "_default", return_value="speakers"), \
                mock.patch.object(
                    sound, "set_mute", side_effect=lambda *args: calls.append(args)
                ):
            self.assertTrue(sound.set_output_muted(True))
        self.assertEqual(calls, [("sink", "speakers", True)])

    def test_no_default_output_is_false_not_an_exception(self) -> None:
        with mock.patch.object(sound, "_default", return_value=None):
            self.assertFalse(sound.set_output_muted(True))


if __name__ == "__main__":
    unittest.main()
