"""The session's polkit authentication agent.

Privileged work asks polkit, polkit asks the agent registered for the session,
and this is that agent: the panel draws the password prompt over everything,
with the keyboard to itself, so the application asking for the change never
owns a dialog of its own.

The password itself goes through libpolkit-agent's session helper — the same
setuid helper every desktop agent uses — through PyGObject; the panel only
draws the question and passes the answer along. The application's own GLib
context is iterated by the main loop in `app`, so the helper's signals arrive
while Qt is running.
"""

from __future__ import annotations

import os
import pwd
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import easings
from .surfaces import ShieldedSurface

AUTHORITY = "org.freedesktop.PolicyKit1"
AUTHORITY_PATH = "/org/freedesktop/PolicyKit1/Authority"
AUTHORITY_INTERFACE = "org.freedesktop.PolicyKit1.Authority"
AGENT_PATH = "/org/oxide/Panel/PolkitAgent"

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
        from gi.repository import Gio, GLib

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
    except Exception:  # noqa: BLE001 - no logind; the environment may know
        pass
    value = os.environ.get("XDG_SESSION_ID", "").strip()
    return value or None


def _username(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return ""


class AuthPrompt(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("AuthPlate")
        self.plate.setMinimumWidth(340)
        self.set_content(self.plate)
        self._agent: "PolkitAgent | None" = None
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(22, 20, 22, 20)
        outer.setSpacing(10)
        self.title = QLabel("Authentication Required", self.plate)
        self.title.setObjectName("AuthTitle")
        outer.addWidget(self.title)
        self.message = QLabel("", self.plate)
        self.message.setObjectName("AuthMessage")
        self.message.setWordWrap(True)
        outer.addWidget(self.message)
        self.user = QLabel("", self.plate)
        self.user.setObjectName("AuthUser")
        outer.addWidget(self.user)
        self.entry = QLineEdit(self.plate)
        self.entry.setObjectName("AuthEntry")
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("Password")
        self.entry.returnPressed.connect(self._submit)
        outer.addWidget(self.entry)
        self.error = QLabel("", self.plate)
        self.error.setObjectName("AuthError")
        self.error.setWordWrap(True)
        outer.addWidget(self.error)
        answers = QWidget(self.plate)
        line = QHBoxLayout(answers)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        self.cancel = QPushButton("Cancel", answers)
        self.cancel.setObjectName("DialogButton")
        self.cancel.setFlat(True)
        self.cancel.clicked.connect(self.cancel_prompt)
        self.authenticate = QPushButton("Authenticate", answers)
        self.authenticate.setObjectName("DialogButton")
        self.authenticate.setProperty("kind", "confirm")
        self.authenticate.setEnabled(False)
        self.authenticate.clicked.connect(self._submit)
        line.addWidget(self.cancel)
        line.addStretch(1)
        line.addWidget(self.authenticate)
        outer.addWidget(answers)

    def wants_keyboard(self) -> bool:
        return True

    def bind(self, agent: "PolkitAgent") -> None:
        self._agent = agent

    def show_request(self, uid: int, message: str) -> None:
        name = _username(uid)
        self.user.setText(f"Password for {name}" if name else "")
        self.message.setText(
            message or "Authentication is required to make this change."
        )
        self.error.setText("")
        self.entry.clear()
        self.entry.setEnabled(True)
        self.authenticate.setEnabled(False)
        self.plate.adjustSize()
        size = self.plate.sizeHint()
        # The old auth content had a 340px minimum inside 22px of plate padding.
        self.plate.setFixedWidth(max(384, size.width()))
        self.plate.adjustSize()
        window = self.panel.window_size()
        self.place(
            QPoint(
                (window.width() - self.plate.width()) // 2,
                (window.height() - self.plate.height()) // 2,
            )
        )
        self.show()
        self.raise_()
        self.panel.update_mask()
        self.fade_in(160)
        self.panel.tooltips_suppressed(True)
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)

    def close_prompt(self) -> None:
        if not self.isVisible():
            return
        self.panel.tooltips_suppressed(False)
        self._fade(self._effect.opacity(), 0.0, 160, easings.ease_in_out, on_done=self._hidden)

    def ready(self) -> None:
        self.entry.setEnabled(True)
        self.authenticate.setEnabled(True)
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)

    def failed(self, text: str) -> None:
        self.error.setText(text or "Authentication failed. Try again.")
        self.entry.setEnabled(True)
        self.entry.clear()
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_error(self, text: str) -> None:
        if text:
            self.error.setText(text.strip())

    def _submit(self) -> None:
        if self._agent is not None:
            self._agent.submit(self.entry.text())

    def cancel_prompt(self) -> None:
        if self._agent is not None:
            self._agent.cancel_current()

    def dismissed(self) -> None:
        self.cancel_prompt()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_prompt()
        event.accept()


class PolkitAgent:
    def __init__(self, panel) -> None:
        from gi.repository import Gio

        self.panel = panel
        self.prompt = AuthPrompt(panel, panel.driver, panel)
        self.prompt.bind(self)
        panel.auth = self.prompt
        panel.add_surface(self.prompt)
        self._session = None
        self._identity = None
        self._cookie: str | None = None
        self._invocation = None
        self._uid = 0
        self._pending_password: str | None = None
        self._pending: list[tuple[str, int, str, object]] = []
        self._subjects: list[tuple[str, dict]] = []
        self._system = None
        try:
            self._system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except Exception:  # noqa: BLE001 - no system bus, no agent
            return
        node = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION)
        self._system.register_object(AGENT_PATH, node.interfaces[0], self._call, None, None)
        self._register()

    # ------------------------------------------------------------ registration

    def _register(self) -> None:
        from gi.repository import Gio, GLib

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
            except Exception:  # noqa: BLE001 - another agent owns the session
                continue
            self._subjects.append(subject)

    def _subjects_for_self(self) -> list[tuple[str, dict]]:
        from gi.repository import GLib

        pid = os.getpid()
        subjects: list[tuple[str, dict]] = []
        session = _session_for_pid(pid)
        if session:
            subjects.append(("unix-session", {"session-id": GLib.Variant("s", session)}))
        subjects.append(
            ("unix-process", {"pid": GLib.Variant("u", pid), "start-time": GLib.Variant("t", 0)})
        )
        start = _process_start_time(pid)
        if start:
            subjects.append(
                (
                    "unix-process",
                    {"pid": GLib.Variant("u", pid), "start-time": GLib.Variant("t", start)},
                )
            )
        return subjects

    # ---------------------------------------------------------------- request

    def _call(self, _connection, _sender, _path, _interface, method, params, invocation):
        if method == "BeginAuthentication":
            from .app import debug

            debug(
                "polkit: authentication for "
                f"{params.get_child_value(1).get_string()!r}"
            )
            message = params.get_child_value(1).get_string()
            cookie = params.get_child_value(4).get_string()
            identities = params.get_child_value(5)
            uid = self._first_user(identities)
            if uid is None and self._has_group(identities):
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
    def _first_user(identities) -> int | None:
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
    def _has_group(identities) -> bool:
        for index in range(identities.n_children()):
            identity = identities.get_child_value(index)
            if identity.get_child_value(0).get_string() == "unix-group":
                return True
        return False

    def _next(self) -> None:
        if self._cookie is not None or not self._pending:
            return
        cookie, uid, message, invocation = self._pending.pop(0)
        self._cookie = cookie
        self._uid = uid
        self._invocation = invocation
        self._session = None
        self._pending_password = None
        self.prompt.show_request(uid, message)
        self._start_session()

    def _reply(self) -> None:
        invocation = self._invocation
        self._invocation = None
        if invocation is not None:
            invocation.return_value(None)

    def _start_session(self) -> None:
        from gi.repository import Polkit, PolkitAgent

        if self._cookie is None:
            return
        identity = Polkit.UnixUser.new(self._uid)
        session = PolkitAgent.Session.new(identity, self._cookie)
        self._identity = identity
        self._session = session
        session.connect("request", self._on_request)
        session.connect("show-info", self._on_info)
        session.connect("show-error", self._on_error)
        session.connect("completed", self._on_completed)
        session.initiate()

    def submit(self, password: str) -> None:
        if not password:
            return
        if self._session is None:
            # The helper before this one gave up; this attempt is a new session.
            self._pending_password = password
            self._start_session()
            return
        self._send(password)

    def _send(self, password: str) -> None:
        if self._session is None:
            return
        self.prompt.entry.setEnabled(False)
        self.prompt.authenticate.setEnabled(False)
        self.prompt.error.setText("")
        self._session.response(password)

    def _on_request(self, session, request: str, _echo_on: bool) -> None:
        if session is not self._session:
            return
        text = (request or "").strip().rstrip(":")
        if text and text.casefold() != "password":
            self.prompt.entry.setPlaceholderText(text)
        self.prompt.ready()
        if self._pending_password is not None:
            password = self._pending_password
            self._pending_password = None
            self._send(password)

    def _on_info(self, session, text: str) -> None:
        if session is self._session:
            self.prompt.show_error(text)

    def _on_error(self, session, text: str) -> None:
        if session is self._session:
            self.prompt.show_error(text)

    def _on_completed(self, session, gained: bool) -> None:
        if session is not self._session:
            return
        self._session = None
        self._identity = None
        if gained:
            self._finish()
            return
        self.prompt.failed("Authentication failed. Try again.")

    def _finish(self) -> None:
        # Answer the waiting application *before* dropping the invocation:
        # clearing it first made `_reply` a no-op, so polkit waited forever for
        # an authentication that had already succeeded.
        self._cookie = None
        self._reply()
        self.prompt.close_prompt()
        self._next()

    def cancel_current(self) -> None:
        session = self._session
        self._session = None
        self._cookie = None
        self._identity = None
        if session is not None:
            session.cancel()
        self._reply()
        self.prompt.close_prompt()
        self._next()

    def _cancel(self, cookie: str) -> None:
        remaining = []
        for item in self._pending:
            if item[0] == cookie:
                item[3].return_value(None)
            else:
                remaining.append(item)
        self._pending = remaining
        if self._cookie == cookie:
            self.cancel_current()


def install(panel) -> PolkitAgent | None:
    from .app import debug

    try:
        import gi

        gi.require_version("Polkit", "1.0")
        gi.require_version("PolkitAgent", "1.0")
    except Exception:  # noqa: BLE001 - no PyGObject or no polkit agent typelib
        return None
    try:
        agent = PolkitAgent(panel)
    except Exception as error:  # noqa: BLE001 - no agent is not a panel failure
        debug(f"polkit: no agent: {error}")
        return None
    debug(f"polkit: agent with {len(agent._subjects)} subject(s)")
    return agent
