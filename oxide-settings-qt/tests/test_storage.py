from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "oxide-settings"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_settings import storage  # noqa: E402
from oxide_settings_qt import widgets  # noqa: E402
from oxide_settings_qt.pages.storage import StoragePage, mount_title  # noqa: E402


def filesystem(
    mountpoint: str = "/",
    *,
    percent: int = 75,
    read_only: bool = False,
) -> storage.Filesystem:
    gib = 1024**3
    total = 1000 * gib
    used = round(total * percent / 100)
    return storage.Filesystem(
        device="/dev/nvme0n1p2",
        mountpoint=mountpoint,
        filesystem="ext4",
        total_bytes=total,
        used_bytes=used,
        free_bytes=total - used,
        percent=percent,
        read_only=read_only,
    )


class StoragePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="oxide-storage-")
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

    def test_mountpoints_get_plain_names(self) -> None:
        self.assertEqual(mount_title(filesystem("/")), "This Computer")
        self.assertEqual(mount_title(filesystem("/home")), "Home")
        self.assertEqual(mount_title(filesystem("/boot")), "Boot")
        self.assertEqual(mount_title(filesystem("/boot/efi")), "EFI System")
        self.assertEqual(
            mount_title(filesystem("/run/media/mej/My Drive")), "My Drive"
        )

    def test_a_filesystem_card_shows_capacity_and_usage(self) -> None:
        page = StoragePage()
        page._loaded([filesystem("/", percent=75)])

        self.assertEqual(len(page.cards), 1)
        card = page.cards[0]
        self.assertEqual(card.title_label.text(), "This Computer")
        self.assertIn("/dev/nvme0n1p2", card.detail_label.text())
        self.assertEqual(card.percent_label.text(), "75%")
        self.assertEqual(card.bar.value(), 75)
        self.assertIn("750.0 GB used of 1000.0 GB", card.usage_label.text())
        self.assertIn("250.0 GB free", card.usage_label.text())
        self.assertEqual(card.findChildren(widgets.Badge), [])
        self.assertFalse(page._busy)
        self.assertFalse(page.refresh.is_busy())

    def test_read_only_and_low_space_are_called_out(self) -> None:
        page = StoragePage()
        page._loaded(
            [
                filesystem("/boot/efi", percent=95, read_only=True),
                filesystem("/home", percent=92),
            ]
        )

        badges = [
            [badge.text() for badge in card.findChildren(widgets.Badge)]
            for card in page.cards
        ]
        self.assertIn("Read only", badges[0])
        self.assertNotIn("Low space", badges[0])
        self.assertIn("Low space", badges[1])

    def test_no_mounts_shows_an_empty_state(self) -> None:
        page = StoragePage()
        page._loaded([])

        self.assertEqual(page.cards, [])
        self.assertEqual(len(page.findChildren(widgets.EmptyState)), 1)

    def test_a_failed_read_clears_busy_and_shows_the_error(self) -> None:
        page = StoragePage()
        page._busy = True
        page.refresh.set_busy(True)
        page._failed(RuntimeError("mount table unreadable"))

        self.assertFalse(page._busy)
        self.assertFalse(page.refresh.is_busy())
        self.assertEqual(page.cards, [])
        self.assertIsNotNone(page._error_notice)


if __name__ == "__main__":
    unittest.main()
