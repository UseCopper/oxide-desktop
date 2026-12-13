"""The lock screen.

A Qt window, like the panel: it covers the desktop, asks for the password and
stays until the system says it is the right one. The black it arrives out of
is the compositor's, not the window's: one solid quad per output that fades to
black over 500 ms and covers the panel strip too, which no window can be relied
on to do. The window only draws the plate, fading it in as the black arrives.

Only a successful authentication can end the lock, so a close request is
ignored while it is locked.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .pam import Authenticator, user_name

# The compositor fades to black over this long; the plate fades in over the
# same clock once the black has arrived.
FADE_TO_BLACK_MS = 500
FADE_IN_MS = 500
# The plate leaves once the password is accepted; the compositor then fades the
# desktop back in.
FADE_OUT_MS = 200

# The two stages slide past each other on the panel's own curve.
STAGE_SLIDE_MS = 220
AVATAR_SIZE = 72
FIELD_WIDTH = 280
FIELD_HEIGHT = 40
# How dark the wallpaper sits under the plate, so the text reads.
BACKDROP_DIM = 0.35

TEXT = "#e8e8e8"
MUTED = "rgba(232, 232, 232, 0.55)"


def clock_text(now: datetime) -> str:
    """The time in the format the rest of the desktop uses."""
    use_24h, seconds = False, False
    try:
        from oxide_settings import oxide

        use_24h, seconds = oxide.clock_format()
    except Exception:  # noqa: BLE001 - the lock must work without the settings package
        pass
    if use_24h:
        return now.strftime("%H:%M:%S" if seconds else "%H:%M")
    value = now.strftime("%I:%M:%S" if seconds else "%I:%M")
    if value.startswith("0"):
        value = value[1:]
    return f"{value} {now.strftime('%p')}"


def date_text(now: datetime) -> str:
    """The date the way the lock's first screen shows it."""
    return f"{now.strftime('%A, %B')} {now.day}"


def wallpaper_path() -> str | None:
    """The desktop's wallpaper: the setting first, then the older places."""
    try:
        from oxide_settings import oxide

        value = oxide.wallpaper()
        if value:
            return value
    except Exception:  # noqa: BLE001 - the lock works without the settings package
        pass
    candidates = []
    explicit = os.environ.get("OXIDE_WALLPAPER")
    if explicit:
        candidates.append(Path(explicit))
    home = Path.home()
    for root in (
        Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")),
        Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")),
    ):
        for name in ("wallpaper", "background"):
            for extension in ("png", "jpg", "jpeg", "webp"):
                candidates.append(root / "oxide" / f"{name}.{extension}")
    return next((str(path) for path in candidates if path.is_file()), None)


def _soften(pixmap: QPixmap, radius: float) -> QPixmap:
    """A real blur, cheap because it only runs on the already-shrunk copy."""
    from PySide6.QtWidgets import (
        QGraphicsBlurEffect,
        QGraphicsPixmapItem,
        QGraphicsScene,
    )

    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(pixmap)
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(radius)
    effect.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    item.setGraphicsEffect(effect)
    scene.addItem(item)
    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    scene.render(painter)
    painter.end()
    return result


def blurred_wallpaper(path: str, width: int, height: int) -> QPixmap | None:
    """The wallpaper, fitted to the plate and blurred.

    Shrunk first, blurred there, and grown back: a blur at full size costs
    hundreds of milliseconds, and the smaller copy costs single digits for the
    same softness.
    """
    if width <= 0 or height <= 0:
        return None
    source = QPixmap(path)
    if source.isNull():
        return None
    filled = source.scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (filled.width() - width) // 2)
    y = max(0, (filled.height() - height) // 2)
    cropped = filled.copy(x, y, width, height)
    small_w = max(1, width // 16)
    small_h = max(1, height // 16)
    small = cropped.scaled(
        small_w,
        small_h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    small = _soften(small, 6.0)
    result = small.scaled(
        width,
        height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    painter = QPainter(result)
    painter.fillRect(result.rect(), QColor(0, 0, 0, round(255 * BACKDROP_DIM)))
    painter.end()
    return result


def avatar_path(user: str) -> str | None:
    """Where the account's picture is, if it has one."""
    for candidate in (
        Path("/var/lib/AccountsService/icons") / user,
        Path.home() / ".face",
        Path.home() / ".face.icon",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def avatar_pixmap(user: str, size: int) -> QPixmap:
    """The account's picture, or its initial on the plate's own fill."""
    source_path = avatar_path(user)
    if source_path is not None:
        source = QPixmap(source_path)
        if not source.isNull():
            filled = source.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            return filled.copy(
                max(0, (filled.width() - size) // 2),
                max(0, (filled.height() - size) // 2),
                size,
                size,
            )
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    font = QFont()
    font.setPointSize(max(10, size // 3))
    font.setWeight(QFont.Weight.DemiBold)
    painter.setFont(font)
    painter.setPen(QColor(TEXT))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, user[:1].upper())
    painter.end()
    return pixmap


class _Answer(QObject):
    """A background authentication's result, delivered on the GUI thread."""

    done = Signal(bool, str)


class LockWindow(QWidget):
    """The full-output lock plate: clock, password, and nothing else."""

    def __init__(self, authenticator: Authenticator | None = None, screens=None) -> None:
        super().__init__()
        self.authenticator = authenticator or Authenticator()
        chosen = [
            screen
            for screen in (screens if screens is not None else QApplication.screens())
            if screen is not None
        ]
        if not chosen:
            primary = QApplication.primaryScreen()
            chosen = [primary] if primary is not None else []
        union = QRect()
        for screen in chosen:
            union = union.united(screen.geometry())
        if union.isEmpty():
            union = QRect(0, 0, 1280, 720)
        self._union = union
        self._origin = union.topLeft()
        primary = QApplication.primaryScreen()
        # The plate lives on the primary output; the rest of the window is
        # black. One window covers every output, so one surface is the lock.
        self._plate_rect = (
            (primary.geometry() if primary is not None else union)
            .translated(-self._origin)
        )
        self._unlocked = False
        self._busy = False
        self._answer = _Answer(self)
        self._answer.done.connect(self._answered)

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

        # Two stages: the date and time, then the account and its password.
        # Both fill the plate and slide past each other when the first is
        # taken (a click or Space), like the panel's own page changes.
        self.backdrop = QLabel(self.content)
        self.backdrop.setObjectName("LockBackdrop")
        self.backdrop.setScaledContents(False)
        self._backdrop_key: tuple[str, int, int] | None = None
        self.idle = QWidget(self.content)
        self.entry_stage = QWidget(self.content)
        self._stage = "idle"
        self._stage_animations: list[QPropertyAnimation] = []
        self._build_idle()
        self._build_entry()
        self._place_stages(0.0, 1.0)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick)
        self._clock_timer.start()

        self._content_animation: QVariantAnimation | None = None
        self._closing_animation: QVariantAnimation | None = None

    def _user(self) -> str:
        """The account this lock is for, as PAM will be asked about it."""
        return getattr(self.authenticator, "user", None) or user_name()

    # -------------------------------------------------------------- lay-out

    def _build_idle(self) -> None:
        """The date, and the time under it: the first screen of the lock."""
        column = QVBoxLayout(self.idle)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addStretch(1)

        self.date_label = QLabel(date_text(datetime.now()), self.idle)
        self.date_label.setObjectName("LockDate")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        date_font = QFont(self.font())
        date_font.setPointSize(15)
        self.date_label.setFont(date_font)
        self.date_label.setStyleSheet(f"color: {MUTED}; background: transparent;")
        column.addWidget(self.date_label)

        self.time_label = QLabel(clock_text(datetime.now()), self.idle)
        self.time_label.setObjectName("LockTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        time_font = QFont(self.font())
        time_font.setPointSize(52)
        time_font.setWeight(QFont.Weight.Light)
        self.time_label.setFont(time_font)
        self.time_label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        column.addSpacing(2)
        column.addWidget(self.time_label)

        hint = QLabel("Click or press Space", self.idle)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_font = QFont(self.font())
        hint_font.setPointSize(9)
        hint.setFont(hint_font)
        hint.setStyleSheet(f"color: {MUTED}; background: transparent;")
        column.addSpacing(26)
        column.addWidget(hint)
        column.addStretch(1)

    def _build_entry(self) -> None:
        """The account, its picture, and the password under them."""
        column = QVBoxLayout(self.entry_stage)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addStretch(1)

        self.avatar = QLabel(self.entry_stage)
        self.avatar.setObjectName("LockAvatar")
        self.avatar.setFixedSize(AVATAR_SIZE, AVATAR_SIZE)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setPixmap(avatar_pixmap(self._user(), AVATAR_SIZE))
        if avatar_path(self._user()) is not None:
            # A real picture is the picture: no plate behind it.
            self.avatar.setStyleSheet("QLabel#LockAvatar { background: transparent; }")
        else:
            self.avatar.setStyleSheet(
                "QLabel#LockAvatar {"
                "   background-color: rgba(255, 255, 255, 0.06);"
                "   border: 1px solid rgba(255, 255, 255, 0.12);"
                "}"
            )
        column.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignHCenter)

        self.user_label = QLabel(self._user(), self.entry_stage)
        self.user_label.setObjectName("LockUser")
        self.user_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        user_font = QFont(self.font())
        user_font.setPointSize(13)
        user_font.setWeight(QFont.Weight.DemiBold)
        self.user_label.setFont(user_font)
        self.user_label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        column.addSpacing(14)
        column.addWidget(self.user_label)

        # One outlined plate: the field and its arrow are one control, so the
        # border belongs to the frame and the arrow only fills on hover.
        self.field = QFrame(self.entry_stage)
        self.field.setObjectName("LockField")
        self.field.setFixedWidth(FIELD_WIDTH)
        self.field.setFixedHeight(FIELD_HEIGHT)
        self.field.setStyleSheet(
            "QFrame#LockField {"
            "   background-color: rgba(255, 255, 255, 0.06);"
            "   border: 1px solid rgba(255, 255, 255, 0.12);"
            "   border-radius: 0;"
            "}"
            "QFrame#LockField:hover {"
            "   border-color: rgba(255, 255, 255, 0.30);"
            "}"
        )
        row = QHBoxLayout(self.field)
        row.setContentsMargins(12, 0, 2, 0)
        row.setSpacing(0)

        self.entry = QLineEdit(self.field)
        self.entry.setObjectName("LockEntry")
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("Password")
        self.entry.returnPressed.connect(self.submit)
        self.entry.setStyleSheet(
            "QLineEdit#LockEntry {"
            f"  color: {TEXT};"
            "   background: transparent;"
            "   border: none;"
            "   padding: 0;"
            "}"
        )
        row.addWidget(self.entry, 1)

        self.button = QPushButton("\u2192", self.field)
        self.button.setObjectName("LockArrow")
        self.button.setFixedSize(FIELD_HEIGHT - 2, FIELD_HEIGHT - 2)
        self.button.setToolTip("Unlock")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self.submit)
        self.button.setStyleSheet(
            "QPushButton#LockArrow {"
            f"  color: {TEXT};"
            "   background: transparent;"
            "   border: none;"
            "   border-radius: 0;"
            "   font-size: 15pt;"
            "   padding: 0;"
            "}"
            "QPushButton#LockArrow:hover {"
            "   background-color: rgba(255, 255, 255, 0.10);"
            "}"
            "QPushButton#LockArrow:pressed {"
            "   margin-top: 2px;"
            "   margin-bottom: -2px;"
            "}"
            "QPushButton#LockArrow:disabled {"
            "   opacity: 0.5;"
            "}"
        )
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignVCenter)

        column.addSpacing(16)
        column.addWidget(self.field, 0, Qt.AlignmentFlag.AlignHCenter)

        self.message = QLabel("", self.entry_stage)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message_font = QFont(self.font())
        message_font.setPointSize(9)
        self.message.setFont(message_font)
        self.message.setStyleSheet(
            "color: rgba(255, 138, 128, 0.9); background: transparent;"
        )
        self.message.setFixedHeight(20)
        column.addSpacing(6)
        column.addWidget(self.message)
        column.addStretch(1)

    def _update_backdrop(self, rect) -> None:
        """Fit the wallpaper to the plate, blurred, under both stages."""
        if rect.isEmpty():
            return
        path = wallpaper_path()
        if path is None:
            self.backdrop.clear()
            return
        key = (path, rect.width(), rect.height())
        if key == self._backdrop_key:
            return
        pixmap = blurred_wallpaper(path, rect.width(), rect.height())
        self._backdrop_key = key
        if pixmap is None:
            self.backdrop.clear()
            return
        self.backdrop.setPixmap(pixmap)
        self.backdrop.setGeometry(0, 0, rect.width(), rect.height())
        self.backdrop.lower()

    def _place_stages(self, idle: float, entry: float) -> None:
        """Both stages fill the plate; `idle`/`entry` are their vertical
        offsets in plate heights (0 = in place, -1 = above, 1 = below)."""
        plate = self._plate_geometry()
        self.idle.setGeometry(
            plate.x(), plate.y() + round(idle * plate.height()), plate.width(), plate.height()
        )
        self.entry_stage.setGeometry(
            plate.x(), plate.y() + round(entry * plate.height()), plate.width(), plate.height()
        )

    def _show_entry(self) -> None:
        """Take the first screen: slide the date out, the account in."""
        if self._stage != "idle" or self._unlocked:
            return
        self._stage = "entry"
        plate = self._plate_geometry()
        base = plate.topLeft()
        self._stage_animations = [
            self._slide(
                self.idle,
                base,
                base - QPoint(0, plate.height()),
            ),
            self._slide(
                self.entry_stage,
                base + QPoint(0, plate.height()),
                base,
            ),
        ]
        for animation in self._stage_animations:
            animation.start()
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)

    def _slide(
        self, widget: QWidget, start: QPoint, end: QPoint
    ) -> QPropertyAnimation:
        animation = QPropertyAnimation(widget, b"pos", self)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setDuration(STAGE_SLIDE_MS)
        animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        return animation

    # ------------------------------------------------------------- lifecycle

    def begin(self, from_black: bool = False) -> None:
        """Show the plate and let it out of the compositor's black.

        The fade to black is the compositor's (`LOCK_FADE` there): one quad per
        output, over the panel as well. This window only brings the plate in,
        once that black has arrived.
        """
        # A normal window, not fullscreen: the compositor draws the desktop
        # underneath, which is what the fade from (and back to) the desktop is.
        # It spans every output; the compositor pins it at the layout origin.
        self.setGeometry(self._union)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        self._place_content()

        self._effect.setOpacity(0.0)
        if from_black:
            # A restart after a crash is already covered: no wait for a fade
            # that has long since happened.
            self._reveal()
            return
        # The plate arrives as the black finishes arriving.
        QTimer.singleShot(FADE_TO_BLACK_MS, self._reveal)

    def _reveal(self) -> None:
        if self._unlocked or self._content_animation is not None:
            return
        self._content_animation = self._animate(
            0.0, 1.0, FADE_IN_MS, self._effect.setOpacity
        )
        self._content_animation.start()

    def _finish(self) -> None:
        """The password was accepted: fade the plate out, then exit clean."""
        self.entry.setEnabled(False)
        self.button.setEnabled(False)
        self._content_animation = self._animate(
            1.0, 0.0, FADE_OUT_MS, self._effect.setOpacity
        )
        # exit(0) tells the panel this was an unlock, which is what makes the
        # compositor give the desktop back; quit() did not always end the loop
        # here while an animation was alive.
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
        self._place_content()

    def _plate_geometry(self) -> QRect:
        """The plate: the primary output, in window coordinates."""
        rect = self._plate_rect.intersected(self.rect())
        return self.rect() if rect.isEmpty() else rect

    def _place_content(self) -> None:
        """The wallpaper covers the whole span; the plate sits on the primary
        output, so the account and the time are found where the eyes are."""
        self.content.setGeometry(self.rect())
        self._update_backdrop(self.rect())
        if self._stage == "idle":
            self._place_stages(0.0, 1.0)
        else:
            self._place_stages(-1.0, 0.0)

    def _tick(self) -> None:
        now = datetime.now()
        self.date_label.setText(date_text(now))
        self.time_label.setText(clock_text(now))

    # ------------------------------------------------------------------ input

    def submit(self) -> None:
        if self._busy or self._unlocked:
            return
        password = self.entry.text()
        if not password:
            return
        self.entry.clear()
        self._busy = True
        self.entry.setEnabled(False)
        self.button.setEnabled(False)
        self.message.setText("Checking...")
        self.message.setStyleSheet(
            f"color: {MUTED}; background: transparent;"
        )

        def work() -> None:
            ok, detail = self.authenticator.authenticate(password)
            self._answer.done.emit(ok, detail)

        threading.Thread(target=work, name="oxide-lock-auth", daemon=True).start()

    def _answered(self, ok: bool, detail: str) -> None:
        self._busy = False
        if ok:
            self._unlocked = True
            self.message.setText("")
            self._finish()
            return
        self.entry.setEnabled(True)
        self.button.setEnabled(True)
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)
        self.message.setText(detail)
        self.message.setStyleSheet(
            "color: rgba(255, 138, 128, 0.9); background: transparent;"
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._stage == "idle" and event.button() == Qt.MouseButton.LeftButton:
            self._show_entry()
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        # No shortcut may take the lock down. Space takes the first screen;
        # the password field handles the keys that matter after that.
        if self._stage == "idle" and event.key() in (
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self._show_entry()
        event.accept()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._unlocked:
            event.accept()
        else:
            event.ignore()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        # One step above nothing: the black is the compositor's, but a surface
        # with no paint at all can end up with no input region, and a lock you
        # can click through is not a lock.
        painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        painter.end()


class LockApplication(QApplication):
    def __init__(self, argv: list[str]) -> None:
        # --from-black is ours, not Qt's.
        self.from_black = "--from-black" in argv
        super().__init__([argument for argument in argv if argument != "--from-black"])
        self.setApplicationName("Oxide Lock")
        self.setOrganizationName("Oxide")
        # What the compositor sees as the window's app_id, and what makes it
        # a lock surface rather than another window.
        self.setDesktopFileName("org.oxide.Lock")
        # One window over every output: a lock that leaves a second monitor
        # showing the desktop is not a lock, and one surface is easier for the
        # compositor to hold above everything.
        self.windows = [LockWindow(screens=self.screens())]

    def begin(self) -> None:
        for window in self.windows:
            window.begin(self.from_black)


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = LockApplication(sys.argv)
    app.begin()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
