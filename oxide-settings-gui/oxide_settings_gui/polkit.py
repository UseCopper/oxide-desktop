"""A polkit authentication agent for the settings window.

Oxide has no desktop polkit agent of its own. AccountsService, timedated and
pkexec all ask polkit for permission, and without an agent the authority can
only refuse. This registers an agent for the session and shows the question in
the settings window instead of turning "may I?" into an error toast.

The agent is exported on the *system* bus, because that is the connection the
authority calls back on. Authentication itself goes through
`PolkitAgent.Session`, which drives polkit's setuid helper; the authority only
accepts an authentication response from that helper, not from this process.
The password is passed to the helper and is never kept here.

If the session already has an agent (a full desktop usually does), registration
is refused and that agent keeps the job. Nothing here is fatal: the settings
window simply behaves as it did before.
"""

from __future__ import annotations

import os
import pwd
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Polkit", "1.0")
gi.require_version("PolkitAgent", "1.0")

from gi.repository import Gio, GLib, Gtk, Polkit
from gi.repository import PolkitAgent as PolkitAgentLib

from . import widgets

AUTHORITY = "org.freedesktop.PolicyKit1"
AUTHORITY_PATH = "/org/freedesktop/PolicyKit1/Authority"
AUTHORITY_INTERFACE = "org.freedesktop.PolicyKit1.Authority"
AGENT_PATH = "/org/oxide/Settings/PolkitAgent"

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
    """The kernel's start time for a process, which identifies it uniquely.

    Field 22 of `/proc/<pid>/stat`; the command name may contain spaces, so the
    split starts after the last `)`.
    """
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
    """The logind session the process belongs to, if it belongs to one."""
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
    def __init__(self, app: Gtk.Application) -> None:
        self.app = app
        self._dialog: widgets.Dialog | None = None
        self._entry: Gtk.PasswordEntry | None = None
        self._authenticate: Gtk.Button | None = None
        self._error: Gtk.Label | None = None
        self._identity: Polkit.Identity | None = None
        self._cookie: str | None = None
        self._session: PolkitAgentLib.Session | None = None
        self._pending_password: str | None = None
        self._request: tuple[str, int] | None = None
        self._invocation: Gio.DBusMethodInvocation | None = None
        self._pending: list[tuple[str, int, str, Gio.DBusMethodInvocation]] = []
        self._registration = 0
        self._subjects: list[tuple[str, dict]] = []
        self._system: Gio.DBusConnection | None = None

        # Tests and headless probes must not take over the real session's
        # authentication. This also gives an escape hatch if a session's own
        # agent is doing the job and a second one would only get in the way.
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

    # ------------------------------------------------------------- register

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
                # Another agent already owns this scope, or the authority does
                # not accept one from here. The existing agent still asks.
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
        # A process subject with start-time 0 is how polkit represents a caller
        # reached through a pidfd (which is what a service such as
        # AccountsService uses for its D-Bus caller). The real start-time covers
        # a direct process subject.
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

    @property
    def registered(self) -> bool:
        return bool(self._subjects)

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

    # ---------------------------------------------------------------- calls

    def _call(self, _connection, _sender, _path, _interface, method, params, invocation):
        if method == "BeginAuthentication":
            # The authority expects this call to stay open until the user is
            # done; it removes the authentication session as soon as we reply.
            # Returning early makes the helper's later response fail with
            # "No session for cookie".
            message = params.get_child_value(1).get_string()
            cookie = params.get_child_value(4).get_string()
            uid = self._first_user(params.get_child_value(5))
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
        for index in range(identities.n_children()):
            identity = identities.get_child_value(index)
            if identity.get_child_value(0).get_string() != "unix-user":
                continue
            try:
                uid = identity.get_child_value(1).lookup_value("uid")
                return int(uid.get_uint32())
            except (AttributeError, TypeError, ValueError):
                continue
        return None

    @staticmethod
    def _username(uid: int) -> str:
        try:
            return pwd.getpwuid(uid).pw_name
        except KeyError:
            return ""

    # --------------------------------------------------------------- dialog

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
        parent = self.app.get_active_window()

        dialog = widgets.Dialog(
            "Authentication Required",
            message or "Authentication is required to make this change.",
            parent,
        )
        dialog.set_default_size(460, 240)
        dialog.set_resizable(False)
        dialog.close_on_response = False

        if username:
            label = Gtk.Label(label=f"Password for {username}")
            label.set_xalign(0.0)
            label.add_css_class("field-label")
            dialog.add(label)

        entry = Gtk.PasswordEntry()
        entry.set_show_peek_icon(True)
        entry.set_hexpand(True)
        entry.set_sensitive(False)
        dialog.add(entry)

        error = Gtk.Label(label="")
        error.set_xalign(0.0)
        error.add_css_class("field-hint")
        dialog.add(error)

        dialog.add_response("cancel", "Cancel")
        authenticate = dialog.add_response("authenticate", "Authenticate", "suggested")
        authenticate.set_sensitive(False)
        dialog.set_default_response("authenticate")

        def submit() -> None:
            password = entry.get_text()
            if not password:
                return
            if self._session is None:
                # A previous attempt failed; a new helper session needs to be
                # started before this password can be handed to it.
                self._pending_password = password
                self._start_session()
            else:
                self._send(password)

        def answered(_dialog, response: str) -> None:
            if response == "cancel":
                self._cancel_current()
            elif response == "authenticate":
                submit()

        def closing(_window) -> bool:
            # Escape and the window close button mean "no" to the authority.
            if self._dialog is dialog:
                self._cancel_current()
            return False

        dialog.connect("response", answered)
        dialog.connect("close-request", closing)
        entry.connect("activate", lambda _entry: submit())

        self._dialog = dialog
        self._entry = entry
        self._error = error
        self._authenticate = authenticate
        self._identity = Polkit.UnixUser.new(uid)
        self._cookie = cookie
        self._session = None
        self._pending_password = None

        dialog.present()
        entry.grab_focus()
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

    def _send(self, password: str) -> None:
        if self._session is None:
            return
        if self._entry is not None:
            self._entry.set_sensitive(False)
        if self._authenticate is not None:
            self._authenticate.set_sensitive(False)
        if self._error is not None:
            self._error.set_text("")
        self._session.response(password)

    def _on_request(self, session, request: str, _echo_on: bool) -> None:
        if session is not self._session:
            return
        if self._entry is not None:
            text = (request or "").strip().rstrip(":")
            if text and text.casefold() != "password":
                self._entry.set_placeholder_text(text)
            self._entry.set_sensitive(True)
            self._entry.grab_focus()
        if self._authenticate is not None:
            self._authenticate.set_sensitive(True)
        if self._pending_password is not None:
            password = self._pending_password
            self._pending_password = None
            self._send(password)

    def _on_info(self, session, text: str) -> None:
        if session is self._session and self._error is not None and text:
            self._error.set_text(text)

    def _on_error(self, session, text: str) -> None:
        if session is self._session and self._error is not None and text:
            self._error.set_text(text)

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
            self._entry.set_sensitive(True)
            self._entry.set_text("")
            self._entry.grab_focus()
        if self._authenticate is not None:
            self._authenticate.set_sensitive(True)
        if self._error is not None:
            self._error.set_text("Authentication failed. Try again.")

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
        # Clear first so the window's close-request handler does not treat the
        # close we are causing as the user cancelling.
        self._dialog = None
        self._entry = None
        self._authenticate = None
        self._error = None
        self._identity = None
        self._cookie = None
        self._pending_password = None
        if dialog is not None:
            dialog.close()
