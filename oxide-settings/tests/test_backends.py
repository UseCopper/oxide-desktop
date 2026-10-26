import unittest

from oxide_settings import drivers, network, system


class NetworkTests(unittest.TestCase):
    def test_an_ssid_is_bytes_and_never_throws(self):
        self.assertEqual(network.ssid_text(b"Cafe"), "Cafe")
        self.assertEqual(network.ssid_text([0x41, 0x42]), "AB")
        # A network whose name is not UTF-8 still has a name to show.
        self.assertTrue(network.ssid_text(b"\xff\xfe"))

    def test_device_states_are_words(self):
        self.assertEqual(network.device_state_name(100), "connected")
        self.assertEqual(network.device_state_name(30), "disconnected")
        self.assertEqual(network.device_state_name(999), "state 999")


class DriverTests(unittest.TestCase):
    def test_notes_name_the_driver_that_is_actually_there(self):
        nvidia = system.Gpu("card0", 0x10DE, 0x2482, "NVIDIA", "nvidia", "nvidia")
        self.assertIn("Proprietary", drivers.note_for(nvidia, "nvidia"))
        intel = system.Gpu("card0", 0x8086, 0x9A49, "Intel", "i915", "i915")
        self.assertIn("i915", drivers.note_for(intel, "i915"))
        amd = system.Gpu("card1", 0x1002, 0x73FF, "AMD", "amdgpu", "amdgpu")
        self.assertIn("amdgpu", drivers.note_for(amd, "amdgpu"))
        unsupported = system.Gpu("card2", 0x1234, 0x0001, "Unknown GPU", None, None)
        self.assertIn("Unrecognised", drivers.note_for(unsupported, None))


if __name__ == "__main__":
    unittest.main()
