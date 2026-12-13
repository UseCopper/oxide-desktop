"""The lock screen the panel starts is the one in this checkout."""

from __future__ import annotations

import unittest
from pathlib import Path

from oxide_panel_qt import lock


class Launcher(unittest.TestCase):
    def test_the_sibling_lock_screen_is_found(self) -> None:
        path = lock.launcher()
        self.assertIsNotNone(path)
        assert path is not None
        self.assertEqual(path.name, "oxide-lock-qt")
        self.assertEqual(path.parent.name, "oxide-lock-qt")
        self.assertTrue(path.is_file())

    def test_an_override_wins(self) -> None:
        import os
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "my-lock"
            path.write_text("#!/bin/sh\n")
            path.chmod(0o755)
            with mock.patch.dict(os.environ, {"OXIDE_LOCK_QT": str(path)}):
                self.assertEqual(lock.launcher(), path)


if __name__ == "__main__":
    unittest.main()
