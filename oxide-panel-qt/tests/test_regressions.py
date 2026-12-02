"""Small tests for the things the Qt port quietly got wrong.

These are the behaviours that are easy to lose in a rewrite because they do
not crash: the order of newly seen apps, the words in a tooltip, a cue whose
file name changed case, and the accent the session provides rather than the
file.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from oxide_panel_qt import config, sound
from oxide_panel_qt.bar import STICK_LEAN_MAX, stick_lean
from oxide_panel_qt.menu import window_title


class AppOrder(unittest.TestCase):
    def test_new_apps_keep_the_snapshot_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            layout = config.Layout(path=Path(directory) / "panel.conf")
            # The first snapshot names them b, a, c. A fresh file has no
            # remembered order, so that is the order the bar shows.
            self.assertEqual(layout.arrange(["b", "a", "c"]), ["b", "a", "c"])

    def test_remembered_apps_come_before_new_ones(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            layout = config.Layout(
                path=Path(directory) / "panel.conf", order=["c", "a"]
            )
            self.assertEqual(
                layout.arrange(["b", "a", "c"]), ["c", "a", "b"]
            )

    def test_a_session_only_window_key_is_not_written_down(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            layout = config.Layout(path=Path(directory) / "panel.conf")
            self.assertEqual(layout.arrange(["#7", "Alacritty"]), ["#7", "Alacritty"])
            self.assertNotIn("#7", layout.order)
            self.assertEqual(layout.order, ["Alacritty"])


class Titles(unittest.TestCase):
    def test_a_window_title_falls_back_to_the_app_id(self) -> None:
        self.assertEqual(
            window_title(SimpleNamespace(title="", app_id="Alacritty")),
            "Alacritty",
        )

    def test_a_window_with_neither_is_a_window(self) -> None:
        self.assertEqual(
            window_title(SimpleNamespace(title="", app_id="")), "Window"
        )


class Accent(unittest.TestCase):
    def test_the_portal_is_used_when_the_file_has_no_accent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "settings.conf"
            with mock.patch.object(config, "settings_path", return_value=missing):
                with mock.patch.object(config, "portal_accent", return_value="#123456"):
                    self.assertEqual(config.accent_hex(), "#123456")


class DragLean(unittest.TestCase):
    def test_the_lean_follows_the_hand_in_both_directions(self) -> None:
        # Dragging left used to lean right, because the travel was summed with
        # abs() before being turned into the lean.
        self.assertLess(stick_lean(-10.0), 0.0)
        self.assertGreater(stick_lean(10.0), 0.0)
        self.assertEqual(stick_lean(0.0), 0.0)

    def test_the_lean_is_capped(self) -> None:
        self.assertEqual(stick_lean(-1000.0), -STICK_LEAN_MAX)
        self.assertEqual(stick_lean(1000.0), STICK_LEAN_MAX)


class Sounds(unittest.TestCase):
    def test_every_cue_names_a_file_that_exists(self) -> None:
        # The names are case-sensitive here, and the port lower-cased them all,
        # so every cue silently failed to stage its WAV.
        for _name, (file_name, _gap) in sound.SOUNDS.items():
            self.assertTrue(
                (sound.ASSETS / file_name).is_file(), f"{file_name} is missing"
            )
