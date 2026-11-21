"""The question a logout or a shutdown asks.

Session ends are the two things in a desktop that cannot be taken back, so they
are asked about away from the menu that holds them: the screen dims (the
compositor draws that), the question is the only thing on it, and the answer
has to be said out loud.

The apps that were asked to close are listed one row each, with what they are
doing at the end of the row. Once the grace period is over and an app still
will not close, the button that overrules it arrives — after three seconds,
because ending a session by somebody still clicking is not an answer.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve, QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import desktop, images
from .surfaces import ShieldedSurface

ANYWAY_DELAY_MS = 3000
ICON_SIZE = 18
PLATE_WIDTH = 440


@dataclass
class ClosingApp:
    app_id: str
    name: str
    status: QLabel
    row: QFrame


class SessionDialog(ShieldedSurface):
    def __init__(self, panel, parent=None) -> None:
        super().__init__(panel, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("DialogPlate")
        self.plate.setMinimumWidth(PLATE_WIDTH)
        self.set_content(self.plate)
        self._state = "none"
        self._action: str | None = None
        self._apps: dict[int, ClosingApp] = {}
        self._launcher = None
        self._build()
        self._anyway = QTimer(self)
        self._anyway.setSingleShot(True)
        self._anyway.setInterval(ANYWAY_DELAY_MS)
        self._anyway.timeout.connect(self._show_anyway)

    def wants_keyboard(self) -> bool:
        return True

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(14)
        self.question = QLabel("Log out now?", self.plate)
        self.question.setObjectName("DialogQuestion")
        self.question.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        outer.addWidget(self.question)

        self.apps_widget = QWidget(self.plate)
        self.apps = QVBoxLayout(self.apps_widget)
        self.apps.setContentsMargins(0, 0, 0, 0)
        self.apps.setSpacing(6)
        self.apps_widget.hide()
        outer.addWidget(self.apps_widget)

        answers = QWidget(self.plate)
        row = QHBoxLayout(answers)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.cancel = QPushButton("Cancel", answers)
        self.cancel.setObjectName("DialogButton")
        self.cancel.setFlat(True)
        self.cancel.clicked.connect(self.cancel_session)
        self.confirm = QPushButton("Log out", answers)
        self.confirm.setObjectName("DialogButton")
        self.confirm.setProperty("kind", "confirm")
        self.confirm.clicked.connect(self._confirmed)
        row.addWidget(self.cancel)
        row.addStretch(1)
        row.addWidget(self.confirm)
        outer.addWidget(answers)

    # ------------------------------------------------------------- lifecycle

    def ask(self, what: str, launcher=None) -> None:
        self._action = what
        self._launcher = launcher
        self._state = "asking"
        self._apps.clear()
        self._clear_apps()
        self.question.setText("Log out now?" if what == "logout" else "Shut down now?")
        self.confirm.setText("Log out" if what == "logout" else "Shut down")
        self.confirm.setVisible(True)
        self.confirm.setEnabled(True)
        self._resize_and_center()
        self.show()
        self.raise_()
        self.panel.update_mask()
        self.panel.tooltips_suppressed(True)
        self.fade_in(180)
        self.cancel.setFocus(Qt.FocusReason.OtherFocusReason)
        self.panel.grab_keyboard(True)
        self.panel.channel.send("dim\t1")
        from .app import debug
        debug(f"dialog top child at plate: {self.panel.childAt(self.mapTo(self.panel, self.plate.pos()))}")

    def cancel_session(self) -> None:
        if self._state == "closing":
            self.panel.channel.send("cancel")
        self._close()

    def _close(self) -> None:
        if not self.is_open():
            return
        self._state = "none"
        self.panel.grab_keyboard(False)
        self.panel.tooltips_suppressed(False)
        self.panel.channel.send("dim\t0")
        self._anyway.stop()
        self._closing = True
        self._animate_fade(self._effect.opacity(), 0.0, 180, QEasingCurve.Type.InOutQuad)

    def dismissed(self) -> None:
        self.cancel_session()

    # ---------------------------------------------------------------- answer

    def _confirmed(self) -> None:
        if self._state == "asking":
            self._launcher_close()
            self._state = "closing"
            message = "logout" if self._action == "logout" else "shutdown"
            self.panel.channel.send(message)
            self.question.setText(
                "Logging out" if self._action == "logout" else "Shutting down"
            )
            self.confirm.setText(
                "Log out anyway" if self._action == "logout" else "Shut down anyway"
            )
            self._fill_closing()
            # The overrule button is not offered while the apps are still being
            # given their chance: it arrives after ANYWAY_DELAY_MS.
            self.confirm.setVisible(False)
            self.confirm.setEnabled(False)
            self._anyway.start()
            self._resize_and_center()
        elif self._state == "closing":
            self.panel.channel.send("force")
            self._close()

    def _launcher_close(self) -> None:
        launcher = self._launcher
        self._launcher = None
        if launcher is not None:
            launcher.close_launcher()

    def _show_anyway(self) -> None:
        if self._state != "closing":
            return
        self.confirm.setVisible(True)
        self.confirm.setEnabled(True)
        self._resize_and_center()

    # ----------------------------------------------------------- closing list

    def _clear_apps(self) -> None:
        while self.apps.count():
            item = self.apps.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.apps_widget.setVisible(False)

    def _fill_closing(self) -> None:
        self._clear_apps()
        for window in self.panel.windows:
            key = window.app_id or f"#{window.id}"
            row = QFrame(self.apps_widget)
            row.setObjectName("DialogAppRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 7, 10, 7)
            line.setSpacing(8)
            icon = QLabel(row)
            icon.setPixmap(images.icon_pixmap(desktop.icon(key), ICON_SIZE))
            line.addWidget(icon)
            name = QLabel(desktop.label(key), row)
            name.setObjectName("DialogApp")
            line.addWidget(name, 1)
            status = QLabel("Quitting", row)
            status.setObjectName("DialogStatus")
            status.setMinimumWidth(90)
            status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(status)
            self.apps.addWidget(row)
            self._apps[window.id] = ClosingApp(key, desktop.label(key), status, row)
        self.apps_widget.setVisible(bool(self._apps))

    def closing(self, ids: tuple[int, ...]) -> None:
        for identifier, app in self._apps.items():
            if identifier in ids:
                app.status.setText("Quitting")
                app.status.setProperty("state", "quitting")
            else:
                app.status.setText("Quitted")
                app.status.setProperty("state", "quitted")
                app.row.setProperty("state", "quitted")
            self._repolish(app)

    def refusing(self, ids: tuple[int, ...]) -> None:
        for identifier, app in self._apps.items():
            if identifier in ids:
                app.status.setText("Not quitting")
                app.status.setProperty("state", "refusing")
            else:
                app.status.setText("Quitted")
                app.status.setProperty("state", "quitted")
            self._repolish(app)

    @staticmethod
    def _repolish(app: ClosingApp) -> None:
        for widget in (app.row, app.status):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    # -------------------------------------------------------------- geometry

    def _resize_and_center(self) -> None:
        self.plate.adjustSize()
        size = self.plate.sizeHint()
        width = max(PLATE_WIDTH, size.width())
        self.plate.setFixedWidth(width)
        self.plate.adjustSize()
        height = self.plate.height()
        window = self.panel.window_size()
        self.place(
            QPoint(
                (window.width() - width) // 2,
                (window.height() - height) // 2 - 30,
            )
        )

    # ---------------------------------------------------------------- events

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_session()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.cancel.hasFocus():
                self.cancel_session()
            elif self.confirm.isVisible() and self.confirm.isEnabled():
                self._confirmed()
        event.accept()
