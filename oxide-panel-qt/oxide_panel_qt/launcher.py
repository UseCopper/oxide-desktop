"""The application launcher, under the launcher square.

A fixed 360x560 plate: a search field that filters as it is typed, the matching
applications in a list, and a foot with who is signed in and the two ways out
of the session. The whole search is a case-insensitive substring — nothing
cleverer, because the list is short and already in front of you.

The launcher takes the keyboard while it is up: a search field you have to
click into before typing is a search field that has already been clicked twice.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from . import desktop, easings, images, tasks
from .surfaces import MENU_SLIDE, SLIDE_MS, ShieldedSurface

LAUNCHER_WIDTH = 360
LAUNCHER_HEIGHT = 560
ICON_SIZE = 18
LAUNCHER_GAP = 6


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

    # ------------------------------------------------------------- lifecycle

    def toggle(self) -> None:
        from .app import debug

        if self.is_open() and not self._closing:
            debug("launcher closing")
            self.close_launcher()
        elif not self.is_open() and not self._closing:
            debug("launcher opening")
            self.open_launcher()

    def prewarm(self) -> None:
        """Scan the desktop off-thread and build the rows at idle.

        The first open used to pay for the whole .desktop scan plus every row
        icon decode inside the click. The scan runs in a worker; the rows and
        icons are built on the GUI thread once the cache is warm, so the first
        real open finds them already there (`_rebuild`'s signature guard keeps
        them) and only has to filter and place.
        """

        def scan():
            desktop.apps()

        def build(_result) -> None:
            if self.is_open() or self._closing:
                return
            self._rebuild()
            self._filter("")
            self.plate.adjustSize()
            self.plate.grab()

        tasks.run_async(scan, done=build)

    def open_launcher(self) -> None:
        if self.is_open():
            return
        if not self.panel.channel.is_connected():
            # A menu that cannot start anything is worse than no menu.
            return
        self._closing = False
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

    def reposition(self) -> None:
        if self.is_open():
            self._place()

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

