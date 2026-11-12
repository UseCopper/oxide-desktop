"""A polkit authentication agent for the Qt settings window.

The D-Bus agent object and the PAM session helper are GObject-based (they are
not GTK); the prompt itself is a Qt dialog. The application pumps the default
GLib context alongside Qt so the helper's signals are delivered.
"""

from __future__ import annotations

import os
import pwd
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Polkit", "1.0")
gi.require_version("PolkitAgent", "1.0")

from gi.repository import Gio, GLib, Polkit
from gi.repository import PolkitAgent as PolkitAgentLib

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton

from . import widgets

AUTHORITY = "org.freedesktop.PolicyKit1"
AUTHORITY_PATH = "/org/freedesktop/PolicyKit1/Authority"
AUTHORITY_INTERFACE = "org.freedesktop.PolicyKit1.Authority"
AGENT_PATH = "/org/oxide/Settings/QtPolkitAgent"

INTROSPECTION = """
<node>
  <interface name="org.freedesktop.PolicyKit1.AuthenticationAgent">
    <method name="BeginAuthentication">
      <arg type="s" direction="in" name="action_id"/>
      <arg type="s" direction="in" name="message"/>
      <arg type="s" direction="in" name="icon_name"/>
      <arg type="a{ss}" direction="in" name="details"/>
      <arg type="s" direction="in" name="cookie"/>
      <arg type="a(sa{sv})" direction="in" name="identities"/>
    </method>
    <method name="CancelAuthentication">
      <arg type="s" direction="in" name="cookie"/>
    </method>
  </interface>
</node>
"""


def _process_start_time(pid: int) -> int | None:
    try:
        data = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    try:
        fields = data[data.rindex(")") + 2 :].split()
        return int(fields[19])
    except (ValueError, IndexError):
        return None


def _session_for_pid(pid: int) -> str | None:
    try:
        system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        reply = system.call_sync(
            "org.freedesktop.login1",
            "/org/freedesktop/login1",
            "org.freedesktop.login1.Manager",
            "GetSessionByPID",
            GLib.Variant("(u)", (pid,)),
            GLib.VariantType.new("(o)"),
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        path = str(reply.unpack()[0])
        return path.rsplit("/", 1)[-1] or None
    except GLib.Error:
        pass
    value = os.environ.get("XDG_SESSION_ID", "").strip()
    return value or None


class PolkitAgent:
    def __init__(self, app) -> None:
        self.app = app
        self._dialog: widgets.Dialog | None = None
        self._entry: QLineEdit | None = None
        self._error: QLabel | None = None
        self._authenticate: QPushButton | None = None
        self._identity: Polkit.Identity | None = None
        self._cookie: str | None = None
        self._session: PolkitAgentLib.Session | None = None
        self._pending_password: str | None = None
        self._request: tuple[str, int] | None = None
        self._invocation = None
        self._pending: list[tuple[str, int, str, object]] = []
        self._registration = 0
        self._subjects: list[tuple[str, dict]] = []
        self._system: Gio.DBusConnection | None = None

        if os.environ.get("OXIDE_SETTINGS_NO_POLKIT"):
            return
        try:
            self._system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error:
            return
        node = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION)
        self._registration = self._system.register_object(
            AGENT_PATH,
            node.interfaces[0],
            self._call,
            None,
            None,
        )
        self._register()

    def _register(self) -> None:
        if self._system is None:
            return
        for subject in self._subjects_for_self():
            try:
                self._system.call_sync(
                    AUTHORITY,
                    AUTHORITY_PATH,
                    AUTHORITY_INTERFACE,
                    "RegisterAuthenticationAgent",
                    GLib.Variant("((sa{sv})ss)", (subject, "C", AGENT_PATH)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                )
            except GLib.Error:
                continue
            self._subjects.append(subject)

    def _subjects_for_self(self) -> list[tuple[str, dict]]:
        pid = os.getpid()
        subjects: list[tuple[str, dict]] = []
        session = _session_for_pid(pid)
        if session:
            subjects.append(
                ("unix-session", {"session-id": GLib.Variant("s", session)})
            )
        subjects.append(
            (
                "unix-process",
                {
                    "pid": GLib.Variant("u", pid),
                    "start-time": GLib.Variant("t", 0),
                },
            )
        )
        start = _process_start_time(pid)
        if start:
            subjects.append(
                (
                    "unix-process",
                    {
                        "pid": GLib.Variant("u", pid),
                        "start-time": GLib.Variant("t", start),
                    },
                )
            )
        return subjects

    def close(self) -> None:
        self._pending.clear()
        self._cancel_current()
        if self._system is not None:
            for subject in self._subjects:
                try:
                    self._system.call_sync(
                        AUTHORITY,
                        AUTHORITY_PATH,
                        AUTHORITY_INTERFACE,
                        "UnregisterAuthenticationAgent",
                        GLib.Variant("((sa{sv})s)", (subject, AGENT_PATH)),
                        None,
                        Gio.DBusCallFlags.NONE,
                        -1,
                        None,
                    )
                except GLib.Error:
                    pass
        self._subjects.clear()
        if self._registration and self._system is not None:
            try:
                self._system.unregister_object(self._registration)
            except GLib.Error:
                pass
            self._registration = 0

    def _call(self, _connection, _sender, _path, _interface, method, params, invocation):
        if method == "BeginAuthentication":
            message = params.get_child_value(1).get_string()
            cookie = params.get_child_value(4).get_string()
            identities = params.get_child_value(5)
            uid = self._first_user(identities)
            if uid is None and self._has_group(identities):
                # An auth_admin action can offer only the administrator group.
                # The person at the keyboard is normally a member; prompt for
                # their own password rather than silently refusing.
                uid = os.getuid()
            if uid is None:
                invocation.return_value(None)
                return
            self._pending.append((cookie, uid, message, invocation))
            self._next()
        elif method == "CancelAuthentication":
            invocation.return_value(None)
            self._cancel(params.get_child_value(0).get_string())

    @staticmethod
    def _first_user(identities: GLib.Variant) -> int | None:
        fallback: int | None = None
        for index in range(identities.n_children()):
            identity = identities.get_child_value(index)
            if identity.get_child_value(0).get_string() != "unix-user":
                continue
            try:
                uid = int(identity.get_child_value(1).lookup_value("uid").get_uint32())
            except (AttributeError, TypeError, ValueError):
                continue
            if uid == os.getuid():
                return uid
            if fallback is None:
                fallback = uid
        return fallback

    @staticmethod
    def _has_group(identities: GLib.Variant) -> bool:
        for index in range(identities.n_children()):
            identity = identities.get_child_value(index)
            if identity.get_child_value(0).get_string() == "unix-group":
                return True
        return False

    @staticmethod
    def _username(uid: int) -> str:
        try:
            return pwd.getpwuid(uid).pw_name
        except KeyError:
            return ""

    def _next(self) -> None:
        if self._dialog is not None or not self._pending:
            return
        cookie, uid, message, invocation = self._pending.pop(0)
        self._request = (cookie, uid)
        self._invocation = invocation
        self._show(uid, cookie, message)

    def _reply(self) -> None:
        invocation = self._invocation
        self._invocation = None
        if invocation is not None:
            invocation.return_value(None)

    def _show(self, uid: int, cookie: str, message: str) -> None:
        username = self._username(uid)
        dialog = widgets.Dialog(
            "Authentication Required",
            message or "Authentication is required to make this change.",
            self.app.window,
        )
        dialog.setMinimumWidth(460)
        dialog.close_on_response = False

        if username:
            label = QLabel(f"Password for {username}")
            label.setObjectName("FieldLabel")
            dialog.add(label)

        entry = QLineEdit()
        entry.setEchoMode(QLineEdit.Password)
        entry.setPlaceholderText("Password")
        dialog.add(entry)

        error = QLabel("")
        error.setObjectName("FieldHint")
        error.setWordWrap(True)
        dialog.add(error)

        dialog.add_response("cancel", "Cancel")
        authenticate = dialog.add_response(
            "authenticate", "Authenticate", "suggested"
        )
        authenticate.setEnabled(False)
        dialog.set_default_response("authenticate")

        def submit() -> None:
            password = entry.text()
            if not password:
                return
            if self._session is None:
                self._pending_password = password
                self._start_session()
            else:
                self._send(password)

        def answered(response: str) -> None:
            if response == "cancel":
                self._cancel_current()
            elif response == "authenticate":
                submit()

        dialog.response.connect(answered)
        entry.returnPressed.connect(lambda: submit())
        self._dialog = dialog
        self._entry = entry
        self._error = error
        self._authenticate = authenticate
        self._identity = Polkit.UnixUser.new(uid)
        self._cookie = cookie
        self._session = None
        self._pending_password = None
        dialog.present()
        entry.setFocus()
        self._start_session()

    def _start_session(self) -> None:
        if self._identity is None or self._cookie is None:
            return
        session = PolkitAgentLib.Session.new(self._identity, self._cookie)
        self._session = session
        session.connect("request", self._on_request)
        session.connect("show-info", self._on_info)
        session.connect("show-error", self._on_error)
        session.connect("completed", self._on_completed)
        session.initiate()

    def _on_request(self, session, request: str, _echo_on: bool) -> None:
        if session is not self._session:
            return
        if self._entry is not None:
            text = (request or "").strip().rstrip(":")
            if text and text.casefold() != "password":
                self._entry.setPlaceholderText(text)
            self._entry.setEnabled(True)
            self._entry.setFocus()
        if self._authenticate is not None:
            self._authenticate.setEnabled(True)
        if self._pending_password is not None:
            password = self._pending_password
            self._pending_password = None
            self._send(password)

    def _send(self, password: str) -> None:
        if self._session is None:
            return
        if self._entry is not None:
            self._entry.setEnabled(False)
        if self._authenticate is not None:
            self._authenticate.setEnabled(False)
        if self._error is not None:
            self._error.setText("")
        self._session.response(password)

    def _on_info(self, session, text: str) -> None:
        if session is self._session and self._error is not None and text:
            self._error.setText(text)

    def _on_error(self, session, text: str) -> None:
        if session is self._session and self._error is not None and text:
            self._error.setText(text)

    def _on_completed(self, session, gained: bool) -> None:
        if session is not self._session:
            return
        self._session = None
        if self._dialog is None:
            return
        if gained:
            self._finish()
            return
        if self._entry is not None:
            self._entry.setEnabled(True)
            self._entry.clear()
            self._entry.setFocus()
        if self._authenticate is not None:
            self._authenticate.setEnabled(True)
        if self._error is not None:
            self._error.setText("Authentication failed. Try again.")

    def _finish(self) -> None:
        self._request = None
        self._session = None
        self._reply()
        self._close_dialog()
        self._next()

    def _cancel_current(self) -> None:
        self._request = None
        session = self._session
        self._session = None
        if session is not None:
            session.cancel()
        self._reply()
        self._close_dialog()
        self._next()

    def _cancel(self, cookie: str) -> None:
        remaining = []
        for item in self._pending:
            if item[0] == cookie:
                item[3].return_value(None)
            else:
                remaining.append(item)
        self._pending = remaining
        if self._request is not None and self._request[0] == cookie:
            self._cancel_current()

    def _close_dialog(self) -> None:
        dialog = self._dialog
        self._dialog = None
        self._entry = None
        self._error = None
        self._authenticate = None
        self._identity = None
        self._cookie = None
        self._pending_password = None
        if dialog is not None:
            dialog.accept()
