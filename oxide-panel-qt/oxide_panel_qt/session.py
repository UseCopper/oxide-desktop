"""The question a logout or a shutdown asks.

Session ends are the two things in a desktop that cannot be taken back, so they
are asked about away from the menu that holds them: the screen dims (the
compositor draws that), the question is the only thing on it, and the answer
has to be said out loud.

The motion is the old panel's: changing the question's shape fades what is on
the plate out in linear time while the plate eases to its new size, then the
new shape fades in; the button that overrules the apps arrives only after three
seconds, on its own linear fade.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import desktop, easings, images
from .animation import Animate
from .surfaces import ShieldedSurface

ANYWAY_DELAY_MS = 3000
ICON_SIZE = 18
MENU_FADE_MS = 180
PLATE_WIDTH = 440


@dataclass
class ClosingApp:
    app_id: str
    name: str
    status: QLabel
    row: QFrame


class SessionDialog(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("DialogPlate")
        self.set_content(self.plate)
        self._state = "none"
        self._action: str | None = None
        self._apps: dict[int, ClosingApp] = {}
        self._launcher = None
        self._size_serial = 0
        self._content_serial = 0
        self._build()
        self._anyway = QTimer(self)
        self._anyway.setSingleShot(True)
        self._anyway.setInterval(ANYWAY_DELAY_MS)
        self._anyway.timeout.connect(self._show_anyway)

    def wants_keyboard(self) -> bool:
        return True

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(18, 12, 18, 12)
        outer.setSpacing(0)
        self.content_widget = QWidget(self.plate)
        self._content_effect = QGraphicsOpacityEffect(self.content_widget)
        self._content_effect.setOpacity(1.0)
        self.content_widget.setGraphicsEffect(self._content_effect)
        inner = QVBoxLayout(self.content_widget)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(14)
        self.question = QLabel("Log out now?", self.content_widget)
        self.question.setObjectName("DialogQuestion")
        self.question.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        inner.addWidget(self.question)

        self.apps_widget = QWidget(self.content_widget)
        self.apps = QVBoxLayout(self.apps_widget)
        self.apps.setContentsMargins(0, 0, 0, 0)
        self.apps.setSpacing(6)
        self.apps_widget.hide()
        inner.addWidget(self.apps_widget)

        answers = QWidget(self.content_widget)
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
        inner.addWidget(answers)
        outer.addWidget(self.content_widget)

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
        self._content_effect.setOpacity(1.0)
        # Show first, then measure: a layout that has never been activated
        # (which is every hidden widget) reports a size hint that ignores the
        # stylesheet's padding, and resizing to that clipped the answers.
        self.show()
        self.raise_()
        self.plate.layout().activate()
        self.content_widget.layout().activate()
        hint = self.plate.sizeHint()
        self.plate.resize(max(PLATE_WIDTH, hint.width()), max(1, hint.height()))
        self._center()
        self.panel.update_mask()
        self.panel.tooltips_suppressed(True)
        self._effect.setOpacity(0.0)
        self._fade(0.0, 1.0, MENU_FADE_MS, easings.ease_in_out)
        self.cancel.setFocus(Qt.FocusReason.OtherFocusReason)
        self.panel.grab_keyboard(True)
        self.panel.channel.send("dim\t1")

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
        self._fade(
            self._effect.opacity(),
            0.0,
            MENU_FADE_MS,
            easings.ease_in_out,
            on_done=self._hidden,
        )

    def dismissed(self) -> None:
        self.cancel_session()

    # ---------------------------------------------------------------- answer

    def _confirmed(self) -> None:
        if self._state == "asking":
            self._launcher_close()
            self._state = "closing"
            message = "logout" if self._action == "logout" else "shutdown"
            self.panel.channel.send(message)
            self._fill_closing()
            self._apps_widget_visible(False)
            self._shape_for_closing(anyway=False)
            target = self._measured_size()
            self._transition_to(target, then=self._closing_revealed)
            self._anyway.start()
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
        self.confirm.setGraphicsEffect(None)
        target = self._measured_size()
        # The plate grows to fit the answer, and only the answer fades in.
        self._resize_to(target)
        self._answer_effect = QGraphicsOpacityEffect(self.confirm)
        self._answer_effect.setOpacity(0.0)
        self.confirm.setGraphicsEffect(self._answer_effect)
        serial = self._content_serial + 1
        self._content_serial = serial

        def value(t: float) -> None:
            if serial != self._content_serial:
                return
            self._answer_effect.setOpacity(t)

        Animate(self.driver, MENU_FADE_MS, lambda t: t, value)

    def _closing_revealed(self) -> None:
        self._apps_widget_visible(True)
        self._fade_content_in()

    # ----------------------------------------------------------- closing list

    def _clear_apps(self) -> None:
        while self.apps.count():
            item = self.apps.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.apps_widget.setVisible(False)

    def _apps_widget_visible(self, visible: bool) -> None:
        self.apps_widget.setVisible(visible)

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

    def _shape_for_closing(self, anyway: bool) -> None:
        self.question.setText(
            "Logging out" if self._action == "logout" else "Shutting down"
        )
        self.confirm.setText(
            "Log out anyway" if self._action == "logout" else "Shut down anyway"
        )
        self.confirm.setVisible(anyway)
        self.confirm.setEnabled(anyway)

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

    def _measured_size(self):
        from PySide6.QtCore import QSize

        self.plate.layout().activate()
        hint = self.plate.sizeHint()
        width = max(PLATE_WIDTH, hint.width())
        return QSize(width, max(1, hint.height()))

    def _resize_to(self, target, animate: bool = True) -> None:
        start = self.plate.size()
        self._size_serial += 1
        serial = self._size_serial

        def apply(width: int, height: int) -> None:
            if serial != self._size_serial:
                return
            self.plate.resize(max(1, width), max(1, height))
            self._center()

        if not animate:
            apply(target.width(), target.height())
            return
        span = target - start

        def value(eased: float) -> None:
            apply(
                round(start.width() + span.width() * eased),
                round(start.height() + span.height() * eased),
            )

        Animate(self.driver, MENU_FADE_MS, easings.ease_in_out, value,
                on_done=lambda: apply(target.width(), target.height()))

    def _transition_to(self, target, then=None) -> None:
        """Fade the old shape out linearly while the plate eases to the new size."""
        start = self.plate.size()
        self._size_serial += 1
        serial = self._size_serial
        self._content_serial += 1
        content_serial = self._content_serial
        span = target - start

        def value(t: float) -> None:
            if serial != self._size_serial:
                return
            self.plate.resize(
                max(1, round(start.width() + span.width() * easings.ease_in_out(t))),
                max(1, round(start.height() + span.height() * easings.ease_in_out(t))),
            )
            self._center()
            if content_serial == self._content_serial:
                self._content_effect.setOpacity(1.0 - t)

        def done() -> None:
            if serial != self._size_serial:
                return
            self.plate.resize(target.width(), target.height())
            self._center()
            self._content_effect.setOpacity(0.0)
            if then is not None:
                then()

        # Linear in time for the content (the old panel's "a curve on the way
        # out is a curve nobody sees"); the plateau size is on the smoothstep.
        Animate(self.driver, MENU_FADE_MS, lambda t: t, value, on_done=done)

    def _fade_content_in(self) -> None:
        self._content_serial += 1
        serial = self._content_serial

        def value(t: float) -> None:
            if serial != self._content_serial:
                return
            self._content_effect.setOpacity(t)

        Animate(self.driver, MENU_FADE_MS, lambda t: t, value)

    def _center(self) -> None:
        window = self.panel.window_size()
        self.place(
            QPoint(
                (window.width() - self.plate.width()) // 2,
                (window.height() - self.plate.height()) // 2 - 30,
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
