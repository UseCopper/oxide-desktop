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

    def test_the_key_management_follows_the_access_points_flags(self):
        self.assertEqual(network.security_name(False, 0, 0), "open")
        self.assertEqual(
            network.security_name(True, network.KEY_MGMT_PSK, 0), "wpa-psk"
        )
        self.assertEqual(
            network.security_name(True, 0, network.KEY_MGMT_SAE), "sae"
        )
        # A WPA3 transition network accepts WPA2, which is the profile every
        # client in the pair understands.
        self.assertEqual(
            network.security_name(
                True,
                network.KEY_MGMT_PSK,
                network.KEY_MGMT_SAE | network.KEY_MGMT_PSK,
            ),
            "wpa-psk",
        )
        self.assertEqual(
            network.security_name(True, 0, network.KEY_MGMT_OWE), "owe"
        )
        self.assertEqual(
            network.security_name(True, network.KEY_MGMT_802_1X, 0), "wpa-eap"
        )
        self.assertEqual(network.security_name(True, 0, 0), "wep")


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

    def test_an_update_uses_the_installed_package_names_and_one_version(self):
        def package(name, version, installed, package_id):
            return drivers.DriverPackage(
                name=name,
                version=version,
                arch="x86_64",
                repo="updates",
                installed=installed,
                package_id=package_id,
                summary="",
            )

        packages = [
            package("akmod-nvidia", "3:610.57.04-1.fc44", True, "old-akmod"),
            package("xorg-x11-drv-nvidia", "3:610.57.04-1.fc44", True, "old-xorg"),
            package("akmod-nvidia", "3:615.71.09-3.fc44", False, "new-akmod"),
            package("xorg-x11-drv-nvidia", "3:615.71.09-3.fc44", False, "new-xorg"),
            package("nvidia-open", "3:615.71.09-3.fc44", False, "unrelated"),
        ]
        summary = drivers.update_summary(packages)
        self.assertTrue(summary.available)
        self.assertEqual(summary.installed_version, "610.57.04-1.fc44")
        self.assertEqual(summary.target_version, "615.71.09-3.fc44")
        self.assertEqual(set(summary.package_ids), {"new-akmod", "new-xorg"})

        current = drivers.update_summary(
            [
                package("akmod-nvidia", "3:610.57.04-1.fc44", True, "old"),
                package("akmod-nvidia", "3:610.57.04-1.fc44", False, "same"),
            ]
        )
        self.assertFalse(current.available)
        self.assertEqual(current.installed_version, "610.57.04-1.fc44")
        self.assertIsNone(current.target_version)

        self.assertFalse(drivers.update_summary([package("nvidia", "1", False, "x")]).available)


class UpdateGroupTests(unittest.TestCase):
    def package(self, name, summary="", version="2"):
        return drivers.UpdatePackage(
            name=name,
            version=version,
            arch="x86_64",
            repo="updates",
            package_id=f"{name};{version};x86_64;updates",
            summary=summary,
            info=4,
        )

    def test_gpu_packages_stay_with_their_gpu(self):
        nvidia = system.Gpu("card0", 0x10DE, 0x2482, "NVIDIA", "nvidia", "nvidia")
        amd = system.Gpu("card1", 0x1002, 0x73FF, "AMD", "amdgpu", "amdgpu")
        groups = drivers.group_updates(
            [nvidia, amd],
            [
                self.package("nvidia-driver", "NVIDIA driver"),
                self.package("mesa-dri-drivers", "Mesa drivers"),
                self.package("iwlwifi-firmware", "Intel Wi-Fi firmware"),
                self.package("bluez", "Bluetooth stack"),
                self.package("firefox", "Web browser"),
            ],
        )
        self.assertEqual([gpu.vendor for gpu, _ in groups.gpus], ["NVIDIA", "AMD"])
        self.assertEqual(
            [package.name for package in groups.gpus[0][1]], ["nvidia-driver"]
        )
        self.assertEqual(
            [package.name for package in groups.gpus[1][1]], ["mesa-dri-drivers"]
        )
        self.assertEqual(
            [(section, [p.name for p in items]) for section, items in groups.drivers],
            [
                ("Wi-Fi", ["iwlwifi-firmware"]),
                ("Bluetooth", ["bluez"]),
            ],
        )
        self.assertEqual([package.name for package in groups.packages], ["firefox"])
        self.assertEqual(groups.count, 5)

    def test_mesa_is_installed_once_when_two_cards_share_it(self):
        first = system.Gpu("card0", 0x1002, 0x73FF, "AMD", "amdgpu", "amdgpu")
        second = system.Gpu("card1", 0x1002, 0x73FF, "AMD", "amdgpu", "amdgpu")
        groups = drivers.group_updates(
            [first, second], [self.package("mesa-dri-drivers", "Mesa")]
        )
        self.assertEqual(len(groups.gpus), 2)
        self.assertEqual(len(groups.all_ids), 1)

    def test_unknown_driver_packages_are_general_packages(self):
        self.assertIsNone(drivers.driver_category(self.package("firefox", "Browser")))
        self.assertEqual(
            drivers.driver_category(self.package("something", "Wi-Fi driver")),
            "Wi-Fi",
        )

    def test_packagekit_exit_codes_are_explained(self):
        self.assertIn("not authorized", drivers._exit_message(13))
        self.assertIn("code 99", drivers._exit_message(99))


if __name__ == "__main__":
    unittest.main()
