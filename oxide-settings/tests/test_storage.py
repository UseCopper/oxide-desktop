from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from oxide_settings import cli, storage


def stats(blocks: int, free: int, available: int | None = None):
    return SimpleNamespace(
        f_frsize=4096,
        f_bsize=4096,
        f_blocks=blocks,
        f_bfree=free,
        f_bavail=free if available is None else available,
    )


class StorageParsing(unittest.TestCase):
    def test_mount_escapes_are_decoded(self) -> None:
        rows = storage.parse_mounts(
            "/dev/sda1 /run/media/mej/My\\040Drive exfat rw,nosuid 0 0\n"
            "proc /proc proc rw 0 0\n"
        )
        self.assertEqual(
            rows,
            [
                ("/dev/sda1", "/run/media/mej/My Drive", "exfat", False),
                ("proc", "/proc", "proc", False),
            ],
        )

    def test_only_real_mounted_filesystems_are_listed(self) -> None:
        content = (
            "/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n"
            "/dev/nvme0n1p3 /home btrfs rw,subvol=/home 0 0\n"
            "/dev/nvme0n1p1 /boot/efi vfat ro,relatime 0 0\n"
            "/dev/sda1 /run/media/mej/My\\040Drive exfat rw,nosuid 0 0\n"
            "/dev/loop0 /mnt/gone iso9660 ro 0 0\n"
            "proc /proc proc rw 0 0\n"
            "tmpfs /run tmpfs rw 0 0\n"
            "gvfsd-fuse /run/user/1000/gvfs fuse.gvfsd-fuse rw 0 0\n"
        )
        table = {
            "/": stats(1000, 250, 200),
            "/home": stats(2000, 1500, 1500),
            "/boot/efi": stats(100, 80, 80),
            "/run/media/mej/My Drive": stats(500, 125, 125),
        }

        def fake_stat(mountpoint):
            if mountpoint not in table:
                raise FileNotFoundError(mountpoint)
            return table[mountpoint]

        with tempfile.TemporaryDirectory() as directory:
            mounts = Path(directory) / "mounts"
            mounts.write_text(content, encoding="utf-8")
            found = storage.filesystems(mounts, fake_stat)

        self.assertEqual(
            [item.mountpoint for item in found],
            ["/", "/home", "/boot/efi", "/run/media/mej/My Drive"],
        )
        root = found[0]
        self.assertEqual(root.device, "/dev/nvme0n1p2")
        self.assertEqual(root.filesystem, "ext4")
        self.assertEqual(root.total_bytes, 1000 * 4096)
        self.assertEqual(root.used_bytes, 750 * 4096)
        self.assertEqual(root.free_bytes, 200 * 4096)
        self.assertEqual(root.percent, 75)
        self.assertFalse(root.read_only)
        self.assertTrue(found[2].read_only)
        self.assertEqual(found[3].mountpoint, "/run/media/mej/My Drive")

    def test_zero_sized_mounts_are_skipped_and_percent_is_clamped(self) -> None:
        content = (
            "/dev/zero /empty ext4 rw 0 0\n"
            "/dev/full /full ext4 rw 0 0\n"
        )
        table = {"/empty": stats(0, 0), "/full": stats(20, 0)}

        with tempfile.TemporaryDirectory() as directory:
            mounts = Path(directory) / "mounts"
            mounts.write_text(content, encoding="utf-8")
            found = storage.filesystems(
                mounts, lambda mountpoint: table[mountpoint]
            )

        self.assertEqual([item.mountpoint for item in found], ["/full"])
        self.assertEqual(found[0].percent, 100)

    def test_a_missing_mount_table_is_no_storage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "does-not-exist"
            self.assertEqual(storage.filesystems(missing), [])

    def test_sizes_are_formatted_for_people(self) -> None:
        self.assertEqual(storage.format_size(0), "0 B")
        self.assertEqual(storage.format_size(512), "512 B")
        self.assertEqual(storage.format_size(1536), "1.5 KB")
        self.assertEqual(storage.format_size(1024**3), "1.0 GB")
        self.assertEqual(storage.format_size(5 * 1024**4), "5.0 TB")


class StorageCommand(unittest.TestCase):
    def test_cli_lists_mounts_and_supports_json(self) -> None:
        found = [
            storage.Filesystem(
                device="/dev/nvme0n1p2",
                mountpoint="/",
                filesystem="ext4",
                total_bytes=1000 * 1024**3,
                used_bytes=750 * 1024**3,
                free_bytes=250 * 1024**3,
                percent=75,
                read_only=False,
            )
        ]
        with patch.object(storage, "filesystems", return_value=found):
            output = io.StringIO()
            with redirect_stdout(output):
                code = cli.main(["storage"])
            self.assertEqual(code, 0)
            self.assertIn("/", output.getvalue())
            self.assertIn("75%", output.getvalue())

            payload = io.StringIO()
            with redirect_stdout(payload):
                code = cli.main(["--json", "storage"])
            self.assertEqual(code, 0)
            data = json.loads(payload.getvalue())
            self.assertEqual(data[0]["mountpoint"], "/")
            self.assertEqual(data[0]["percent"], 75)


if __name__ == "__main__":
    unittest.main()
