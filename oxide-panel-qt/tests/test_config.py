"""Settings files: the panel's own layout file and the shared key values."""

import os
import tempfile
import unittest
from pathlib import Path

from oxide_panel_qt import config


class Hex(unittest.TestCase):
    def test_a_colour_is_six_hex_digits(self):
        self.assertEqual(config.parse_hex("#e66100"), (0xE6, 0x61, 0x00))
        self.assertEqual(config.parse_hex("e66100"), (0xE6, 0x61, 0x00))
        self.assertIsNone(config.parse_hex("#e6610"))
        self.assertIsNone(config.parse_hex("#zzzzzz"))


class Layout(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "panel.conf"

    def tearDown(self):
        self.directory.cleanup()

    def test_app_ids_survive_the_file(self):
        layout = config.Layout(path=self.path)
        layout.order = ["org.gnome.Nautilus", "firefox", "a b/c%d"]
        layout.pinned = {"org.gnome.Nautilus"}
        layout.save()
        loaded = config.Layout.load(self.path)
        self.assertEqual(loaded.order, layout.order)
        self.assertEqual(loaded.pinned, layout.pinned)

    def test_a_comment_and_a_broken_line_are_skipped(self):
        self.path.write_text(
            "# Written by the panel. Safe to edit.\norder firefox\nnonsense\n"
            "order %ZZ\npin foot\n"
        )
        loaded = config.Layout.load(self.path)
        self.assertEqual(loaded.order, ["firefox"])
        self.assertEqual(loaded.pinned, {"foot"})

    def test_new_apps_arrive_after_the_remembered_order(self):
        layout = config.Layout(path=self.path)
        layout.order = ["z", "a"]
        layout.save()
        self.assertEqual(layout.arrange(["b", "a", "z", "c"]), ["z", "a", "b", "c"])

    def test_pinned_apps_without_windows_keep_their_place_in_the_order(self):
        layout = config.Layout(path=self.path)
        layout.order = ["b", "a", "c"]
        layout.pinned = {"a", "c"}
        self.assertEqual(layout.pinned_without_windows(["b"]), ["a", "c"])

    def test_tray_order_and_hidden_state_survive_a_reload(self):
        layout = config.Layout(path=self.path)
        layout.set_tray_order(["two", "one"])
        layout.set_tray_hidden({"two"})
        loaded = config.Layout.load(self.path)
        self.assertEqual(loaded.tray_order, ["two", "one"])
        self.assertEqual(loaded.tray_hidden, {"two"})
        self.assertEqual(loaded.arrange_tray(["one", "two", "three"]), ["two", "one", "three"])

    def test_pinning_toggles_both_ways(self):
        layout = config.Layout(path=self.path)
        layout.toggle_pin("foot")
        self.assertTrue(config.Layout.load(self.path).is_pinned("foot"))
        layout.toggle_pin("foot")
        self.assertFalse(config.Layout.load(self.path).is_pinned("foot"))


class Settings(unittest.TestCase):
    def test_an_unchanged_settings_file_is_not_read_again(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.conf"
            path.write_text("clock-24h = true\n")
            reads: list[Path] = []
            original = Path.read_text

            def counting(target, *args, **kwargs):
                reads.append(target)
                return original(target, *args, **kwargs)

            with mock.patch.object(Path, "read_text", counting):
                self.assertEqual(config.read_values(path), {"clock-24h": "true"})
                self.assertEqual(config.read_values(path), {"clock-24h": "true"})
            self.assertEqual(reads, [path])

    def test_a_changed_settings_file_is_read_again(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.conf"
            path.write_text("clock-24h = true\n")
            os.utime(path, ns=(1_000_000_000, 1_000_000_000))
            self.assertEqual(config.read_values(path), {"clock-24h": "true"})
            path.write_text("clock-24h = false\n")
            os.utime(path, ns=(2_000_000_000, 2_000_000_000))
            self.assertEqual(config.read_values(path), {"clock-24h": "false"})

    def test_the_panel_position_has_a_safe_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            os.environ["XDG_CONFIG_HOME"] = directory
            try:
                self.assertEqual(config.panel_position(), "top")
                path = Path(directory) / "oxide-desktop" / "settings.conf"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("panel-position = bottom\naccent = #112233\n")
                self.assertEqual(config.panel_position(), "bottom")
                self.assertEqual(config.accent_hex(), "#112233")
            finally:
                del os.environ["XDG_CONFIG_HOME"]


if __name__ == "__main__":
    unittest.main()
