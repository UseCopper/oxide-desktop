import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


class SessionTests(unittest.TestCase):
    def test_a_display_without_a_session_type_is_an_x11_session(self):
        with patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
            self.assertEqual(system.session_type(), "x11")
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=True):
            self.assertEqual(system.session_type(), "wayland")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(system.session_type(), "unknown")


class CpuAndMemoryTests(unittest.TestCase):
    def test_cpu_model_uses_the_model_line(self):
        cpuinfo = "processor\t: 0\nmodel name\t: AMD Ryzen 7\n"
        self.assertEqual(system.cpu_model(cpuinfo), "AMD Ryzen 7")

    def test_cpu_model_falls_back_to_hardware(self):
        self.assertEqual(system.cpu_model("Hardware\t: BCM2711\n"), "BCM2711")

    def test_cpu_model_prefers_hardware_over_the_processor_number(self):
        # On an ARM machine /proc/cpuinfo begins with "processor : 0"; a
        # processor line is a CPU number, not the model, so the later Hardware
        # line is the one that names the machine.
        cpuinfo = "processor\t: 0\nHardware\t: BCM2711\n"
        self.assertEqual(system.cpu_model(cpuinfo), "BCM2711")

    def test_memory_is_read_in_kib(self):
        self.assertEqual(system.memory_total("MemTotal:       16384000 kB\n"), 16384000)
        self.assertEqual(system.memory_total("nothing here\n"), 0)


class HardwarePresenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="oxide-hardware-"))

    def tearDown(self):
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)

    def test_wifi_is_a_wireless_interface(self):
        net = self.root / "net"
        (net / "eth0").mkdir(parents=True)
        self.assertFalse(system.has_wifi(net))
        (net / "wlan0").mkdir()
        (net / "wlan0" / "wireless").mkdir()
        self.assertTrue(system.has_wifi(net))

    def test_bluetooth_is_an_hci_adapter(self):
        root = self.root / "bluetooth"
        root.mkdir()
        self.assertFalse(system.has_bluetooth(root))
        (root / "hci0").mkdir()
        self.assertTrue(system.has_bluetooth(root))


class LspciTests(unittest.TestCase):
    def test_the_market_name_comes_from_the_product_field(self):
        line = '01:00.0 "VGA compatible controller" "NVIDIA Corporation" "AD102 [GeForce RTX 4090]" -r a1\n'
        self.assertEqual(
            system.parse_lspci_mm(line, "NVIDIA"),
            "NVIDIA AD102 [GeForce RTX 4090]",
        )
        # A vendor already in the product name is not repeated.
        line = '00:02.0 "VGA compatible controller" "Intel Corporation" "Intel Iris Xe"\n'
        self.assertEqual(system.parse_lspci_mm(line, "Intel"), "Intel Iris Xe")

    def test_the_friendly_name_drops_the_pci_codename(self):
        nvidia = system.Gpu(
            "card0",
            0x10DE,
            0x2805,
            "NVIDIA",
            "nvidia",
            "nvidia",
            "NVIDIA AD106 [GeForce RTX 4060 Ti]",
        )
        self.assertEqual(nvidia.display_name, "Nvidia GeForce RTX 4060 Ti")
        amd = system.Gpu(
            "card1",
            0x1002,
            0x744C,
            "AMD",
            "amdgpu",
            "amdgpu",
            "AMD Navi 31 [Radeon RX 7900 XTX]",
        )
        self.assertEqual(amd.display_name, "AMD Radeon RX 7900 XTX")
        intel = system.Gpu(
            "card2",
            0x8086,
            0x9A49,
            "Intel",
            "i915",
            "i915",
            "Intel Iris Xe",
        )
        self.assertEqual(intel.display_name, "Intel Iris Xe")

    def test_junk_or_missing_output_is_not_a_name(self):
        self.assertIsNone(system.parse_lspci_mm("", "NVIDIA"))
        self.assertIsNone(system.parse_lspci_mm("not lspci output\n", "NVIDIA"))
        self.assertIsNone(system.parse_lspci_mm('01:00.0 "VGA" "Vendor"\n', "Vendor"))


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
