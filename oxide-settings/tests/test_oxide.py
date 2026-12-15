import os
import tempfile
import unittest
from pathlib import Path

from oxide_settings import oxide


class SettingsFileTests(unittest.TestCase):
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

    def test_system_theme_targets_default_on_and_round_trip(self):
        self.assertEqual(oxide.system_theme_targets(), (True, True))
        oxide.set_system_theme_targets(False, True)
        self.assertEqual(oxide.system_theme_targets(), (False, True))
        oxide.set_system_theme_targets(True, False)
        self.assertEqual(oxide.system_theme_targets(), (True, False))
        oxide.set_system_theme_targets(True, True)
        self.assertEqual(oxide.system_theme_targets(), (True, True))

    def test_clock_format_defaults_to_twelve_hour_without_seconds(self):
        self.assertEqual(oxide.clock_format(), (False, False))

    def test_clock_format_round_trips_through_settings(self):
        oxide.set_clock_format(True, True)
        self.assertEqual(oxide.clock_format(), (True, True))
        oxide.set_clock_format(False, False)
        self.assertEqual(oxide.clock_format(), (False, False))

    def test_a_missing_file_is_no_settings(self):
        self.assertEqual(oxide.read_settings(), {})
        self.assertIsNone(oxide.accent())

    def test_writing_one_setting_keeps_the_others(self):
        oxide.write_setting("accent", "#112233")
        oxide.write_setting("wallpaper", "/tmp/one.png")
        oxide.write_setting("accent", "#445566")
        self.assertEqual(
            oxide.read_settings(),
            {"accent": "#445566", "wallpaper": "/tmp/one.png"},
        )
        self.assertEqual(oxide.accent(), "#445566")

    def test_removing_a_setting_removes_its_line(self):
        oxide.write_setting("accent", "#112233")
        oxide.write_setting("wallpaper", "/tmp/one.png")
        oxide.remove_setting("accent")
        self.assertEqual(oxide.read_settings(), {"wallpaper": "/tmp/one.png"})

    def test_the_accent_is_normalised_and_checked(self):
        self.assertEqual(oxide.set_accent("AABBCC"), "#aabbcc")
        self.assertEqual(oxide.set_accent("#012345"), "#012345")
        with self.assertRaises(ValueError):
            oxide.set_accent("nope")
        with self.assertRaises(ValueError):
            oxide.set_accent("#12345")
        # A hand-edited value that is not a colour is not an accent either.
        oxide.write_setting("accent", "red")
        self.assertIsNone(oxide.accent())

    def test_comments_and_blank_lines_are_ignored(self):
        path = oxide.settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# a note\n\naccent = #abcdef\n", encoding="utf-8")
        self.assertEqual(oxide.read_settings(), {"accent": "#abcdef"})

    def test_a_wallpaper_must_exist(self):
        with self.assertRaises(ValueError):
            oxide.set_wallpaper("/definitely/not/here.png")
        picture = Path(self.directory.name) / "wall.png"
        picture.write_bytes(b"png")
        self.assertEqual(oxide.set_wallpaper(picture), str(picture))
        self.assertEqual(oxide.wallpaper(), str(picture))
        # A remembered path whose file has since gone is not a wallpaper.
        oxide.write_setting("wallpaper", "/definitely/not/here.png")
        self.assertIsNone(oxide.wallpaper())


if __name__ == "__main__":
    unittest.main()
