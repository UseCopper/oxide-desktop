"""Desktop notifications: the standard D-Bus service, and the cards it shows.

Every toolkit already speaks ``org.freedesktop.Notifications``, so this is not
a protocol of our own: it is that one, with the part that can be shown
implemented — text with markup, the app's icon, actions, and timeouts. The
cards are Qt widgets on the panel's own window, under the bar and against the
right edge, and the panel's input mask grows over them so they can be clicked
without turning the rest of the screen into a wall.

The name is only taken if the session has no notification daemon already. A
GNOME or KDE session has one, and a panel running inside it as a guest must not
take the session's notifications away from the shell that owns the screen.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from PySide6.QtCore import QObject, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import desktop, images, sound
from .animation import Animate

NAME = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
INTERFACE = "org.freedesktop.Notifications"

WIDTH = 360
MARGIN = 12
GAP = 8
FADE_MS = 140
DEFAULT_TIMEOUT_MS = 5000
MAX_VISIBLE = 4
FALLBACK_ICON = "dialog-information-symbolic"

INTROSPECTION = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="Notify">
      <arg type="s" direction="in" name="app_name"/>
      <arg type="u" direction="in" name="replaces_id"/>
      <arg type="s" direction="in" name="app_icon"/>
      <arg type="s" direction="in" name="summary"/>
      <arg type="s" direction="in" name="body"/>
      <arg type="as" direction="in" name="actions"/>
      <arg type="a{{sv}}" direction="in" name="hints"/>
      <arg type="i" direction="in" name="expire_timeout"/>
      <arg type="u" direction="out" name="id"/>
    </method>
    <method name="CloseNotification">
      <arg type="u" direction="in" name="id"/>
    </method>
    <method name="GetCapabilities">
      <arg type="as" direction="out" name="capabilities"/>
    </method>
    <method name="GetServerInformation">
      <arg type="s" direction="out" name="name"/>
      <arg type="s" direction="out" name="vendor"/>
      <arg type="s" direction="out" name="version"/>
      <arg type="s" direction="out" name="spec_version"/>
    </method>
    <signal name="NotificationClosed">
      <arg type="u" name="id"/>
      <arg type="u" name="reason"/>
    </signal>
    <signal name="ActionInvoked">
      <arg type="u" name="id"/>
      <arg type="s" name="action_key"/>
    </signal>
  </interface>
</node>
"""


@dataclass
class Card:
    id: int
    frame: QFrame | None = None
    timer: QTimer | None = None
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    expires_at: float = 0.0
    remaining: float = 0.0
    closing: bool = False


class NotificationStack(QWidget):
    """The column of cards under the bar."""

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.setObjectName("NotificationStack")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFixedWidth(WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(GAP)
        self.column.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.hide()

    def region(self) -> QRect:
        return self.geometry()

    def place(self) -> None:
        parent = self.window.size()
        bar = self.window.bar_rect()
        if self.window.panel_position == "bottom":
            height = self.height()
            y = bar.top() - MARGIN - height
        else:
            y = bar.bottom() + 1 + MARGIN
        self.move(parent.width() - WIDTH - MARGIN, y)
        self.adjustSize()

    def refresh_geometry(self) -> None:
        # The width is the cards' (fixed); the height is whatever they need,
        # and a wrapped body is what decides it. Each card is sized first, at
        # the width it will actually have, so its labels wrap where they will
        # be drawn and the stack is the sum of what that came to.
        height = 0
        cards = 0
        for index in range(self.column.count()):
            widget = self.column.itemAt(index).widget()
            if widget is None:
                continue
            widget.setFixedWidth(WIDTH)
            widget.adjustSize()
            height += widget.height()
            cards += 1
        if cards > 1:
            height += GAP * (cards - 1)
        self.setFixedHeight(height)
        self.place()
        self.window.update_mask()

    def add(self, frame: QFrame) -> None:
        self.column.insertWidget(0, frame)
        self.show()
        self.refresh_geometry()

    def remove(self, frame: QFrame) -> None:
        self.column.removeWidget(frame)
        frame.deleteLater()
        if self.column.count() == 0:
            self.hide()
        self.refresh_geometry()


class NotificationServer:
    def __init__(self, window: NotificationStack, connection) -> None:
        self.stack = window
        self.connection = connection
        self.node = None
        self.next_id = 1
        self.active: dict[int, Card] = {}
        self.owns_name = False

    # ------------------------------------------------------------- D-Bus side

    def register(self) -> None:
        from gi.repository import Gio

        try:
            node = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION)
        except Exception:  # noqa: BLE001 - our own XML; a broken one is a bug
            return
        self.node = node
        self.connection.register_object(
            PATH,
            node.interfaces[0],
            self._call,
            None,
            None,
        )
        Gio.bus_own_name_on_connection(
            self.connection,
            NAME,
            Gio.BusNameOwnerFlags.ALLOW_REPLACEMENT,
            self._acquired,
            self._lost,
        )

    def _acquired(self, *_args) -> None:
        from .app import debug

        debug("notifications: the name is ours")
        self.owns_name = True

    def _lost(self, *_args) -> None:
        self.owns_name = False
        for card in list(self.active.values()):
            self._forget(card.id)

    def _call(self, _connection, _sender, _path, _interface, method, parameters, invocation):
        from gi.repository import GLib

        if method == "Notify":
            try:
                (
                    app_name,
                    replaces_id,
                    app_icon,
                    summary,
                    body,
                    actions,
                    hints,
                    expire_timeout,
                ) = parameters.unpack()
                identifier = self.notify(
                    app_name,
                    int(replaces_id),
                    app_icon,
                    summary,
                    body,
                    list(actions),
                    dict(hints),
                    int(expire_timeout),
                )
            except Exception as error:  # noqa: BLE001 - a caller must not be left waiting
                from .app import debug

                debug(f"notification: malformed call: {error}")
                identifier = 0
            invocation.return_value(GLib.Variant("(u)", (identifier,)))
        elif method == "CloseNotification":
            try:
                (identifier,) = parameters.unpack()
                self.close(int(identifier), 3)
            except Exception:  # noqa: BLE001
                pass
            invocation.return_value(None)
        elif method == "GetCapabilities":
            invocation.return_value(
                GLib.Variant(
                    "(as)",
                    (
                        [
                            "body",
                            "body-markup",
                            "actions",
                            "icon-static",
                            "persistence",
                        ],
                    ),
                )
            )
        elif method == "GetServerInformation":
            invocation.return_value(
                GLib.Variant("(ssss)", ("oxide-desktop", "Oxide", "0.1", "1.2"))
            )
        else:
            invocation.return_value(None)

    def _emit(self, signal: str, parameters) -> None:
        try:
            self.connection.emit_signal(None, PATH, INTERFACE, signal, parameters)
        except Exception:  # noqa: BLE001 - the bus went away; cards follow
            pass

    # ------------------------------------------------------------- cards side

    def notify(
        self,
        app_name,
        replaces_id,
        app_icon,
        summary,
        body,
        actions,
        hints,
        expire_timeout,
    ) -> int:
        from gi.repository import GLib

        # A replacement takes over the id it replaces, exactly as the old panel
        # did; a client that remembers the id it was given can still close it.
        if replaces_id and replaces_id in self.active:
            self._forget(replaces_id)
            identifier = replaces_id
        else:
            identifier = self.next_id
            self.next_id = identifier + 1 if identifier != 0xFFFFFFFF else 1

        # Do Not Disturb silences the banner and its sound; the caller still
        # receives a real id so it can replace or close it without error.
        try:
            from oxide_settings import quick as quick_settings

            if quick_settings.do_not_disturb():
                return identifier
        except Exception:  # noqa: BLE001 - a missing config never blocks notices
            pass

        urgency = 1
        if "urgency" in hints:
            try:
                urgency = int(hints["urgency"].unpack())
            except Exception:  # noqa: BLE001
                urgency = 1

        icon = self._icon(hints, app_icon, app_name)
        from .app import debug

        debug(f"notification {identifier}: {summary!r} icon={icon}")
        card = Card(identifier)
        frame = self._build_card(card, app_name, icon, summary, body, actions, urgency)
        card.frame = frame
        self.active[identifier] = card
        self.stack.add(frame)
        self._fade_in(frame)

        timeout = expire_timeout
        if timeout == -1:
            timeout = DEFAULT_TIMEOUT_MS
        elif timeout < 0:
            timeout = DEFAULT_TIMEOUT_MS
        card.timeout_ms = timeout
        if timeout > 0:
            self._arm(card, timeout / 1000.0)

        suppress = "suppress-sound" in hints and _unpack_bool(hints["suppress-sound"])
        if not suppress:
            chime = "Bell" if _string(hints.get("sound-name")) == "bell" else "Notify"
            sound.play(chime)

        # A stack is a glance, not a history: the oldest goes. `close` removes
        # it from `active` immediately, so this loop cannot walk a card that is
        # still fading and close everything behind it.
        while len(self.active) > MAX_VISIBLE:
            oldest = next(iter(self.active.values()), None)
            if oldest is None:
                break
            self.close(oldest.id, 4)
        return identifier

    def _build_card(
        self,
        card: Card,
        app_name: str,
        icon: str,
        summary: str,
        body: str,
        actions: list,
        urgency: int,
    ) -> QFrame:
        frame = QFrame(self.stack)
        frame.setObjectName("Notification")
        frame.setProperty("critical", urgency >= 2)
        frame.setFixedWidth(WIDTH)
        frame.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)

        outer = QVBoxLayout(frame)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)

        header = QWidget(frame)
        top = QHBoxLayout(header)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        icon_label = QLabel(header)
        icon_label.setPixmap(images.icon_pixmap(icon, 24))
        icon_label.setFixedSize(24, 24)
        top.addWidget(icon_label)
        app = QLabel(app_name, header)
        app.setObjectName("NotificationApp")
        app.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        top.addWidget(app, 1)
        close = QPushButton(header)
        close.setObjectName("NotificationClose")
        close.setFlat(True)
        close.setIcon(QIcon(images.asset_pixmap("close.svg", 12)))
        close.setIconSize(QSize(12, 12))
        close.setToolTip("Dismiss")
        close.clicked.connect(lambda: self.close(card.id, 2))
        top.addWidget(close)
        outer.addWidget(header)

        if summary:
            label = QLabel(frame)
            label.setObjectName("NotificationSummary")
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(_rich(summary))
            label.setMaximumHeight(label.fontMetrics().lineSpacing() * 2 + 4)
            outer.addWidget(label)
        if body:
            label = QLabel(frame)
            label.setObjectName("NotificationBody")
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(_rich(body))
            label.setMaximumHeight(label.fontMetrics().lineSpacing() * 5 + 4)
            outer.addWidget(label)

        visible = [
            (key, label)
            for key, label in zip(actions[0::2], actions[1::2])
            if key != "default"
        ]
        default = "default" in actions[0::2]
        if visible:
            row = QWidget(frame)
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 2, 0, 0)
            line.setSpacing(6)
            for key, label in visible:
                button = QPushButton(label, row)
                button.setObjectName("NotificationAction")
                button.setFlat(True)
                button.clicked.connect(
                    lambda _checked=False, k=key: self._action(card.id, k)
                )
                line.addWidget(button)
            line.addStretch(1)
            outer.addWidget(row)
        if default:
            frame.setCursor(Qt.CursorShape.ArrowCursor)
            frame.mousePressEvent = lambda event, i=card.id: self._default_clicked(event, i)

        hover = _Hover(frame, lambda paused: self._hover(card, paused))
        frame.installEventFilter(hover)
        frame._hover_filter = hover  # keep it alive with the widget
        return frame

    def _default_clicked(self, event, identifier: int) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._action(identifier, "default")

    def _action(self, identifier: int, key: str) -> None:
        from gi.repository import GLib

        card = self.active.get(identifier)
        if card is None:
            return
        self._emit("ActionInvoked", GLib.Variant("(us)", (identifier, key)))
        self.close(identifier, 2)

    def _icon(self, hints: dict, app_icon: str, app_name: str) -> str:
        for key in ("image-path", "image_path"):
            value = _string(hints.get(key))
            if value:
                return _strip_uri(value)
        if app_icon:
            return _strip_uri(app_icon)
        entry = _string(hints.get("desktop-entry"))
        if entry:
            return desktop.icon(entry)
        return FALLBACK_ICON

    # ------------------------------------------------------------- lifecycle

    def _arm(self, card: Card, seconds: float) -> None:
        card.expires_at = time.monotonic() + seconds
        card.remaining = seconds
        if card.timer is None:
            card.timer = QTimer(self.stack)
            card.timer.setSingleShot(True)
            card.timer.timeout.connect(lambda i=card.id: self.close(i, 1))
        card.timer.start(max(1, int(seconds * 1000)))

    def _hover(self, card: Card, paused: bool) -> None:
        if card.timer is None or card.closing:
            return
        if paused:
            remaining = max(0.0, card.expires_at - time.monotonic())
            card.remaining = remaining
            card.timer.stop()
        else:
            if card.timeout_ms > 0 and card.remaining > 0:
                self._arm(card, card.remaining)

    def _fade_in(self, frame: QFrame) -> None:
        effect = QGraphicsOpacityEffect(frame)
        effect.setOpacity(0.0)
        frame.setGraphicsEffect(effect)
        Animate(
            self.stack.window.driver,
            FADE_MS,
            lambda value: value,
            effect.setOpacity,
            on_done=lambda: frame.setGraphicsEffect(None),
        )

    def close(self, identifier: int, reason: int) -> None:
        from gi.repository import GLib

        # Take it out of `active` now, not when the fade ends: the count is what
        # decides which cards are too many, and a card already leaving must not
        # keep making the next one look like the oldest.
        card = self.active.pop(identifier, None)
        if card is None or card.closing:
            return
        card.closing = True
        if card.timer is not None:
            card.timer.stop()
        self._emit("NotificationClosed", GLib.Variant("(uu)", (identifier, reason)))
        effect = QGraphicsOpacityEffect(card.frame)
        effect.setOpacity(
            card.frame.graphicsEffect().opacity() if card.frame.graphicsEffect() else 1.0
        )
        card.frame.setGraphicsEffect(effect)
        start = effect.opacity()

        Animate(
            self.stack.window.driver,
            FADE_MS,
            lambda value: value,
            lambda value: effect.setOpacity(start * (1.0 - value)),
            on_done=lambda: self.stack.remove(card.frame),
        )

    def _forget(self, identifier: int) -> None:
        card = self.active.pop(identifier, None)
        if card is None:
            return
        if card.timer is not None:
            card.timer.stop()
        self.stack.remove(card.frame)


class _Hover(QObject):
    """Pauses a card's timeout while the pointer is on it."""

    def __init__(self, frame: QFrame, callback) -> None:
        super().__init__(frame)
        self.frame = frame
        self.callback = callback
        self.inside = False

    def eventFilter(self, _object, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == event.Type.Enter and not self.inside:
            self.inside = True
            self.callback(True)
        elif event.type() == event.Type.Leave and self.inside:
            self.inside = False
            self.callback(False)
        return False


def _rich(text: str) -> str:
    """Markup the way the notification spec means it: HTML Qt understands."""
    body = text.replace("\r\n", "\n")
    if "<" in body and ">" in body:
        return body.replace("\n", "<br>")
    return body.replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>")


def _string(value) -> str:
    if value is None:
        return ""
    try:
        unpacked = value.unpack()
    except Exception:  # noqa: BLE001
        return str(value)
    return unpacked if isinstance(unpacked, str) else ""


def _unpack_bool(value) -> bool:
    try:
        return bool(value.unpack())
    except Exception:  # noqa: BLE001
        return False


def _strip_uri(value: str) -> str:
    if value.startswith("file://"):
        return value[len("file://") :]
    return value


def install(window) -> NotificationStack | None:
    """Take the notification name, if the session has none, and start showing."""
    try:
        from gi.repository import Gio
    except Exception:  # noqa: BLE001 - no PyGObject, no notifications
        return None
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception:  # noqa: BLE001
        return None
    try:
        from gi.repository import GLib

        # GetNameOwner takes the name it is asked about. Without the argument
        # the call always failed, so a session that already had a notification
        # daemon looked like a free name and the panel registered anyway.
        reply = connection.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetNameOwner",
            GLib.Variant("(s)", (NAME,)),
            GLib.VariantType.new("(s)"),
            Gio.DBusCallFlags.NONE,
            500,
            None,
        )
        owner = reply.unpack()[0]
    except Exception:  # noqa: BLE001 - the name is free when the call fails
        owner = ""
    if owner:
        # Another daemon owns the session's notifications; leave them to it.
        return None
    stack = NotificationStack(window)
    server = NotificationServer(stack, connection)
    server.register()
    stack.server = server
    window.notification_stack = stack
    return stack
