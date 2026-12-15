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
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from . import desktop, easings, images
from .animation import Animate
from .surfaces import ShieldedSurface

# How long quitting may take before the blocking-apps dialog pops up. The
# quick menu already asked the question; this dialog only ever appears when
# something is stuck.
STUCK_DELAY_MS = 5000
ICON_SIZE = 18
MENU_FADE_MS = 180


@dataclass
class ClosingApp:
    app_id: str
    windows: list[int]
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
        self._apps: dict[str, ClosingApp] = {}
        self._launcher = None
        self._size_serial = 0
        self._content_effect: QGraphicsOpacityEffect | None = None
        self._build()
        self._stuck = QTimer(self)
        self._stuck.setSingleShot(True)
        self._stuck.setInterval(STUCK_DELAY_MS)
        self._stuck.timeout.connect(self._show_stuck)

    def wants_keyboard(self) -> bool:
        return True

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.content_widget = QWidget(self.plate)
        inner = QVBoxLayout(self.content_widget)
        # The padding belongs to the content, not the plate's layout: the
        # content then covers the whole plate interior, which keeps its opacity
        # effect aligned at fractional display scales.
        inner.setContentsMargins(18, 12, 18, 12)
        inner.setSpacing(18)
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
        self.answers_row = row
        self.cancel = QPushButton("Cancel", answers)
        self.cancel.setObjectName("DialogButton")
        self.cancel.setFlat(True)
        self.cancel.clicked.connect(self.cancel_session)
        self.confirm = QPushButton("Log out", answers)
        self.confirm.setObjectName("DialogButton")
        self.confirm.setProperty("kind", "confirm")
        self.confirm.clicked.connect(self._confirmed)
        row.addWidget(self.cancel)
        # The space between the answers goes when the answer at the end of it
        # does, so a lone Cancel is centred rather than sitting on the left.
        self.answer_gap = QSpacerItem(
            0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )
        row.addItem(self.answer_gap)
        row.addWidget(self.confirm)
        inner.addWidget(answers)
        outer.addWidget(self.content_widget)

    # ----------------------------------------------------------- one effect

    def _put_effect_on_content(self) -> QGraphicsOpacityEffect:
        """Move the surface's effect from the plate to its inner content.

        Two nested QGraphicsOpacityEffects make Qt refuse to paint the plate.
        Only one is alive at a time; the plate's is reattached afterwards.
        """
        self.plate.setGraphicsEffect(None)
        effect = QGraphicsOpacityEffect(self.content_widget)
        effect.setOpacity(1.0)
        self.content_widget.setGraphicsEffect(effect)
        self._content_effect = effect
        return effect

    def _restore_plate_effect(self) -> None:
        if self._content_effect is not None:
            self.content_widget.setGraphicsEffect(None)
            self._content_effect = None
        # Removing an effect deletes it, so the plate gets a fresh one.
        self._effect = QGraphicsOpacityEffect(self.plate)
        self._effect.setOpacity(1.0)
        self.plate.setGraphicsEffect(self._effect)

    # ------------------------------------------------------------- lifecycle

    def prewarm(self) -> None:
        """Pay the measuring pass once, at idle.

        Every ask measures the plate before showing it, and the first ask
        also paid for polish and font metrics inside the click. Measure and
        render once while hidden so the first real ask only has to type.
        """
        self.ensurePolished()
        self.plate.ensurePolished()
        self.plate.adjustSize()
        self.plate.layout().activate()
        self._measured_size()
        self.plate.grab()

    def ask(self, what: str, launcher=None) -> None:
        self._action = what
        self._launcher = launcher
        self._state = "asking"
        self._apps.clear()
        self._clear_apps()
        self.question.setText("Log out now?" if what == "logout" else "Shut down now?")
        self.question.setVisible(True)
        self.confirm.setText("Log out" if what == "logout" else "Shut down")
        self.confirm.setVisible(True)
        self.confirm.setEnabled(True)
        self._layout_answers(two=True)
        # Show first, then measure: a layout that has never been activated
        # (which is every hidden widget) reports a size hint that ignores the
        # stylesheet's padding, and resizing to that clipped the answers.
        self.show()
        self.raise_()
        self._effect.setOpacity(1.0)
        hint = self._measured_size()
        self.plate.resize(hint)
        self.plate.layout().activate()
        self.content_widget.layout().activate()
        # The activated layout can report a different answer width at a
        # fractional scale. Re-measure before the effect captures its source.
        hint = self._measured_size()
        self.plate.resize(hint)
        self.plate.layout().activate()
        self.content_widget.layout().activate()
        # Recreate the effect only after the plate has its final size: an
        # effect built at the old size paints the grown plate offset at
        # fractional scales.
        self._refresh_effect()
        self._effect.setOpacity(1.0)
        self._center()
        self.panel.update_mask()
        self.panel.tooltips_suppressed(True)
        self._effect.setOpacity(0.0)
        self._fade(0.0, 1.0, MENU_FADE_MS, easings.ease_out)
        self.cancel.setFocus(Qt.FocusReason.OtherFocusReason)
        self.panel.grab_keyboard(True)
        self.panel.channel.send("dim\t1")

    def begin_closing(self, what: str) -> None:
        """Start quitting in the background without showing anything.

        The quick menu already asked the question, so there is nothing to
        say here: the "Logging out..." state never pops up. The dialog only
        appears if quitting stalls past STUCK_DELAY_MS.
        """
        self._action = what
        self._launcher = None
        self._apps.clear()
        self._clear_apps()
        self.question.setVisible(False)
        self.confirm.setText("Log out anyway" if what == "logout" else "Shut down anyway")
        self.confirm.setVisible(False)
        self.confirm.setEnabled(False)
        self._layout_answers(two=False)
        self._fill_closing()
        self._apps_widget_visible(False)
        self._start_closing()

    def _open_dialog(self) -> None:
        """Show the plate, measured and centred, with a fade-in."""
        self.show()
        self.raise_()
        self._effect.setOpacity(1.0)
        hint = self._measured_size()
        self.plate.resize(hint)
        self.plate.layout().activate()
        self.content_widget.layout().activate()
        # Re-measure after the layout has activated: a layout that has never
        # been activated reports a size hint that ignores the stylesheet's
        # padding, and clipped the answers before.
        hint = self._measured_size()
        self.plate.resize(hint)
        self.plate.layout().activate()
        self.content_widget.layout().activate()
        # Recreate the effect only after the plate has its final size: an
        # effect built at the old size paints the grown plate offset at
        # fractional scales.
        self._refresh_effect()
        self._effect.setOpacity(1.0)
        self._center()
        self.panel.update_mask()
        self.panel.tooltips_suppressed(True)
        self._effect.setOpacity(0.0)
        self._fade(0.0, 1.0, MENU_FADE_MS, easings.ease_out)
        self.cancel.setFocus(Qt.FocusReason.OtherFocusReason)
        self.panel.grab_keyboard(True)
        self.panel.channel.send("dim\t1")

    def _start_closing(self) -> None:
        self._state = "closing"
        message = "logout" if self._action == "logout" else "shutdown"
        self.panel.channel.send(message)
        self._stuck.start()

    def cancel_session(self) -> None:
        if self._state == "closing":
            self.panel.channel.send("cancel")
        quick = getattr(self.panel, "quick", None)
        if quick is not None:
            quick._set_confirming(False)
        self._close()

    def close_for_session_end(self) -> None:
        """Take the dialog down when the desktop starts leaving."""
        self._close()

    def _close(self) -> None:
        if not self.is_open():
            return
        self._state = "none"
        self._size_serial += 1
        if self._content_effect is not None:
            self._restore_plate_effect()
        self.panel.grab_keyboard(False)
        self.panel.tooltips_suppressed(False)
        self.panel.channel.send("dim\t0")
        self._stuck.stop()
        self._fade(
            self._effect.opacity(),
            0.0,
            MENU_FADE_MS,
            easings.ease_in,
            on_done=self._hidden,
        )

    def reposition(self) -> None:
        if self.is_open():
            self._center()

    def dismissed(self) -> None:
        self.cancel_session()

    # ---------------------------------------------------------------- answer

    def _confirmed(self) -> None:
        if self._state == "asking":
            self._launcher_close()
            self._fill_closing()
            self._shape_for_closing(anyway=False)
            self._start_closing()
            self._apps_widget_visible(True)
            target = self._measured_size()
            self._apps_widget_visible(False)
            self._transition_to(target, then=self._closing_revealed)
        elif self._state == "closing":
            self.panel.channel.send("force")
            self._close()

    def _launcher_close(self) -> None:
        launcher = self._launcher
        self._launcher = None
        if launcher is not None:
            launcher.close_launcher()

    def is_closing(self) -> bool:
        return self._state == "closing"

    def _show_stuck(self) -> None:
        if self._state != "closing":
            return
        self._fill_closing()
        self._shape_for_closing(anyway=True)
        self._apps_widget_visible(True)
        if not self.isVisible():
            self._open_dialog()
        else:
            # The fallback dialog asked first and is already up; it only
            # needs room for the rows and the anyway answer.
            target = self._measured_size()
            # The plate grows to fit the answer. The answer is not given its
            # own opacity effect: effects inside the plate's own fade recurse
            # and make Qt refuse to paint the dialog.
            self._resize_to(target)

    def _closing_revealed(self) -> None:
        self._apps_widget_visible(True)

    # ----------------------------------------------------------- closing list

    def _clear_apps(self) -> None:
        while self.apps.count():
            item = self.apps.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # Hide and detach now: deleteLater alone can leave the swept
                # row visible (and findable) until the loop gets around to it.
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.apps_widget.setVisible(False)

    def _apps_widget_visible(self, visible: bool) -> None:
        self.apps_widget.setVisible(visible)

    def _fill_closing(self) -> None:
        self._clear_apps()
        # One app is one row, however many of its windows are in the way — the
        # old panel grouped by app id, not by window.
        groups: dict[str, list] = {}
        for window in self.panel.windows:
            groups.setdefault(window.app_id or "", []).append(window)
        for key, windows in groups.items():
            entry = desktop.lookup(key) if key else None
            label = entry.label() if entry is not None else windows[0].title
            icon_name = entry.icon if entry is not None else desktop.FALLBACK_ICON
            row = QFrame(self.apps_widget)
            row.setObjectName("DialogAppRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 7, 10, 7)
            line.setSpacing(8)
            icon = QLabel(row)
            icon.setPixmap(images.icon_pixmap(icon_name, ICON_SIZE))
            line.addWidget(icon)
            name = QLabel(label, row)
            name.setObjectName("DialogApp")
            line.addWidget(name, 1)
            status = QLabel("Quitting", row)
            status.setObjectName("DialogStatus")
            status.setMinimumWidth(90)
            status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(status)
            self.apps.addWidget(row)
            self._apps[key] = ClosingApp(
                key, [window.id for window in windows], label, status, row
            )

    def _shape_for_closing(self, anyway: bool) -> None:
        # No "Logging out..." question: the stuck dialog only ever lists the
        # blocking apps with an anyway answer. The question belongs to the
        # asking state (and the quick menu), not to closing.
        self.question.setVisible(False)
        self.confirm.setText(
            "Log out anyway" if self._action == "logout" else "Shut down anyway"
        )
        self.confirm.setVisible(anyway)
        self.confirm.setEnabled(anyway)
        self._layout_answers(two=anyway)

    def _layout_answers(self, two: bool) -> None:
        """Two answers at the row's ends, or one on its own in the middle."""
        if two:
            if self.answers_row.indexOf(self.answer_gap) < 0:
                self.answers_row.insertItem(1, self.answer_gap)
            self.answers_row.setAlignment(Qt.AlignmentFlag.AlignLeft)
        else:
            if self.answers_row.indexOf(self.answer_gap) >= 0:
                self.answers_row.removeItem(self.answer_gap)
            self.answers_row.setAlignment(Qt.AlignmentFlag.AlignHCenter)

    def closing(self, ids: tuple[int, ...]) -> None:
        for app in self._apps.values():
            if any(identifier in ids for identifier in app.windows):
                self._set_status(app, "Quitting", "quitting")
            else:
                self._set_status(app, "Quitted", "quitted")

    def refusing(self, ids: tuple[int, ...]) -> None:
        for app in self._apps.values():
            if any(identifier in ids for identifier in app.windows):
                self._set_status(app, "Not quitting", "refusing")
            else:
                self._set_status(app, "Quitted", "quitted")

    @classmethod
    def _set_status(cls, app: ClosingApp, word: str, state: str) -> None:
        """Set the word and the row state, clearing the other states first."""
        app.status.setText(word)
        app.status.setProperty("state", state)
        app.row.setProperty("state", "quitted" if state == "quitted" else "")
        cls._repolish(app)

    @staticmethod
    def _repolish(app: ClosingApp) -> None:
        for widget in (app.row, app.status):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    # -------------------------------------------------------------- geometry

    def _measured_size(self):
        from PySide6.QtCore import QSize

        # The style is applied after these widgets are built; force it to
        # settle before asking for metrics, or the plate is measured with the
        # previous font and the answers hang over its right edge.
        self.plate.ensurePolished()
        self.content_widget.ensurePolished()
        self.question.ensurePolished()
        self.cancel.ensurePolished()
        self.confirm.ensurePolished()
        self.plate.layout().activate()
        self.content_widget.layout().activate()
        hint = self.plate.sizeHint().expandedTo(self.plate.minimumSizeHint())
        # The answers row is the widest thing in the plate. Trusting only the
        # plate's hint has clipped it before, because the hint does not
        # necessarily include the frame's border or the style's button padding.
        margins = self.plate.layout().contentsMargins()
        content_margins = self.content_widget.layout().contentsMargins()
        answers = self.answers_row.sizeHint().width()
        needed = (
            answers
            + margins.left()
            + margins.right()
            + content_margins.left()
            + content_margins.right()
            + 2  # the plate's 1px border on each side
        )
        if hint.width() < needed:
            hint.setWidth(needed)
        return QSize(max(1, hint.width()), max(1, hint.height()))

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
        """Fade the content out, ease the plate to its new size, fade it in.

        The three steps are sequential: a shape change reads as one action only
        when the old content is gone before the plate moves and the new content
        arrives after it has landed.
        """
        effect = self._put_effect_on_content()
        self._fade_serial += 1
        self._size_serial += 1
        serial = self._size_serial
        start = self.plate.size()
        span = target - start

        def fade_out(t: float) -> None:
            if serial == self._size_serial:
                effect.setOpacity(1.0 - t)

        def resize_then_fade_in() -> None:
            if serial != self._size_serial:
                return
            effect.setOpacity(0.0)

            def resize(eased: float) -> None:
                if serial != self._size_serial:
                    return
                self.plate.resize(
                    max(1, round(start.width() + span.width() * eased)),
                    max(1, round(start.height() + span.height() * eased)),
                )
                self._center()

            def resized() -> None:
                if serial != self._size_serial:
                    return
                self.plate.resize(target.width(), target.height())
                self._center()

                def fade_in(t: float) -> None:
                    if serial == self._size_serial:
                        effect.setOpacity(t)

                def faded_in() -> None:
                    if serial != self._size_serial:
                        return
                    self._restore_plate_effect()
                    if then is not None:
                        then()

                Animate(self.driver, MENU_FADE_MS, lambda t: t, fade_in, on_done=faded_in)

            Animate(self.driver, MENU_FADE_MS, easings.ease_out, resize, on_done=resized)

        Animate(self.driver, MENU_FADE_MS, lambda t: t, fade_out, on_done=resize_then_fade_in)

    def _center(self) -> None:
        window = self.panel.window_size()
        self.place(
            QPoint(
                (window.width() - self.plate.width()) // 2,
                (window.height() - self.plate.height()) // 2,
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
