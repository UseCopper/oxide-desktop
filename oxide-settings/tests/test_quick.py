import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oxide_settings import network, power, quick, sound


class QuickConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-quick-")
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

    def test_default_tiles_are_the_shipped_order(self) -> None:
        self.assertEqual(
            quick.default_tiles(),
            ["wifi", "bluetooth", "power", "night", "airplane"],
        )
        self.assertEqual(quick.tiles(), quick.default_tiles())
        for tile_id in ("dnd", "touchpad", "wwan", "stay-awake"):
            self.assertIn(tile_id, quick.TILE_BY_ID)
        self.assertEqual(quick.TILE_BY_ID["wwan"].title, "Cellular Data")
        # Tiles that duplicated the top strip or the upper menu's sliders are
        # gone from the catalog and ignored in an old config.
        for tile_id in quick.REMOVED_TILES:
            self.assertNotIn(tile_id, quick.TILE_BY_ID)

    def test_tiles_are_saved_in_order_and_preserve_other_preferences(self) -> None:
        quick.set_pref("night-light", "on")
        quick.set_pref("dark-mode", "on")
        result = quick.set_tiles(["dnd", "touchpad", "wifi"])
        self.assertEqual(result, ["dnd", "touchpad", "wifi"])
        self.assertEqual(quick.tiles(), ["dnd", "touchpad", "wifi"])
        values = quick.read_values()
        self.assertEqual(values["night-light"], "on")
        self.assertEqual(values["dark-mode"], "on")
        self.assertEqual(values["tiles"], "dnd,touchpad,wifi")

    def test_unknown_and_duplicate_ids_are_ignored(self) -> None:
        self.assertEqual(
            quick.set_tiles(["wifi", "nope", "wifi", "dnd"]),
            ["wifi", "dnd"],
        )
        quick.set_pref("tiles", "wifi, ghost ,wifi,mute,lock")
        # Removed duplicate tiles from an older config are dropped.
        self.assertEqual(quick.tiles(), ["wifi"])

    def test_reset_removes_the_tiles_key(self) -> None:
        quick.set_tiles(["dnd"])
        quick.set_pref("night-light", "on")
        self.assertEqual(quick.reset_tiles(), quick.default_tiles())
        self.assertNotIn("tiles", quick.read_values())
        self.assertEqual(quick.pref("night-light"), "on")

    def test_do_not_disturb_and_stay_awake_round_trip(self) -> None:
        self.assertFalse(quick.do_not_disturb())
        quick.set_do_not_disturb(True)
        self.assertTrue(quick.do_not_disturb())
        quick.set_do_not_disturb(False)
        self.assertFalse(quick.do_not_disturb())
        self.assertEqual(quick.read_values()["do-not-disturb"], "off")
        self.assertFalse(quick.stay_awake())
        quick.set_stay_awake(True)
        self.assertTrue(quick.stay_awake())
        quick.set_stay_awake(False)
        self.assertFalse(quick.stay_awake())


class AudioAndPowerHelpersTests(unittest.TestCase):
    def test_muting_the_microphone_resolves_the_default_source(self) -> None:
        calls: list[tuple] = []
        with mock.patch.object(sound, "_default", return_value="mic"), \
                mock.patch.object(
                    sound, "set_mute", side_effect=lambda *args: calls.append(args)
                ):
            self.assertTrue(sound.set_input_muted(True))
        self.assertEqual(calls, [("source", "mic", True)])

    def test_no_default_microphone_is_false_not_an_exception(self) -> None:
        with mock.patch.object(sound, "_default", return_value=None):
            self.assertFalse(sound.set_input_muted(True))

    def test_idle_inhibitor_round_trip(self) -> None:
        replies = []

        def call(connection, destination, path, interface, method, signature,
                 args=(), reply=None, timeout=3000):
            replies.append((method, signature, tuple(args)))
            return mock.Mock(unpack=lambda: (42,))

        with mock.patch.object(power.dbus, "bus", return_value=object()), \
                mock.patch.object(power.dbus, "call", side_effect=call):
            self.assertEqual(power.inhibit_idle(), 42)
            power.release_idle(42)
        self.assertEqual(
            [entry[0] for entry in replies], ["Inhibit", "UnInhibit"]
        )
        self.assertEqual(replies[1][2], (42,))

    def test_idle_inhibitor_failure_is_none(self) -> None:
        with mock.patch.object(power.dbus, "bus", side_effect=power.dbus.DBusError("no bus")):
            self.assertIsNone(power.inhibit_idle())


class WwanHelperTests(unittest.TestCase):
    def test_wwan_status_reads_the_modem_and_switch(self) -> None:
        with mock.patch.object(network, "available", return_value=True), \
                mock.patch.object(network, "_bus", return_value=object()), \
                mock.patch.object(network, "_modem_device_paths", return_value=["/dev/wwan"]), \
                mock.patch.object(network.dbus, "get_property", return_value=True):
            self.assertEqual(network.wwan_status(), (True, True))
        with mock.patch.object(network, "available", return_value=True), \
                mock.patch.object(network, "_bus", return_value=object()), \
                mock.patch.object(network, "_modem_device_paths", return_value=[]):
            self.assertEqual(network.wwan_status(), (False, False))


if __name__ == "__main__":
    unittest.main()
