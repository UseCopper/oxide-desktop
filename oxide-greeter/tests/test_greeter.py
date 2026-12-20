"""The greeter's greeting: greetd framing, the auth loop, and the plate."""

from __future__ import annotations

import gc
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
for package in ("oxide-greeter", "oxide-lock-qt", "oxide-settings", "oxide-theme-qt"):
    path = str(ROOT / package)
    if path not in sys.path:
        sys.path.insert(0, path)

from PySide6.QtWidgets import QApplication  # noqa: E402

from oxide_greeter import app as greeter  # noqa: E402
from oxide_greeter.greetd import (  # noqa: E402
    GreetdClient,
    GreetdError,
    encode_message,
    read_message,
)

_ENV_KEYS = (
    "HOME",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
    "OXIDE_GREETER_CONFIG",
)
_ENV_DIR = None
_ENV_SAVED: dict[str, str | None] = {}


def setUpModule() -> None:
    global _ENV_DIR, _ENV_SAVED
    _ENV_DIR = tempfile.TemporaryDirectory(prefix="oxide-greeter-tests-")
    root = Path(_ENV_DIR.name)
    _ENV_SAVED = {key: os.environ.get(key) for key in _ENV_KEYS}
    os.environ["HOME"] = str(root)
    for key, sub in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_CACHE_HOME", "cache"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
    ):
        path = root / sub
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)
    os.environ["OXIDE_GREETER_CONFIG"] = str(root / "greeter.conf")


def tearDownModule() -> None:
    global _ENV_DIR
    # Finish collecting Python widget wrappers before PySide walks its list.
    gc.collect()
    app = QApplication.instance()
    if app is not None:
        for widget in list(QApplication.allWidgets()):
            timer = getattr(widget, "_clock_timer", None)
            if timer is not None:
                try:
                    timer.stop()
                except RuntimeError:
                    pass
        app.processEvents()
    for key, value in _ENV_SAVED.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    _ENV_SAVED.clear()
    if _ENV_DIR is not None:
        _ENV_DIR.cleanup()
        _ENV_DIR = None


setup_module = setUpModule
teardown_module = tearDownModule


def immediate(function, emit) -> None:
    try:
        value = function()
    except Exception as error:  # noqa: BLE001 - mirrors the thread executor
        emit(False, error)
    else:
        emit(True, value)


class FakeClient:
    """A scripted greetd: each call pops the next response."""

    def __init__(self, responses=()):
        self.responses = list(responses)
        self.calls: list[tuple[str, tuple]] = []

    def _call(self, name: str, *args):
        self.calls.append((name, args))
        if not self.responses:
            raise AssertionError(f"unexpected greetd call: {name}{args}")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if callable(response):
            response = response()
        return response

    def create_session(self, username):
        return self._call("create_session", username)

    def post_auth_message_response(self, response):
        return self._call("post_auth_message_response", response)

    def start_session(self, command, environment):
        return self._call("start_session", command, environment)

    def cancel_session(self):
        return self._call("cancel_session")


class FrameTests(unittest.TestCase):
    def test_a_message_is_a_little_endian_length_then_json(self) -> None:
        frame = encode_message({"type": "cancel_session"})
        (length,) = struct.unpack("<I", frame[:4])
        self.assertEqual(length, len(frame) - 4)
        self.assertEqual(json.loads(frame[4:]), {"type": "cancel_session"})

    def test_requests_round_trip_over_a_socket(self) -> None:
        client_sock, server_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        seen: list[dict] = []

        def serve() -> None:
            try:
                for response in (
                    {"type": "auth_message", "auth_message_type": "secret", "auth_message": "Password:"},
                    {"type": "success"},
                    {"type": "success"},
                    {"type": "success"},
                ):
                    seen.append(read_message(server_sock))
                    server_sock.sendall(encode_message(response))
            finally:
                server_sock.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        client = GreetdClient(sock=client_sock)
        self.assertEqual(
            client.create_session("alice")["auth_message_type"], "secret"
        )
        self.assertEqual(client.post_auth_message_response("hunter2")["type"], "success")
        self.assertEqual(
            client.post_auth_message_response(None)["type"], "success"
        )
        self.assertEqual(
            client.start_session(
                ["/usr/bin/oxide-session"],
                ["XDG_SESSION_TYPE=wayland"],
            )["type"],
            "success",
        )
        client.close()
        thread.join(2.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(
            seen,
            [
                {"type": "create_session", "username": "alice"},
                {"type": "post_auth_message_response", "response": "hunter2"},
                {"type": "post_auth_message_response", "response": None},
                {
                    "type": "start_session",
                    "cmd": ["/usr/bin/oxide-session"],
                    "env": ["XDG_SESSION_TYPE=wayland"],
                },
            ],
        )

    def test_a_closed_socket_is_an_error(self) -> None:
        client_sock, server_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        server_sock.close()
        client = GreetdClient(sock=client_sock)
        with self.assertRaises(GreetdError):
            client.cancel_session()

    def test_no_socket_path_is_an_error_not_a_crash(self) -> None:
        client = GreetdClient(path="")
        with self.assertRaises(GreetdError):
            client.cancel_session()

    def test_oversized_and_malformed_replies_are_refused(self) -> None:
        for frame in (
            struct.pack("<I", 2 * 1024 * 1024),
            struct.pack("<I", 3) + b"not",
        ):
            client_sock, server_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            server_sock.sendall(frame)
            server_sock.close()
            client = GreetdClient(sock=client_sock)
            with self.assertRaises(GreetdError):
                client.cancel_session()


class Helpers(unittest.TestCase):
    def test_human_accounts_filter_system_users_and_keep_uid_order(self) -> None:
        entries = [
            SimpleNamespace(pw_name="root", pw_uid=0, pw_shell="/bin/bash"),
            SimpleNamespace(pw_name="bob", pw_uid=1001, pw_shell="/bin/bash"),
            SimpleNamespace(pw_name="alice", pw_uid=1000, pw_shell="/bin/zsh"),
            SimpleNamespace(pw_name="daemon", pw_uid=1002, pw_shell="/usr/sbin/nologin"),
            SimpleNamespace(pw_name="old", pw_uid=70000, pw_shell="/bin/bash"),
        ]
        with mock.patch.object(greeter.pwd, "getpwall", return_value=entries):
            self.assertEqual(greeter.human_users(), ["alice", "bob"])
            self.assertEqual(greeter.suggested_user(), "alice")

    def test_the_session_command_can_be_overridden_for_development(self) -> None:
        with mock.patch.dict(os.environ, {"OXIDE_GREETER_SESSION": "/tmp/test-session --flag"}, clear=False):
            self.assertEqual(
                greeter.session_command(), ["/tmp/test-session", "--flag"]
            )
        with mock.patch.dict(os.environ, {"OXIDE_GREETER_SESSION": ""}, clear=False):
            self.assertEqual(greeter.session_command(), ["/usr/bin/oxide-session"])

    def test_the_session_environment_sets_wayland_and_drops_the_socket(self) -> None:
        environment = greeter.session_environment(
            {
                "PATH": "/usr/bin",
                "LANG": "en_CA.UTF-8",
                "GREETD_SOCK": "/run/greetd/sock",
            }
        )
        values = dict(item.split("=", 1) for item in environment)
        self.assertEqual(values["XDG_SESSION_TYPE"], "wayland")
        self.assertEqual(values["XDG_CURRENT_DESKTOP"], "Oxide")
        self.assertEqual(values["XDG_SESSION_DESKTOP"], "oxide")
        self.assertEqual(values["LANG"], "en_CA.UTF-8")
        self.assertNotIn("GREETD_SOCK", values)

    def test_system_greeter_config_supplies_the_wallpaper_and_accent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            wallpaper = Path(directory) / "wallpaper.png"
            wallpaper.write_bytes(b"not really a png")
            config = Path(directory) / "greeter.conf"
            config.write_text(
                f"wallpaper = {wallpaper}\nwallpaper-mode = fit\naccent = 3F8CFF\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"OXIDE_GREETER_CONFIG": str(config)}):
                self.assertEqual(
                    greeter.wallpaper_settings(), (str(wallpaper), "fit")
                )
                self.assertEqual(greeter.accent_hex(), "#3f8cff")
            with mock.patch.dict(os.environ, {"OXIDE_GREETER_CONFIG": str(config)}), \
                    mock.patch.object(greeter.lock_ui, "_settings_values", return_value={}):
                self.assertEqual(greeter.accent_hex(), "#3f8cff")


class PlateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def window(self, client: FakeClient | None = None, users=("alice",)) -> greeter.GreeterWindow:
        window = greeter.GreeterWindow(
            client=client or FakeClient(),
            screens=QApplication.screens(),
            users=list(users),
            executor=immediate,
            restart=lambda: True,
            power_off=lambda: True,
        )
        return window

    def test_the_user_is_prefilled_and_the_arrow_signs_in(self) -> None:
        window = self.window()
        self.assertEqual(window.username.text(), "alice")
        self.assertEqual(window.entry.echoMode(), greeter.QLineEdit.EchoMode.Password)
        self.assertEqual(window.entry.placeholderText(), "Password")
        self.assertEqual(window.button.toolTip(), "Sign In")
        self.assertTrue(window.date_label.text())
        self.assertTrue(window.time_label.text())

    def test_an_empty_username_is_not_sent(self) -> None:
        client = FakeClient()
        window = self.window(client)
        window.username.setText("")
        window.entry.setText("hunter2")
        window.submit()
        self.assertEqual(client.calls, [])
        self.assertEqual(window.message.text(), "Enter your username.")
        self.assertTrue(window.username.isEnabled())

    def test_username_and_password_can_be_entered_in_one_go(self) -> None:
        client = FakeClient(
            [
                {"type": "auth_message", "auth_message_type": "secret", "auth_message": "Password:"},
                {"type": "success"},
                {"type": "success"},
            ]
        )
        window = self.window(client)
        window.entry.setText("hunter2")
        window._leave = mock.Mock()
        window.submit()
        names = [name for name, _args in client.calls]
        self.assertEqual(
            names, ["create_session", "post_auth_message_response", "start_session"]
        )
        self.assertEqual(client.calls[0][1], ("alice",))
        self.assertEqual(client.calls[1][1], ("hunter2",))
        command, environment = client.calls[2][1]
        self.assertEqual(command, ["/usr/bin/oxide-session"])
        values = dict(item.split("=", 1) for item in environment)
        self.assertEqual(values["XDG_SESSION_TYPE"], "wayland")
        self.assertTrue(window._started)
        window._leave.assert_called_once()
        self.assertFalse(window.username.isEnabled())
        self.assertFalse(window.entry.isEnabled())

    def test_a_username_only_submit_asks_for_the_password_before_sending(self) -> None:
        client = FakeClient(
            [
                {"type": "auth_message", "auth_message_type": "secret", "auth_message": "Password:"},
                {"type": "success"},
                {"type": "success"},
            ]
        )
        window = self.window(client)
        window.entry.clear()
        window._leave = mock.Mock()
        window.submit()
        self.assertEqual(
            client.calls, [("create_session", ("alice",))]
        )
        self.assertFalse(window.username.isEnabled())
        self.assertTrue(window.entry.isEnabled())
        self.assertEqual(window.entry.echoMode(), greeter.QLineEdit.EchoMode.Password)
        self.assertEqual(window.message.text(), "Password:")
        self.assertEqual(window.button.toolTip(), "Continue")
        window.entry.setText("hunter2")
        window.submit()
        self.assertEqual(
            [name for name, _ in client.calls],
            ["create_session", "post_auth_message_response", "start_session"],
        )
        self.assertTrue(window._started)

    def test_a_visible_prompt_is_not_filled_with_the_password(self) -> None:
        client = FakeClient(
            [
                {"type": "auth_message", "auth_message_type": "visible", "auth_message": "One-time code:"},
                {"type": "auth_message", "auth_message_type": "secret", "auth_message": "Password:"},
                {"type": "success"},
                {"type": "success"},
            ]
        )
        window = self.window(client)
        window.entry.setText("hunter2")
        window._leave = mock.Mock()
        window.submit()
        # The visible prompt awaits an answer instead of receiving the password.
        self.assertEqual(
            client.calls, [("create_session", ("alice",))]
        )
        self.assertEqual(window.entry.echoMode(), greeter.QLineEdit.EchoMode.Normal)
        self.assertEqual(window.entry.placeholderText(), "Response")
        self.assertEqual(window.message.text(), "One-time code:")
        window.entry.setText("123456")
        window.submit()
        # And the next prompt, secret, waits for its own answer too.
        self.assertEqual(
            [name for name, _ in client.calls],
            ["create_session", "post_auth_message_response"],
        )
        self.assertEqual(client.calls[1][1], ("123456",))
        self.assertEqual(window.entry.echoMode(), greeter.QLineEdit.EchoMode.Password)
        self.assertEqual(window.message.text(), "Password:")
        window.entry.setText("hunter2")
        window.submit()
        self.assertTrue(window._started)

    def test_information_messages_are_acknowledged_with_null(self) -> None:
        client = FakeClient(
            [
                {"type": "auth_message", "auth_message_type": "info", "auth_message": "Account expires soon"},
                {"type": "auth_message", "auth_message_type": "secret", "auth_message": "Password:"},
            ]
        )
        window = self.window(client)
        window.entry.clear()
        window.submit()
        self.assertEqual(
            client.calls,
            [
                ("create_session", ("alice",)),
                ("post_auth_message_response", (None,)),
            ],
        )
        self.assertEqual(window.message.text(), "Password:")

    def test_a_wrong_password_returns_to_the_form_with_the_user_kept(self) -> None:
        client = FakeClient(
            [
                {"type": "auth_message", "auth_message_type": "secret", "auth_message": "Password:"},
                {"type": "error", "error_type": "auth_error", "description": ""},
                {"type": "success"},
            ]
        )
        window = self.window(client)
        window.entry.setText("wrong")
        window.submit()
        self.assertEqual(
            [name for name, _ in client.calls],
            ["create_session", "post_auth_message_response", "cancel_session"],
        )
        self.assertFalse(window._in_session)
        self.assertTrue(window.username.isEnabled())
        self.assertTrue(window.entry.isEnabled())
        self.assertEqual(window.username.text(), "alice")
        self.assertEqual(window.entry.text(), "")
        self.assertEqual(window.message.text(), "Incorrect password.")
        self.assertEqual(window.entry.echoMode(), greeter.QLineEdit.EchoMode.Password)
        self.assertEqual(window.button.toolTip(), "Sign In")

    def test_a_greetd_error_description_is_shown(self) -> None:
        client = FakeClient(
            [
                {"type": "error", "error_type": "auth_error", "description": "Account locked"},
                {"type": "success"},
            ]
        )
        window = self.window(client)
        window.entry.setText("hunter2")
        window.submit()
        self.assertEqual(window.message.text(), "Account locked")
        self.assertTrue(window.username.isEnabled())
        self.assertEqual(client.calls[-1][0], "cancel_session")

    def test_a_start_session_failure_returns_to_the_form(self) -> None:
        client = FakeClient(
            [
                {"type": "auth_message", "auth_message_type": "secret", "auth_message": "Password:"},
                {"type": "success"},
                {"type": "error", "error_type": "error", "description": "No session"},
                {"type": "success"},
            ]
        )
        window = self.window(client)
        window.entry.setText("hunter2")
        window.submit()
        self.assertFalse(window._started)
        self.assertFalse(window._in_session)
        self.assertTrue(window.username.isEnabled())
        self.assertTrue(window.entry.isEnabled())
        self.assertEqual(window.message.text(), "No session")
        self.assertEqual(client.calls[-1][0], "cancel_session")

    def test_an_unreachable_login_service_keeps_the_form_up(self) -> None:
        client = FakeClient([GreetdError("connection refused")])
        window = self.window(client)
        window.entry.setText("hunter2")
        window.submit()
        self.assertEqual(window.message.text(), "Could not reach the login service.")
        self.assertTrue(window.username.isEnabled())
        self.assertTrue(window.entry.isEnabled())
        # The failed attempt is cleared before the next one can start.
        self.assertEqual(client.calls[-1][0], "cancel_session")
        self.assertEqual(client.calls[-1][1], ())

    def test_the_greeter_cannot_be_closed_until_a_session_starts(self) -> None:
        window = self.window()
        window.show()
        window.close()
        self.assertTrue(window.isVisible())
        window._started = True
        window.close()
        self.assertFalse(window.isVisible())

    def test_the_plate_paints_a_surface_of_its_own(self) -> None:
        from PySide6.QtGui import QImage

        window = self.window()
        image = QImage(40, 40, QImage.Format.Format_ARGB32)
        image.fill(0)
        window.resize(40, 40)
        window.render(image)
        colour = image.pixelColor(20, 20)
        self.assertEqual((colour.red(), colour.green(), colour.blue()), (0, 0, 0))
        self.assertGreaterEqual(colour.alpha(), 1)


class PowerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = QApplication.instance() or QApplication([])

    def test_power_asks_first_and_then_calls_logind(self) -> None:
        called: list[str] = []
        bar = greeter.PowerBar(
            restart=lambda: called.append("restart") or True,
            power_off=lambda: called.append("shutdown") or True,
        )
        self.assertTrue(bar.question.isHidden())
        bar.restart.click()
        self.assertEqual(bar.question.text(), "Restart the computer?")
        self.assertEqual(bar.confirm.text(), "Restart")
        bar.confirm.click()
        self.assertEqual(called, ["restart"])
        self.assertEqual(bar.question.text(), "Restarting...")

    def test_cancel_goes_back_to_the_two_buttons(self) -> None:
        bar = greeter.PowerBar(restart=lambda: True, power_off=lambda: True)
        bar.shutdown.click()
        self.assertTrue(bar.restart.isHidden())
        bar.cancel.click()
        self.assertTrue(bar.question.isHidden())
        self.assertFalse(bar.restart.isHidden())
        self.assertFalse(bar.shutdown.isHidden())

    def test_a_refused_power_call_says_so(self) -> None:
        bar = greeter.PowerBar(
            restart=lambda: False,
            power_off=lambda: False,
        )
        bar.shutdown.click()
        bar.confirm.click()
        self.assertEqual(bar.question.text(), "Could not shut down.")
        self.assertEqual(bar.cancel.text(), "Back")
        bar.cancel.click()
        self.assertTrue(bar.question.isHidden())


if __name__ == "__main__":
    unittest.main()
