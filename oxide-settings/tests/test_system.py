import tempfile
import unittest
from pathlib import Path

from oxide_settings import system


class OsReleaseTests(unittest.TestCase):
    def test_quotes_are_optional_and_stripped(self):
        text = (
            'NAME="Oxide Linux"\n'
            "ID=oxide\n"
            'PRETTY_NAME="Oxide Linux 1.0 (quiet)"\n'
            "# a comment\n"
            "VERSION_ID='1.0'\n"
        )
        values = system.parse_os_release(text)
        self.assertEqual(values["NAME"], "Oxide Linux")
        self.assertEqual(values["ID"], "oxide")
        self.assertEqual(values["PRETTY_NAME"], "Oxide Linux 1.0 (quiet)")
        self.assertEqual(values["VERSION_ID"], "1.0")
        self.assertNotIn("# a comment", values)

    def test_an_escaped_quote_stays_in_the_value(self):
        values = system.parse_os_release('NAME="A \\"quoted\\" name"\n')
        self.assertEqual(values["NAME"], 'A "quoted" name')


class CpuAndMemoryTests(unittest.TestCase):
    def test_cpu_model_uses_the_model_line(self):
        cpuinfo = "processor\t: 0\nmodel name\t: AMD Ryzen 7\n"
        self.assertEqual(system.cpu_model(cpuinfo), "AMD Ryzen 7")

    def test_cpu_model_falls_back_to_hardware(self):
        self.assertEqual(system.cpu_model("Hardware\t: BCM2711\n"), "BCM2711")

    def test_memory_is_read_in_kib(self):
        self.assertEqual(system.memory_total("MemTotal:       16384000 kB\n"), 16384000)
        self.assertEqual(system.memory_total("nothing here\n"), 0)


class SysfsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="oxide-sysfs-"))

    def tearDown(self):
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)

    def test_gpus_are_cards_and_connectors_are_not(self):
        card = self.root / "card0" / "device"
        card.mkdir(parents=True)
        (card / "vendor").write_text("0x10de\n")
        (card / "device").write_text("0x2482\n")
        (card / "uevent").write_text("DRIVER=nvidia\nPCI_ID=10DE:2482\n")
        # A connector is a directory whose name starts with the card's, and is
        # the classic way to end up with two GPUs on a machine with one.
        (self.root / "card0-eDP-1").mkdir()
        (self.root / "card1").mkdir()
        (self.root / "card1" / "device").mkdir()
        (self.root / "card1" / "device" / "vendor").write_text("0x8086\n")
        (self.root / "card1" / "device" / "device").write_text("0x9a49\n")
        (self.root / "card1" / "device" / "uevent").write_text("DRIVER=i915\n")

        found = system.gpus(self.root)
        self.assertEqual([gpu.card for gpu in found], ["card0", "card1"])
        self.assertEqual(found[0].vendor, "NVIDIA")
        self.assertEqual(found[0].driver, "nvidia")
        self.assertEqual(found[1].vendor, "Intel")
        self.assertIn("10de:2482", found[0].description)

    def test_interfaces_report_state_link_and_wireless(self):
        wired = self.root / "eth0"
        wired.mkdir()
        (wired / "operstate").write_text("up\n")
        (wired / "address").write_text("aa:bb:cc:dd:ee:ff\n")
        wireless = self.root / "wlan0"
        wireless.mkdir()
        (wireless / "operstate").write_text("down\n")
        (wireless / "address").write_text("11:22:33:44:55:66\n")
        (wireless / "wireless").mkdir()

        found = {interface.name: interface for interface in system.interfaces(self.root)}
        self.assertEqual(found["eth0"].state, "up")
        self.assertFalse(found["eth0"].wireless)
        self.assertTrue(found["wlan0"].wireless)
        self.assertEqual(found["wlan0"].address, "11:22:33:44:55:66")


if __name__ == "__main__":
    unittest.main()
