"""The lock screen.

A Qt window, like the panel: it covers the output, asks for the password and
stays until the system says it is the right one. It arrives in two steps - the
desktop fades to black, then the lock plate fades out of the black - and it
never closes on its own. Only a successful authentication can end it, so a
window manager's close request is ignored while it is locked.
"""

from __future__ import annotations

import signal
import sys
import threading
from datetime import datetime

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .pam import Authenticator

# Fade to black over the desktop, then bring the lock plate out of the black.
FADE_TO_BLACK_MS = 500
FADE_IN_MS = 500
# The way back out, once the password is accepted.
FADE_OUT_MS = 200
REVEAL_DESKTOP_MS = 500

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


class _Answer(QObject):
    """A background authentication's result, delivered on the GUI thread."""

    done = Signal(bool, str)


class LockWindow(QWidget):
    """The full-output lock plate: clock, password, and nothing else."""

    def __init__(self, authenticator: Authenticator | None = None, screen=None) -> None:
        super().__init__()
        self.screen = screen
        self.authenticator = authenticator or Authenticator()
        self._backdrop = 0.0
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
        # The plate has to fill the output: a child with no geometry of its
        # own is a 100x30 box in the corner, and its fade is a fade of that.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.content)

        column = QVBoxLayout(self.content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addStretch(1)

        self.clock = QLabel(clock_text(datetime.now()), self.content)
        self.clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        clock_font = QFont(self.font())
        clock_font.setPointSize(44)
        clock_font.setWeight(QFont.Weight.Light)
        self.clock.setFont(clock_font)
        self.clock.setStyleSheet(f"color: {TEXT}; background: transparent;")
        column.addWidget(self.clock)

        self.title = QLabel("Locked", self.content)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_font = QFont(self.font())
        title_font.setPointSize(12)
        self.title.setFont(title_font)
        self.title.setStyleSheet(f"color: {MUTED}; background: transparent;")
        column.addSpacing(6)
        column.addWidget(self.title)

        self.entry = QLineEdit(self.content)
        self.entry.setObjectName("LockEntry")
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("Password")
        self.entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.entry.setFixedWidth(260)
        self.entry.setFixedHeight(38)
        self.entry.returnPressed.connect(self.submit)
        self.entry.setStyleSheet(
            "QLineEdit#LockEntry {"
            f"  color: {TEXT};"
            "   background-color: rgba(255, 255, 255, 0.06);"
            "   border: 1px solid rgba(255, 255, 255, 0.12);"
            "   border-radius: 0;"
            "   padding: 0 10px;"
            "}"
            "QLineEdit#LockEntry:focus {"
            "   border-color: rgba(255, 255, 255, 0.30);"
            "}"
        )
        column.addSpacing(22)
        column.addWidget(self.entry, 0, Qt.AlignmentFlag.AlignHCenter)

        self.message = QLabel("", self.content)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message_font = QFont(self.font())
        message_font.setPointSize(9)
        self.message.setFont(message_font)
        self.message.setStyleSheet("color: rgba(255, 138, 128, 0.9); background: transparent;")
        self.message.setFixedHeight(20)
        column.addSpacing(4)
        column.addWidget(self.message)

        self.button = QPushButton("Unlock", self.content)
        self.button.setFixedWidth(120)
        self.button.setFixedHeight(32)
        self.button.clicked.connect(self.submit)
        self.button.setStyleSheet(
            "QPushButton {"
            f"  color: {TEXT};"
            "   background-color: rgba(255, 255, 255, 0.08);"
            "   border: 1px solid rgba(255, 255, 255, 0.14);"
            "   border-radius: 0;"
            "}"
            "QPushButton:hover { background-color: rgba(255, 255, 255, 0.14); }"
            "QPushButton:disabled { color: rgba(232, 232, 232, 0.35); }"
        )
        column.addSpacing(6)
        column.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch(1)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick)
        self._clock_timer.start()

        self._backdrop_animation: QVariantAnimation | None = None
        self._content_animation: QVariantAnimation | None = None
        self._closing_animation: QVariantAnimation | None = None

    # ------------------------------------------------------------- lifecycle

    def begin(self, from_black: bool = False) -> None:
        """Show and play the arrival: to black, then the plate out of it.

        `from_black` skips the first step: a restart after a crash is already
        covered by the compositor's black screen, and fading in from the
        desktop would flash it.
        """
        screen = self.screen or QApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.entry.setFocus(Qt.FocusReason.OtherFocusReason)

        self._effect.setOpacity(0.0)
        if from_black:
            self._backdrop = 1.0
            self.update()
            self._reveal()
            return
        self._backdrop = 0.0
        self._backdrop_animation = self._animate(0.0, 1.0, FADE_TO_BLACK_MS, self._set_backdrop)
        self._backdrop_animation.finished.connect(self._reveal)
        self._backdrop_animation.start()

    def _reveal(self) -> None:
        if self._unlocked:
            return
        self._content_animation = self._animate(
            0.0, 1.0, FADE_IN_MS, self._effect.setOpacity
        )
        self._content_animation.start()

    def _finish(self) -> None:
        """The password was accepted: fade the plate, then the black, away."""
        self.entry.setEnabled(False)
        self.button.setEnabled(False)
        self._content_animation = self._animate(
            1.0, 0.0, FADE_OUT_MS, self._effect.setOpacity
        )
        self._content_animation.finished.connect(self._reveal_desktop)
        self._content_animation.start()

    def _reveal_desktop(self) -> None:
        self._closing_animation = self._animate(
            1.0, 0.0, REVEAL_DESKTOP_MS, self._set_backdrop
        )
        # exit(0), not quit(): quit() did not end the loop here while the
        # window's animations were alive, and an unlock that never exits would
        # leave a black screen over an unlocked session.
        self._closing_animation.finished.connect(lambda: QApplication.exit(0))
        self._closing_animation.start()

    def _animate(self, start: float, end: float, duration: int, apply) -> QVariantAnimation:
        animation = QVariantAnimation(self)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setDuration(duration)
        animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        animation.valueChanged.connect(apply)
        return animation

    def _set_backdrop(self, value: float) -> None:
        self._backdrop = float(value)
        self.update()

    def _tick(self) -> None:
        self.clock.setText(clock_text(datetime.now()))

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

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        # No shortcut may take the lock down. The password field handles the
        # keys that matter; everything else is simply swallowed.
        event.accept()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._unlocked:
            event.accept()
        else:
            event.ignore()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.fillRect(
            self.rect(),
            QColor(0, 0, 0, round(255 * self._backdrop)),
        )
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
        # One plate per output: a lock that leaves a second monitor showing
        # the desktop is not a lock.
        screens = self.screens() or [self.primaryScreen()]
        self.windows = [
            LockWindow(screen=screen) for screen in screens if screen is not None
        ]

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
