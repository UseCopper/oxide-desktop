"""The application launcher, under the launcher square.

A fixed 360x560 plate: a search field that filters as it is typed, the matching
applications in a list, and a foot with who is signed in and the two ways out
of the session. The whole search is a case-insensitive substring — nothing
cleverer, because the list is short and already in front of you.

The launcher takes the keyboard while it is up: a search field you have to
click into before typing is a search field that has already been clicked twice.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from . import desktop, easings, images
from .animation import Animate
from .surfaces import MENU_SLIDE, SLIDE_MS, ShieldedSurface

LAUNCHER_WIDTH = 360
LAUNCHER_HEIGHT = 560
ICON_SIZE = 18
LAUNCHER_GAP = 6
ACTION_ICON = 18
CONFIRM_FADE_MS = 180


class SearchField(QLineEdit):
    """The launcher's field, deciding its own navigation keys.

    Up and Down belong to the list, Escape and Super take the launcher back,
    and Return starts what is picked. The field never sees those first.
    """

    navigate = Signal(int)
    activated = Signal()
    taken_back = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.taken_back.emit()
            return
        if key in (Qt.Key.Key_Super_L, Qt.Key.Key_Super_R):
            self.taken_back.emit()
            return
        if key == Qt.Key.Key_Down:
            self.navigate.emit(1)
            return
        if key == Qt.Key.Key_Up:
            self.navigate.emit(-1)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Super+Return is a combination for whatever it means; it is not a
            # click on the row under the selection.
            if event.modifiers() & Qt.KeyboardModifier.MetaModifier:
                return
            self.activated.emit()
            return
        super().keyPressEvent(event)


class Launcher(ShieldedSurface):
    def __init__(self, panel, driver, parent=None) -> None:
        super().__init__(panel, driver, parent)
        self.plate = QFrame(self)
        self.plate.setObjectName("Launcher")
        self.plate.setFixedWidth(LAUNCHER_WIDTH)
        self.plate.resize(LAUNCHER_WIDTH, LAUNCHER_HEIGHT)
        self.set_content(self.plate)
        self._build()
        self._rows: list[QPushButton] = []
        self._apps_signature: tuple | None = None
        self._picked = -1
        self._filtered: list = []
        self._launcher = None
        self._closing = False
        self._confirmation: str | None = None
        self._action_button: QPushButton | None = None
        self._confirm_effect: QGraphicsOpacityEffect | None = None
        self._confirm_serial = 0
        self._confirm_height = 0

    def wants_keyboard(self) -> bool:
        return True

    def _build(self) -> None:
        outer = QVBoxLayout(self.plate)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(0)
        # Explicit gaps keep the base menu untouched while the answer grows:
        # layout spacing would appear for the first frame of the growth and
        # push everything above it up by one frame.

        self.search = SearchField(self.plate)
        self.search.setObjectName("LauncherSearch")
        self.search.setPlaceholderText("Search applications")
        self.search.textChanged.connect(self._filter)
        self.search.navigate.connect(self._move_selection)
        self.search.activated.connect(self._activate_picked)
        self.search.taken_back.connect(self.close_launcher)
        outer.addWidget(self.search)
        outer.addItem(
            QSpacerItem(0, 6, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        )

        self.scroll = QScrollArea(self.plate)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rows_widget = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_widget)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.rows_widget)
        outer.addWidget(self.scroll, 1)

        self.empty = QLabel("No applications match", self.plate)
        self.empty.setObjectName("LauncherEmpty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # It takes the list's place, so the foot stays on the bottom edge
        # whether the list has rows or not.
        self.empty.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.empty.hide()
        outer.addWidget(self.empty)
        outer.addItem(
            QSpacerItem(0, 6, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        )

        footer = QWidget(self.plate)
        footer.setObjectName("LauncherFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(2, 8, 2, 0)
        foot.setSpacing(8)
        avatar = QLabel(footer)
        avatar.setFixedSize(24, 24)
        avatar.setPixmap(images.avatar_pixmap(24))
        foot.addWidget(avatar, 0, Qt.AlignmentFlag.AlignVCenter)
        self.user_label = QLabel(self._user_name(), footer)
        self.user_label.setObjectName("LauncherUser")
        foot.addWidget(self.user_label, 1, Qt.AlignmentFlag.AlignVCenter)
        logout = QPushButton(footer)
        logout.setObjectName("LauncherAction")
        logout.setIcon(QIcon(images.asset_pixmap("logout.svg", ACTION_ICON)))
        logout.setIconSize(QSize(ACTION_ICON, ACTION_ICON))
        logout.setToolTip("Log out")
        logout.setFlat(True)
        logout.clicked.connect(
            lambda _checked=False, button=logout: self._action_pressed("logout", button)
        )
        foot.addWidget(logout)
        power = QPushButton(footer)
        power.setObjectName("LauncherAction")
        power.setIcon(QIcon(images.asset_pixmap("power.svg", ACTION_ICON)))
        power.setIconSize(QSize(ACTION_ICON, ACTION_ICON))
        power.setToolTip("Shut down")
        power.setFlat(True)
        power.clicked.connect(
            lambda _checked=False, button=power: self._action_pressed("shutdown", button)
        )
        foot.addWidget(power)
        outer.addWidget(footer)

        self.confirm_widget = QWidget(self.plate)
        self.confirm_widget.setObjectName("LauncherConfirm")
        self.confirm_widget.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True
        )
        confirm = QVBoxLayout(self.confirm_widget)
        confirm.setContentsMargins(12, 14, 12, 12)
        confirm.setSpacing(10)
        separator = QFrame(self.confirm_widget)
        separator.setObjectName("HeaderSeparator")
        separator.setFixedHeight(1)
        confirm.addWidget(separator)
        self.confirm_question = QLabel(self.confirm_widget)
        self.confirm_question.setObjectName("DialogQuestion")
        self.confirm_question.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        confirm.addWidget(self.confirm_question)
        answers = QWidget(self.confirm_widget)
        answers_row = QHBoxLayout(answers)
        answers_row.setContentsMargins(0, 0, 0, 0)
        answers_row.setSpacing(10)
        self.confirm_cancel = QPushButton("Cancel", answers)
        self.confirm_cancel.setObjectName("DialogButton")
        self.confirm_cancel.setFlat(True)
        self.confirm_cancel.clicked.connect(
            lambda _checked=False: self._cancel_confirmation()
        )
        answers_row.addWidget(self.confirm_cancel)
        answers_row.addStretch(1)
        self.confirm_button = QPushButton("Log out", answers)
        self.confirm_button.setObjectName("DialogButton")
        self.confirm_button.setProperty("kind", "confirm")
        self.confirm_button.clicked.connect(
            lambda _checked=False: self._confirm_action()
        )
        answers_row.addWidget(self.confirm_button)
        confirm.addWidget(answers)
        self.confirm_widget.hide()
        outer.addWidget(self.confirm_widget)
        self.growth_widget = QWidget(self.plate)
        self.growth_widget.setFixedHeight(0)
        self.growth_widget.hide()
        outer.addWidget(self.growth_widget)

    @staticmethod
    def _user_name() -> str:
        for variable in ("USER", "LOGNAME"):
            value = os.environ.get(variable)
            if value:
                return value
        return Path.home().name or "user"

    # ------------------------------------------------------------- lifecycle

    def toggle(self) -> None:
        from .app import debug

        if self.is_open() and not self._closing:
            debug("launcher closing")
            self.close_launcher()
        elif not self.is_open() and not self._closing:
            debug("launcher opening")
            self.open_launcher()

    def open_launcher(self) -> None:
        if self.is_open():
            return
        if not self.panel.channel.is_connected():
            # A menu that cannot start anything is worse than no menu.
            return
        self._closing = False
        if self._confirmation is not None:
            self._cancel_confirmation(animate=False)
        self.growth_widget.setFixedHeight(0)
        self.growth_widget.hide()
        self.plate.resize(LAUNCHER_WIDTH, LAUNCHER_HEIGHT)
        self._rebuild()
        self.search.clear()
        self._filter("")
        self._place()
        # The menu comes out of the bar and fades in, as it did before the port.
        self.open_at()
        self.panel.tooltips_suppressed(True)
        self.search.setFocus(Qt.FocusReason.OtherFocusReason)
        self.panel.grab_keyboard(True)

    def close_launcher(self) -> None:
        if not self.is_open() or self._closing:
            return
        self._cancel_confirmation(animate=False)
        try:
            ready = self._effect is not None and self._effect.isEnabled()
        except RuntimeError:
            ready = False
        if not ready:
            self._restore_plate_effect()
        self._closing = True
        self.panel.grab_keyboard(False)
        self.panel.tooltips_suppressed(False)
        distance = -MENU_SLIDE if self.panel.panel_position == "top" else MENU_SLIDE
        self._fade(
            self._effect.opacity(),
            0.0,
            SLIDE_MS,
            easings.ease_in,
            on_done=self._hidden,
        )
        self._move(distance, SLIDE_MS, easings.ease_in)

    def dismissed(self) -> None:
        self.close_launcher()

    def _place(self) -> None:
        bar = self.panel.bar_rect()
        x = 10
        if self.panel.panel_position == "bottom":
            y = bar.top() - self.plate.height() - LAUNCHER_GAP
        else:
            y = bar.bottom() + 1 + LAUNCHER_GAP
        self.place(QPoint(x, y))

    # ------------------------------------------------------- session answers

    def _action_pressed(self, what: str, button: QPushButton) -> None:
        if self._confirmation is not None:
            return
        self._confirmation = what
        self._action_button = button
        button.setEnabled(False)
        self.confirm_question.setText(
            "Log out now?" if what == "logout" else "Shut down now?"
        )
        self.confirm_button.setText("Log out" if what == "logout" else "Shut down")

        # An empty widget grows with the plate, so the app list keeps its size
        # and the new space stays empty until the answer fades in.
        self.confirm_widget.show()
        self.confirm_widget.adjustSize()
        self.confirm_widget.layout().activate()
        self._confirm_height = self.confirm_widget.height()
        self.confirm_widget.hide()
        self.growth_widget.show()
        self.growth_widget.setFixedHeight(0)

        self._confirm_serial += 1
        serial = self._confirm_serial
        self._fade_serial += 1

        if self._effect is not None:
            self._effect.setEnabled(False)

        def grow(eased: float) -> None:
            if serial == self._confirm_serial:
                height = round(self._confirm_height * eased)
                self.growth_widget.setFixedHeight(height)
                self.plate.resize(LAUNCHER_WIDTH, LAUNCHER_HEIGHT + height)

        def grown() -> None:
            if serial != self._confirm_serial:
                return
            self.growth_widget.setFixedHeight(0)
            self.growth_widget.hide()
            self.confirm_widget.show()
            effect = QGraphicsOpacityEffect(self.confirm_widget)
            effect.setOpacity(0.0)
            self.confirm_widget.setGraphicsEffect(effect)
            self._confirm_effect = effect
            Animate(
                self.driver,
                CONFIRM_FADE_MS,
                lambda t: t,
                lambda t: effect.setOpacity(t) if serial == self._confirm_serial else None,
                on_done=lambda: self._restore_plate_effect()
                if serial == self._confirm_serial
                else None,
            )

        Animate(self.driver, SLIDE_MS, easings.ease_out, grow, on_done=grown)

    def _restore_plate_effect(self) -> None:
        if self._confirm_effect is not None:
            self.confirm_widget.setGraphicsEffect(None)
            self._confirm_effect = None
        # Removing an effect deletes it, so the plate gets a fresh one.
        self._effect = QGraphicsOpacityEffect(self.plate)
        self._effect.setOpacity(1.0)
        self.plate.setGraphicsEffect(self._effect)

    def _cancel_confirmation(self, animate: bool = True) -> None:
        if self._confirmation is None:
            return
        self._confirmation = None
        self._confirm_serial += 1
        serial = self._confirm_serial

        if not animate:
            if self._confirm_effect is not None:
                self.confirm_widget.setGraphicsEffect(None)
                self._confirm_effect = None
            self.confirm_widget.hide()
            self.growth_widget.setFixedHeight(0)
            self.growth_widget.hide()
            if self._action_button is not None:
                self._action_button.setEnabled(True)
            self._action_button = None
            self.plate.resize(LAUNCHER_WIDTH, LAUNCHER_HEIGHT)
            self._place()
            self._restore_plate_effect()
            return

        effect = self._confirm_effect
        if effect is None:
            if self._effect is not None:
                self._effect.setEnabled(False)
            effect = QGraphicsOpacityEffect(self.confirm_widget)
            effect.setOpacity(1.0)
            self.confirm_widget.setGraphicsEffect(effect)
            self._confirm_effect = effect

        def fade_out(t: float) -> None:
            if serial == self._confirm_serial:
                effect.setOpacity(1.0 - t)

        def faded() -> None:
            if serial != self._confirm_serial:
                return
            effect.setOpacity(0.0)
            self.confirm_widget.setGraphicsEffect(None)
            self._confirm_effect = None
            self.confirm_widget.hide()
            self.growth_widget.setFixedHeight(self._confirm_height)
            self.growth_widget.show()
            if self._action_button is not None:
                self._action_button.setEnabled(True)
            self._action_button = None

            def shrink(eased: float) -> None:
                if serial == self._confirm_serial:
                    height = round(self._confirm_height * (1.0 - eased))
                    self.growth_widget.setFixedHeight(height)
                    self.plate.resize(LAUNCHER_WIDTH, LAUNCHER_HEIGHT + height)

            def shrunk() -> None:
                if serial != self._confirm_serial:
                    return
                self.growth_widget.setFixedHeight(0)
                self.growth_widget.hide()
                self.plate.resize(LAUNCHER_WIDTH, LAUNCHER_HEIGHT)
                self._place()
                self._restore_plate_effect()

            Animate(self.driver, SLIDE_MS, easings.ease_in, shrink, on_done=shrunk)

        Animate(
            self.driver,
            CONFIRM_FADE_MS,
            lambda t: t,
            fade_out,
            on_done=faded,
        )

    def _confirm_action(self) -> None:
        what = self._confirmation
        if what is None:
            return
        self._cancel_confirmation(animate=False)
        self.panel.confirm_session(what, self)

    # ----------------------------------------------------------------- list

    def _rebuild(self) -> None:
        # Keep the rows when the list has not changed. Replacing every button
        # while the menu is hidden leaves the plate's cached opacity effect
        # source stale, and the second open draws backgrounds without their
        # icons or labels.
        apps = desktop.apps()
        signature = tuple((app.id, app.label(), app.icon) for app in apps)
        if self._rows and signature == self._apps_signature:
            return
        self._apps_signature = signature
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rows = []
        for app in apps:
            button = QPushButton(app.label())
            button.setObjectName("LauncherRow")
            button.setFlat(True)
            # The label must not make the row wider than the launcher. Left to
            # its size hint, a long application name widened the scrolled
            # widget past the viewport, and the next open's
            # `ensureWidgetVisible` scrolled horizontally — pushing every row's
            # icon and text out of view behind a blank strip.
            button.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
            )
            button.setIcon(QIcon(images.icon_pixmap(app.icon, ICON_SIZE)))
            button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
            button.setStyleSheet("text-align: left;")
            button.setCursor(Qt.CursorShape.ArrowCursor)
            button.setProperty("app_id", app.id)
            button.clicked.connect(
                lambda _checked=False, key=app.id: self._launch(key)
            )
            self.rows_layout.addWidget(button)
            self._rows.append(button)
        self.rows_layout.addStretch(1)
        self._filtered = list(self._rows)

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        self._filtered = []
        for button in self._rows:
            app_id = button.property("app_id") or ""
            label = desktop.label(app_id)
            visible = not needle or needle in label.lower()
            button.setVisible(visible)
            if visible:
                self._filtered.append(button)
        self.empty.setVisible(not self._filtered)
        self.scroll.setVisible(bool(self._filtered))
        if self._filtered:
            self._pick(0)
        else:
            self._picked = -1

    def _pick(self, index: int) -> None:
        index = max(0, min(index, len(self._filtered) - 1))
        for position, button in enumerate(self._filtered):
            picked = position == index
            if button.property("picked") != picked:
                button.setProperty("picked", picked)
                button.style().unpolish(button)
                button.style().polish(button)
        self._picked = index
        self.scroll.ensureWidgetVisible(self._filtered[index], 0, 40)
        # The list never scrolls sideways; a stale horizontal offset puts the
        # rows' icons and labels off the left edge of the viewport.
        self.scroll.horizontalScrollBar().setValue(0)

    def _move_selection(self, step: int) -> None:
        if self._filtered:
            self._pick(max(0, min(self._picked + step, len(self._filtered) - 1)))

    def _activate_picked(self) -> None:
        if 0 <= self._picked < len(self._filtered):
            self._launch(self._filtered[self._picked].property("app_id"))

    def _launch(self, app_id: str) -> None:
        if not app_id:
            return
        self.panel.channel.send(f"launch\t{app_id}")
        self.close_launcher()

