"""The login greeter.

greetd is the display manager. This is its face: the lock screen's clock and
plate over the wallpaper, speaking greetd's JSON IPC instead of asking PAM
itself. The account is the user typed on the plate, the prompt is whatever
greetd asks for, and on success the greeter hands greetd the session command
and environment and gets out of the way.

The authentication loop is deliberately generic: ``secret`` and ``visible``
prompts wait for the next answer, ``info`` and ``error`` notices are shown and
acknowledged with a null response. Nothing here knows that the first secret is
usually a password.
"""

from __future__ import annotations

import os
import pwd
import re
import shlex
import signal
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

try:
    from oxide_lock_qt import app as lock_ui
except ImportError:  # running from a checkout without its siblings on PYTHONPATH
    _REPO = Path(__file__).resolve().parents[2]
    for _sibling in ("oxide-lock-qt", "oxide-settings", "oxide-theme-qt"):
        _path = _REPO / _sibling
        if _path.is_dir() and str(_path) not in sys.path:
            sys.path.append(str(_path))
    from oxide_lock_qt import app as lock_ui

from .greetd import GreetdClient

TEXT = lock_ui.TEXT
MUTED = lock_ui.MUTED
ERROR = "rgba(255, 138, 128, 0.9)"
AVATAR_SIZE = lock_ui.AVATAR_SIZE
FIELD_WIDTH = lock_ui.FIELD_WIDTH
FIELD_HEIGHT = lock_ui.FIELD_HEIGHT
SPLIT_MIN_WIDTH = lock_ui.SPLIT_MIN_WIDTH
FADE_IN_MS = lock_ui.FADE_IN_MS
FADE_OUT_MS = lock_ui.FADE_OUT_MS

DEFAULT_ACCENT = "#d8d8d8"
_HEX = re.compile(r"^#?[0-9a-fA-F]{6}$")
_SYSTEM_GREETER_CONFIG = Path("/etc/oxide/greeter.conf")


def _parse_values(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def greeter_config_values() -> dict[str, str]:
    """The system-only greeter config, if this machine has one.

    The greeter runs as the unprivileged ``greetd`` account, which cannot read
    a user's home, so any wallpaper or accent it shows comes from here (or
    from the read-only system settings the compositor also uses).
    """
    path = Path(os.environ.get("OXIDE_GREETER_CONFIG", str(_SYSTEM_GREETER_CONFIG)))
    return _parse_values(path)


def wallpaper_settings() -> tuple[str, str] | None:
    """The wallpaper and fit for the greeter, system config first."""
    values = greeter_config_values()
    configured = values.get("wallpaper", "").strip()
    if configured and Path(configured).is_file():
        return configured, lock_ui.wallpaper_mode(values)
    return lock_ui.wallpaper_settings()


def accent_hex() -> str:
    """The accent the greeter paints with, from system config or the session's."""
    candidates = [
        greeter_config_values().get("accent", "").strip(),
        lock_ui._settings_values().get("accent", "").strip(),  # noqa: SLF001
    ]
    for candidate in candidates:
        if _HEX.match(candidate):
            value = candidate if candidate.startswith("#") else f"#{candidate}"
            return value.lower()
    return DEFAULT_ACCENT


# ------------------------------------------------------------------ accounts


def _is_human(entry: pwd.struct_passwd) -> bool:
    if entry.pw_uid < 1000 or entry.pw_uid >= 65534:
        return False
    shell = (entry.pw_shell or "").rsplit("/", 1)[-1]
    return shell not in ("nologin", "false", "sync", "halt", "shutdown")


def human_users() -> list[str]:
    """The accounts a person would log in as, in uid order."""
    try:
        entries = pwd.getpwall()
    except OSError:
        return []
    return [entry.pw_name for entry in sorted(entries, key=lambda e: (e.pw_uid, e.pw_name)) if _is_human(entry)]


def suggested_user(users: list[str] | None = None) -> str:
    accounts = human_users() if users is None else list(users)
    return accounts[0] if accounts else ""


# ------------------------------------------------------------------ session


def session_command() -> list[str]:
    """The command greetd starts when sign-in succeeds."""
    override = os.environ.get("OXIDE_GREETER_SESSION", "").strip()
    if override:
        return shlex.split(override)
    return ["/usr/bin/oxide-session"]


def session_environment(environ: dict[str, str] | None = None) -> list[str]:
    """The environment handed to greetd's ``start_session``.

    This is applied before ``pam_open_session``, which is the one place
    ``XDG_SESSION_TYPE=wayland`` is recorded correctly by logind. The locale
    and PATH of the greeter are carried over so the session starts with the
    same language and a usable PATH; ``GREETD_SOCK`` stays behind.
    """
    source = os.environ if environ is None else environ
    values = {
        "XDG_SESSION_TYPE": "wayland",
        "XDG_CURRENT_DESKTOP": "Oxide",
        "XDG_SESSION_DESKTOP": "oxide",
    }
    for key in ("PATH", "LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        value = source.get(key, "")
        if value:
            values[key] = value
    values.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    return [f"{key}={values[key]}" for key in sorted(values)]


# ------------------------------------------------------------------- power


def _logind_power(method: str) -> bool:
    try:
        from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage
    except ImportError:  # pragma: no cover - Qt built without DBus
        return False
    connection = QDBusConnection.systemBus()
    if not connection.isConnected():
        return False
    message = QDBusMessage.createMethodCall(
        "org.freedesktop.login1",
        "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager",
        method,
    )
    message.setArguments([False])
    reply = connection.call(message, QDBus.CallMode.AutoDetect, 5000)
    return not reply.errorName()


def restart_machine() -> bool:
    return _logind_power("Reboot")


def power_off_machine() -> bool:
    return _logind_power("PowerOff")


# ------------------------------------------------------------- async calls


def _thread_executor(function, emit) -> None:
    def work() -> None:
        try:
            value = function()
        except Exception as error:  # noqa: BLE001 - delivered to the UI thread
            emit(False, error)
        else:
            emit(True, value)

    threading.Thread(target=work, name="oxide-greeter-ipc", daemon=True).start()


class _Reply(QObject):
    ready = Signal(bool, object)


class PowerBar(QWidget):
    """Restart and shut down, each asking first, through logind's D-Bus."""

    changed = Signal()

    def __init__(self, parent=None, restart=None, power_off=None) -> None:
        super().__init__(parent)
        self._restart_action = restart or restart_machine
        self._shutdown_action = power_off or power_off_machine
        self._action = ""
        self._label = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.question = QLabel("", self)
        self.question.setStyleSheet(f"color: {TEXT}; background: transparent;")
        self.cancel = self._button("Cancel", self._cancel)
        self.confirm = self._button("", self._confirm)
        self.restart = self._button("Restart", lambda: self._ask("restart", "Restart the computer?", "Restart"))
        self.shutdown = self._button("Shut Down", lambda: self._ask("shutdown", "Shut down the computer?", "Shut Down"))

        for widget in (self.question, self.cancel, self.confirm, self.restart, self.shutdown):
            layout.addWidget(widget)
        self._idle()

    def _button(self, text: str, slot) -> QPushButton:
        button = QPushButton(text, self)
        button.setProperty("kind", "ghost")
        button.setProperty("scale", "sm")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def _idle(self) -> None:
        self.question.hide()
        self.cancel.hide()
        self.confirm.hide()
        self.cancel.setText("Cancel")
        self.cancel.setEnabled(True)
        self.confirm.setEnabled(True)
        self.restart.setEnabled(True)
        self.shutdown.setEnabled(True)
        self.restart.show()
        self.shutdown.show()
        self.changed.emit()

    def _ask(self, action: str, question: str, label: str) -> None:
        self._action = action
        self._label = label
        self.question.setText(question)
        self.confirm.setText(label)
        self.confirm.setEnabled(True)
        self.cancel.setText("Cancel")
        self.cancel.setEnabled(True)
        self.restart.hide()
        self.shutdown.hide()
        self.question.show()
        self.cancel.show()
        self.confirm.show()
        self.changed.emit()

    def _cancel(self) -> None:
        self._idle()

    def _confirm(self) -> None:
        if not self._action:
            return
        self.confirm.setEnabled(False)
        self.cancel.setEnabled(False)
        if self._action == "restart":
            ok = self._restart_action()
            verb = "Restarting"
            failed = "Could not restart."
        else:
            ok = self._shutdown_action()
            verb = "Shutting down"
            failed = "Could not shut down."
        if ok:
            self.question.setText(f"{verb}...")
            self.changed.emit()
            return
        self.confirm.hide()
        self.cancel.setText("Back")
        self.cancel.setEnabled(True)
        self.question.setText(failed)
        self.changed.emit()


class GreeterWindow(QWidget):
    """The greeter plate: clock on the left, sign-in on the right."""

    def __init__(
        self,
        client: GreetdClient | None = None,
        screens=None,
        users: list[str] | None = None,
        executor=None,
        restart=None,
        power_off=None,
    ) -> None:
        super().__init__()
        self.client = client or GreetdClient()
        self._executor = executor or _thread_executor
        self._screens = [
            screen
            for screen in (screens if screens is not None else QApplication.screens())
            if screen is not None
        ]
        if not self._screens:
            primary = QApplication.primaryScreen()
            self._screens = [primary] if primary is not None else []
        self._union = QRect()
        self._origin = self._union.topLeft()
        self._screen_rects: list[QRect] = []
        self._plate_rect = QRect()
        self._refresh_screens()

        self._accounts = list(human_users() if users is None else users)
        self._default_user = self._accounts[0] if self._accounts else ""

        self._busy = False
        self._in_session = False
        self._started = False
        self._pending: str | None = None
        self._prompt_secret = True
        self._state = "username"
        self._content_animation: QVariantAnimation | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.content = QWidget(self)
        self._effect = QGraphicsOpacityEffect(self.content)
        self._effect.setOpacity(0.0)
        self.content.setGraphicsEffect(self._effect)

        self.backdrop = QLabel(self.content)
        self.backdrop.setObjectName("GreeterBackdrop")
        self.backdrop.setScaledContents(False)
        self._backdrop_key: tuple[str, str, int, int] | None = None

        self.board = QWidget(self.content)
        self.board_layout = QHBoxLayout(self.board)
        self.board_layout.setContentsMargins(40, 0, 40, 0)
        self.board_layout.setSpacing(40)
        self._build_board()
        self._apply_direction()

        self.power_bar = PowerBar(self.content, restart=restart, power_off=power_off)
        self.power_bar.changed.connect(self._place_power)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick)
        self._clock_timer.start()

        app = QApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda _screen: self._screens_changed())
            app.screenRemoved.connect(lambda _screen: self._screens_changed())
        for screen in self._screens:
            screen.geometryChanged.connect(self._screens_changed)

    # -------------------------------------------------------------- geometry

    def _refresh_screens(self, screens=None) -> None:
        if screens is not None:
            self._screens = [screen for screen in screens if screen is not None]
        union = QRect()
        for screen in self._screens:
            union = union.united(screen.geometry())
        if union.isEmpty():
            union = QRect(0, 0, 1280, 720)
        self._union = union
        self._origin = union.topLeft()
        self._screen_rects = [
            screen.geometry().translated(-self._origin) for screen in self._screens
        ]
        primary = QApplication.primaryScreen()
        self._plate_rect = (
            (primary.geometry() if primary is not None else union).translated(
                -self._origin
            )
        )

    def _screens_changed(self, *_args) -> None:
        self._refresh_screens()
        self._place_content()

    def _plate_geometry(self) -> QRect:
        rect = self._plate_rect.intersected(self.rect())
        return self.rect() if rect.isEmpty() else rect

    # --------------------------------------------------------------- lay-out

    def _build_board(self) -> None:
        self.left = QWidget(self.board)
        left_column = QVBoxLayout(self.left)
        left_column.setContentsMargins(0, 0, 0, 0)
        left_column.setSpacing(0)
        left_column.addStretch(1)

        self.date_label = QLabel(lock_ui.date_text(datetime.now()), self.left)
        self.date_label.setObjectName("GreeterDate")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        date_font = QFont(self.font())
        date_font.setPointSize(15)
        self.date_label.setFont(date_font)
        self.date_label.setStyleSheet(f"color: {MUTED}; background: transparent;")
        left_column.addWidget(self.date_label)

        self.time_label = QLabel(lock_ui.clock_text(datetime.now()), self.left)
        self.time_label.setObjectName("GreeterTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        time_font = QFont(self.font())
        time_font.setPointSize(52)
        time_font.setWeight(QFont.Weight.Light)
        self.time_label.setFont(time_font)
        self.time_label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        left_column.addSpacing(2)
        left_column.addWidget(self.time_label)
        left_column.addStretch(1)

        self.divider = QFrame(self.board)
        self.divider.setObjectName("GreeterDivider")
        self.divider.setStyleSheet(
            "QFrame#GreeterDivider {"
            "   background-color: rgba(255, 255, 255, 0.12);"
            "   border: none;"
            "}"
        )

        self.right = QWidget(self.board)
        right_column = QVBoxLayout(self.right)
        right_column.setContentsMargins(0, 0, 0, 0)
        right_column.setSpacing(0)
        right_column.addStretch(1)

        self.avatar = QLabel(self.right)
        self.avatar.setObjectName("GreeterAvatar")
        self.avatar.setFixedSize(AVATAR_SIZE, AVATAR_SIZE)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_column.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignHCenter)
        right_column.addSpacing(14)

        self.user_field = QFrame(self.right)
        self.user_field.setObjectName("GreeterUserField")
        self.user_field.setFixedWidth(FIELD_WIDTH)
        self.user_field.setFixedHeight(FIELD_HEIGHT)
        user_row = QHBoxLayout(self.user_field)
        user_row.setContentsMargins(12, 0, 12, 0)
        user_row.setSpacing(0)
        self.username = QLineEdit(self.user_field)
        self.username.setObjectName("GreeterUser")
        self.username.setPlaceholderText("Username")
        self.username.setStyleSheet(
            "QLineEdit#GreeterUser {"
            f"  color: {TEXT};"
            "   background: transparent;"
            "   border: none;"
            "   padding: 0;"
            "}"
        )
        if self._default_user:
            self.username.setText(self._default_user)
        self.username.returnPressed.connect(self._username_entered)
        self.username.textChanged.connect(lambda _text: self._update_avatar())
        self.username.installEventFilter(self)
        user_row.addWidget(self.username, 1)
        right_column.addWidget(self.user_field, 0, Qt.AlignmentFlag.AlignHCenter)
        right_column.addSpacing(10)

        self.field = QFrame(self.right)
        self.field.setObjectName("GreeterField")
        self.field.setFixedWidth(FIELD_WIDTH)
        self.field.setFixedHeight(FIELD_HEIGHT)
        row = QHBoxLayout(self.field)
        row.setContentsMargins(12, 0, 2, 0)
        row.setSpacing(0)
        self.entry = QLineEdit(self.field)
        self.entry.setObjectName("GreeterEntry")
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("Password")
        self.entry.returnPressed.connect(self.submit)
        self.entry.installEventFilter(self)
        self.entry.setStyleSheet(
            "QLineEdit#GreeterEntry {"
            f"  color: {TEXT};"
            "   background: transparent;"
            "   border: none;"
            "   padding: 0;"
            "}"
        )
        row.addWidget(self.entry, 1)

        self.button = QPushButton("\u2192", self.field)
        self.button.setObjectName("GreeterArrow")
        self.button.setFixedSize(FIELD_HEIGHT - 2, FIELD_HEIGHT - 2)
        self.button.setToolTip("Sign In")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self.submit)
        self.button.setStyleSheet(
            "QPushButton#GreeterArrow {"
            f"  color: {TEXT};"
            "   background: transparent;"
            "   border: none;"
            "   border-radius: 0;"
            "   font-size: 15pt;"
            "   padding: 0;"
            "}"
            "QPushButton#GreeterArrow:hover {"
            "   background-color: rgba(255, 255, 255, 0.10);"
            "}"
            "QPushButton#GreeterArrow:pressed {"
            "   margin-top: 2px;"
            "   margin-bottom: -2px;"
            "}"
            "QPushButton#GreeterArrow:disabled {"
            "   opacity: 0.5;"
            "}"
        )
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignVCenter)
        right_column.addWidget(self.field, 0, Qt.AlignmentFlag.AlignHCenter)

        field_style = (
            "QFrame#GreeterUserField, QFrame#GreeterField {"
            "   background-color: rgba(255, 255, 255, 0.06);"
            "   border: 1px solid rgba(255, 255, 255, 0.12);"
            "   border-radius: 0;"
            "}"
            "QFrame#GreeterUserField:hover, QFrame#GreeterField:hover {"
            "   border-color: rgba(255, 255, 255, 0.30);"
            "}"
            "QFrame#GreeterUserField[focused=\"true\"], "
            "QFrame#GreeterField[focused=\"true\"] {"
            "   border-color: rgba(255, 255, 255, 0.45);"
            "}"
        )
        self.user_field.setStyleSheet(field_style)
        self.field.setStyleSheet(field_style)

        self.message = QLabel("", self.right)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message_font = QFont(self.font())
        message_font.setPointSize(9)
        self.message.setFont(message_font)
        self.message.setStyleSheet(
            f"color: {MUTED}; background: transparent;"
        )
        self.message.setFixedHeight(20)
        right_column.addSpacing(6)
        right_column.addWidget(self.message)
        right_column.addStretch(1)

        self.board_layout.addWidget(self.left, 1)
        self.board_layout.addWidget(self.divider, 0)
        self.board_layout.addWidget(self.right, 1)

        self._update_avatar()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if watched is self.username or watched is self.entry:
            if event.type() == QEvent.Type.FocusIn:
                self._set_focus_frame(watched, True)
            elif event.type() == QEvent.Type.FocusOut:
                self._set_focus_frame(watched, False)
        return super().eventFilter(watched, event)

    def _set_focus_frame(self, entry, focused: bool) -> None:
        frame = self.user_field if entry is self.username else self.field
        frame.setProperty("focused", focused)
        frame.style().unpolish(frame)
        frame.style().polish(frame)
        frame.update()

    def _update_avatar(self) -> None:
        user = self.username.text().strip() or self._default_user
        self.avatar.setPixmap(lock_ui.avatar_pixmap(user, AVATAR_SIZE))
        if lock_ui.avatar_path(user) is None:
            self.avatar.setStyleSheet(
                "QLabel#GreeterAvatar {"
                "   background-color: rgba(255, 255, 255, 0.06);"
                "   border: 1px solid rgba(255, 255, 255, 0.12);"
                "}"
            )
        else:
            self.avatar.setStyleSheet("")

    def _apply_direction(self) -> None:
        plate = self._plate_geometry()
        wide = plate.width() >= SPLIT_MIN_WIDTH
        self.board_layout.setDirection(
            QBoxLayout.Direction.LeftToRight
            if wide
            else QBoxLayout.Direction.TopToBottom
        )
        if wide:
            self.divider.setFixedSize(1, 240)
            self.board_layout.setSpacing(40)
        else:
            self.divider.setFixedSize(240, 1)
            self.board_layout.setSpacing(28)

    def _place_content(self) -> None:
        self.content.setGeometry(self.rect())
        self._update_backdrop(self.rect())
        self.board.setGeometry(self._plate_geometry())
        self._apply_direction()
        self._place_power()

    def _place_power(self) -> None:
        self.power_bar.adjustSize()
        rect = self.rect()
        self.power_bar.move(
            max(12, rect.width() - self.power_bar.width() - 24),
            max(12, rect.height() - self.power_bar.height() - 20),
        )

    def _update_backdrop(self, rect) -> None:
        if rect.isEmpty():
            return
        settings = wallpaper_settings()
        if settings is None:
            self.backdrop.clear()
            return
        path, mode = settings
        key = (path, mode, rect.width(), rect.height())
        if key == self._backdrop_key:
            return
        self._backdrop_key = key
        rects = [r.translated(-rect.x(), -rect.y()) for r in self._screen_rects]
        rects = [r.intersected(QRect(0, 0, rect.width(), rect.height())) for r in rects]
        rects = [r for r in rects if not r.isEmpty()] or [
            QRect(0, 0, rect.width(), rect.height())
        ]
        pixmap = lock_ui.blurred_wallpaper(path, rects, mode)
        if pixmap is None:
            self.backdrop.clear()
            return
        self.backdrop.setPixmap(pixmap)
        self.backdrop.setGeometry(0, 0, rect.width(), rect.height())
        self.backdrop.lower()

    # ------------------------------------------------------------- lifecycle

    def begin(self) -> None:
        self._refresh_screens(self._screens)
        self.setGeometry(self._union)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        if self._default_user:
            self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self.username.setFocus(Qt.FocusReason.OtherFocusReason)
        self._place_content()
        self._effect.setOpacity(0.0)
        self._reveal()

    def _reveal(self) -> None:
        if self._started or self._content_animation is not None:
            return
        self._content_animation = self._animate(
            0.0, 1.0, FADE_IN_MS, self._effect.setOpacity
        )
        self._content_animation.start()

    def _leave(self) -> None:
        """greetd accepted the session: fade out, then let greetd start it."""
        self._content_animation = self._animate(
            1.0, 0.0, FADE_OUT_MS, self._effect.setOpacity
        )
        self._content_animation.finished.connect(lambda: QApplication.exit(0))
        self._content_animation.start()

    def _animate(self, start: float, end: float, duration: int, apply) -> QVariantAnimation:
        animation = QVariantAnimation(self)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setDuration(duration)
        animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        animation.valueChanged.connect(apply)
        return animation

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._refresh_screens()
        self._place_content()

    def _tick(self) -> None:
        now = datetime.now()
        self.date_label.setText(lock_ui.date_text(now))
        self.time_label.setText(lock_ui.clock_text(now))

    # ------------------------------------------------------------- auth loop

    def _show_message(self, text: str, *, error: bool = False) -> None:
        self.message.setText(text)
        colour = ERROR if error else MUTED
        self.message.setStyleSheet(f"color: {colour}; background: transparent;")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync_enabled()

    def _sync_enabled(self) -> None:
        enabled = not self._busy and not self._started
        self.username.setEnabled(enabled and not self._in_session)
        self.entry.setEnabled(enabled)
        self.button.setEnabled(enabled)

    def _call(self, function, handler) -> None:
        reply = _Reply(self)

        def deliver(ok: bool, value) -> None:
            if ok:
                handler(value)
            else:
                self._handle_transport_error(value)
            reply.deleteLater()

        reply.ready.connect(deliver)
        self._executor(function, reply.ready.emit)

    def _cancel_session_quietly(self) -> None:
        """A failed or abandoned auth session has to be cleared at greetd.

        greetd keeps the failed session under configuration until it is
        cancelled (or the socket goes away, which does not always clear it),
        and refuses the next ``create_session`` while one is still there.
        """
        try:
            self.client.cancel_session()
        except Exception:  # noqa: BLE001 - resetting the form matters more
            pass

    def _cancel_and_reset(self, message: str) -> None:
        self._set_busy(True)
        self._call(
            self._cancel_session_quietly,
            lambda _response: self._reset_after_failure(message),
        )

    def _handle_transport_error(self, _error) -> None:
        self._cancel_and_reset("Could not reach the login service.")

    def _reset_after_failure(self, message: str) -> None:
        self._in_session = False
        self._pending = None
        self._prompt_secret = True
        self._state = "username"
        self._set_busy(False)
        self.entry.clear()
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("Password")
        self.button.setToolTip("Sign In")
        self._show_message(message, error=True)
        if self.username.text().strip():
            self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self.username.setFocus(Qt.FocusReason.OtherFocusReason)

    @staticmethod
    def _error_text(response: dict, fallback: str) -> str:
        description = str(response.get("description") or "").strip()
        if description:
            return description
        if response.get("error_type") == "auth_error":
            return "Incorrect password."
        return fallback

    def _username_entered(self) -> None:
        if not self.entry.text():
            self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        self.submit()

    def submit(self) -> None:
        if self._busy or self._started:
            return
        if not self._in_session:
            username = self.username.text().strip()
            if not username:
                self._show_message("Enter your username.", error=True)
                self.username.setFocus(Qt.FocusReason.OtherFocusReason)
                return
            pending = self.entry.text()
            self._pending = pending if pending else None
            self.entry.clear()
            self._set_busy(True)
            self._show_message("Checking...")
            self._call(
                lambda: self.client.create_session(username),
                self._handle_auth_response,
            )
            return

        response = self.entry.text()
        if not response:
            self._show_message(
                "Enter your password." if self._prompt_secret else "Enter your response.",
                error=True,
            )
            self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        self.entry.clear()
        self._set_busy(True)
        self._show_message("Checking...")
        self._call(
            lambda: self.client.post_auth_message_response(response),
            self._handle_auth_response,
        )

    def _handle_auth_response(self, response: dict) -> None:
        kind = response.get("type")
        if kind == "auth_message":
            self._in_session = True
            self._set_busy(False)
            self._handle_auth_message(response)
        elif kind == "success":
            self._set_busy(False)
            self._begin_session()
        else:
            self._cancel_and_reset(
                self._error_text(response, "Authentication failed.")
            )

    def _handle_auth_message(self, response: dict) -> None:
        kind = response.get("auth_message_type")
        text = str(response.get("auth_message") or "")
        if kind == "info":
            self._pending = None
            self._show_message(text)
            self._set_busy(True)
            self._call(
                lambda: self.client.post_auth_message_response(None),
                self._handle_auth_response,
            )
            return
        if kind == "error":
            self._pending = None
            self._show_message(text or "Authentication failed.", error=True)
            self._set_busy(True)
            self._call(
                lambda: self.client.post_auth_message_response(None),
                self._handle_auth_response,
            )
            return
        if kind == "secret" and self._pending is not None:
            pending = self._pending
            self._pending = None
            self._set_busy(True)
            self._show_message("Checking...")
            self._call(
                lambda: self.client.post_auth_message_response(pending),
                self._handle_auth_response,
            )
            return
        if kind not in ("secret", "visible"):
            self._cancel_and_reset("Authentication failed.")
            return

        self._pending = None
        self._prompt_secret = kind == "secret"
        self._state = "prompt"
        self.entry.clear()
        if self._prompt_secret:
            self.entry.setEchoMode(QLineEdit.EchoMode.Password)
            self.entry.setPlaceholderText("Password")
        else:
            self.entry.setEchoMode(QLineEdit.EchoMode.Normal)
            self.entry.setPlaceholderText("Response")
        self.button.setToolTip("Continue")
        self._show_message(text)
        self._sync_enabled()
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)

    def _begin_session(self) -> None:
        self._in_session = True
        self._pending = None
        self._set_busy(True)
        self._show_message("Starting...")
        command = session_command()
        environment = session_environment()
        self._call(
            lambda: self.client.start_session(command, environment),
            self._handle_start_response,
        )

    def _handle_start_response(self, response: dict) -> None:
        if response.get("type") == "success":
            self._started = True
            self._set_busy(False)
            self._show_message("")
            self._leave()
            return
        self._cancel_and_reset(
            self._error_text(response, "Could not start the session.")
        )

    # ------------------------------------------------------------------ input

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.username.isEnabled() and not self.entry.isEnabled():
            self.username.setFocus(Qt.FocusReason.MouseFocusReason)
        elif self.entry.isEnabled():
            self.entry.setFocus(Qt.FocusReason.MouseFocusReason)
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._entry_can_type() and not self.entry.hasFocus() and not self.username.hasFocus():
            text = event.text()
            if text and text.isprintable():
                self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        event.accept()

    def _entry_can_type(self) -> bool:
        return not self._busy and not self._started and self.entry.isEnabled()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._started:
            event.accept()
        else:
            event.ignore()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        painter.end()


class GreeterApplication(QApplication):
    def __init__(
        self,
        argv: list[str],
        client: GreetdClient | None = None,
        executor=None,
    ) -> None:
        super().__init__(argv)
        self.setApplicationName("Oxide Greeter")
        self.setOrganizationName("Oxide")
        self.setDesktopFileName("org.oxide.Greeter")
        self._apply_theme()
        self.window = GreeterWindow(client=client, executor=executor)

    def _apply_theme(self) -> None:
        try:
            from oxide_theme_qt import apply as apply_theme
        except Exception:  # noqa: BLE001 - the greeter must start without the theme
            return
        try:
            apply_theme(self, accent_hex())
        except Exception:  # noqa: BLE001 - a broken theme is not a failed login
            return

    def begin(self) -> None:
        self.window.begin()


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = GreeterApplication(sys.argv)
    app.begin()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
