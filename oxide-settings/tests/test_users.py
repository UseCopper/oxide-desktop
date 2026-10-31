import shutil
import subprocess
import unittest
from unittest.mock import patch

from oxide_settings import users


class UsernameTests(unittest.TestCase):
    def test_ordinary_login_names_are_accepted(self):
        for name in ("ada", "grace_hopper", "_service", "a1-b"):
            self.assertEqual(users.validate_username(name), name)

    def test_names_that_would_break_a_login_name_are_refused(self):
        for name in ("", "Ada", "a b", "1ada", "ada!", "a" * 33):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    users.validate_username(name)

    def test_the_optional_whitespace_is_trimmed(self):
        self.assertEqual(users.validate_username("  ada  "), "ada")


class PasswordTests(unittest.TestCase):
    def test_an_empty_password_is_refused_before_a_helper_is_run(self):
        with self.assertRaises(ValueError):
            users.hash_password("")
        with self.assertRaises(ValueError):
            users.set_password("/org/freedesktop/Accounts/User1000", "")

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_a_password_becomes_a_sha512_crypt_hash_not_itself(self):
        hashed = users.hash_password("correct horse battery staple")
        self.assertTrue(hashed.startswith("$6$"))
        self.assertNotIn("correct horse battery staple", hashed)
        self.assertGreater(len(hashed), 20)

    def test_a_broken_openssl_falls_back_to_the_interpreters_crypt(self):
        failed = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="no")
        with (
            patch.object(users.subprocess, "run", return_value=failed),
            patch.object(users, "_crypt_fallback", return_value="$6$fallback") as fallback,
        ):
            self.assertEqual(users.hash_password("secret"), "$6$fallback")
        fallback.assert_called_once_with("secret")


class MutationTests(unittest.TestCase):
    """The D-Bus shapes, without a bus or a real account to experiment on."""

    class Reply:
        def __init__(self, value):
            self.value = value

        def unpack(self):
            return self.value

    def test_creating_a_user_sets_the_password_hash_and_the_type(self):
        reply = self.Reply(("/org/freedesktop/Accounts/User9999",))
        with (
            patch.object(users, "_bus", return_value=object()),
            patch.object(users.dbus, "call", return_value=reply) as call,
            patch.object(users, "hash_password", return_value="$6$the-hash"),
        ):
            path = users.create("ada", "Ada Lovelace", True, "secret")
        self.assertEqual(path, "/org/freedesktop/Accounts/User9999")
        created = call.call_args_list[0]
        self.assertEqual(created.args[4], "CreateUser")
        self.assertEqual(created.args[5], "(ssi)")
        self.assertEqual(created.args[6], ("ada", "Ada Lovelace", 1))
        password = call.call_args_list[1]
        self.assertEqual(password.args[4], "SetPassword")
        self.assertEqual(password.args[5], "(ss)")
        self.assertEqual(password.args[6], ("$6$the-hash", ""))

    def test_deleting_uses_the_uid_and_asks_for_the_home_directory(self):
        with (
            patch.object(users, "_bus", return_value=object()),
            patch.object(
                users,
                "_property",
                side_effect=lambda _bus, _path, name, default=None: {
                    "SystemAccount": False,
                    "Uid": 1001,
                }.get(name, default),
            ),
            patch.object(users.dbus, "call") as call,
            patch("os.getuid", return_value=1000),
        ):
            users.delete("/org/freedesktop/Accounts/User1001", True)
        deleted = call.call_args_list[0]
        self.assertEqual(deleted.args[2], users.ACCOUNTS_PATH)
        self.assertEqual(deleted.args[4], "DeleteUser")
        self.assertEqual(deleted.args[5], "(xb)")
        self.assertEqual(deleted.args[6], (1001, True))

    def test_the_account_you_are_using_is_not_deleted_or_locked(self):
        with (
            patch.object(users, "_bus", return_value=object()),
            patch.object(
                users,
                "_property",
                side_effect=lambda _bus, _path, name, default=None: {
                    "SystemAccount": False,
                    "Uid": 1000,
                }.get(name, default),
            ),
            patch("os.getuid", return_value=1000),
        ):
            with self.assertRaises(ValueError):
                users.delete("/org/freedesktop/Accounts/User1000")
            with self.assertRaises(ValueError):
                users.set_locked("/org/freedesktop/Accounts/User1000", True)

    def test_changing_a_password_sends_only_the_hash(self):
        with (
            patch.object(users, "_bus", return_value=object()),
            patch.object(users.dbus, "call") as call,
            patch.object(users, "hash_password", return_value="$6$new-hash"),
        ):
            users.set_password("/org/freedesktop/Accounts/User1001", "secret", "a hint")
        changed = call.call_args_list[0]
        self.assertEqual(changed.args[4], "SetPassword")
        self.assertEqual(changed.args[5], "(ss)")
        self.assertEqual(changed.args[6], ("$6$new-hash", "a hint"))


if __name__ == "__main__":
    unittest.main()
