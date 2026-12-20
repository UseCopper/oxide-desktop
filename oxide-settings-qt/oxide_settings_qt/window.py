"""The settings window: sidebar, search, and stacked pages."""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QModelIndex,
    QParallelAnimationGroup,
    QPersistentModelIndex,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .tasks import run_async
from .pages import (
    AboutPage,
    AppearancePage,
    BluetoothPage,
    DateTimePage,
    DisplayPage,
    DriversPage,
    KeyboardPage,
    MousePage,
    NetworkPage,
    PowerPage,
    PrintersPage,
    QuickSettingsPage,
    SoundPage,
    StoragePage,
    UsersPage,
    WifiPage,
)


class SlidingStack(QWidget):
    """A page host that scrolls the old view out and the new one in.

    The direction follows the sidebar: moving to a category further down the
    list carries the content up, and moving back carries it down.
    """

    DURATION = 260

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pages: list[QWidget] = []
        self._current = -1
        self._animation: QParallelAnimationGroup | None = None
        self._old: QWidget | None = None
        self._new: QWidget | None = None
        self._overlay: QLabel | None = None

    def addWidget(self, page: QWidget) -> int:
        page.setParent(self)
        page.setGeometry(self.rect())
        page.hide()
        self._pages.append(page)
        if self._current < 0:
            self._current = 0
            page.show()
        return len(self._pages) - 1

    def currentIndex(self) -> int:
        return self._current

    def setCurrentIndex(self, index: int) -> None:
        if index < 0 or index >= len(self._pages):
            return
        if index == self._current and self._animation is None:
            self._pages[index].show()
            return
        if self._animation is not None:
            self._finish_animation()
        old_index = self._current
        if old_index < 0:
            self._current = index
            self._pages[index].setGeometry(self.rect())
            self._pages[index].show()
            return

        old = self._pages[old_index]
        new = self._pages[index]
        self._current = index
        if old is new:
            old.setGeometry(self.rect())
            old.show()
            return

        height = self.height()
        if height <= 0:
            old.hide()
            new.setGeometry(self.rect())
            new.show()
            return

        # A snapshot of the outgoing page is what slides away. The live page
        # stays underneath it, so a scroll position or a focused control does
        # not have to be rebuilt for the animation.
        overlay = QLabel(self)
        overlay.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        overlay.setPixmap(old.grab())
        overlay.setGeometry(self.rect())
        overlay.raise_()
        overlay.show()
        self._overlay = overlay
        self._old = old
        self._new = new
        old.hide()

        new.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        moving_up = index > old_index
        old_end = QPoint(0, -height if moving_up else height)
        new_start = QPoint(0, height if moving_up else -height)
        new.setGeometry(0, new_start.y(), self.width(), height)
        new.show()
        new.raise_()
        overlay.raise_()

        group = QParallelAnimationGroup(self)
        old_animation = QPropertyAnimation(overlay, b"pos", group)
        old_animation.setStartValue(QPoint(0, 0))
        old_animation.setEndValue(old_end)
        new_animation = QPropertyAnimation(new, b"pos", group)
        new_animation.setStartValue(new_start)
        new_animation.setEndValue(QPoint(0, 0))
        for animation in (old_animation, new_animation):
            animation.setDuration(self.DURATION)
            animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        group.addAnimation(old_animation)
        group.addAnimation(new_animation)
        group.finished.connect(self._finish_animation)
        self._animation = group
        group.start()

    def _finish_animation(self) -> None:
        group = self._animation
        self._animation = None
        if group is not None:
            group.stop()
            group.deleteLater()
        if self._overlay is not None:
            self._overlay.hide()
            self._overlay.deleteLater()
            self._overlay = None
        if self._old is not None:
            self._old.hide()
            self._old = None
        if self._new is not None:
            self._new.setAttribute(Qt.WA_TransparentForMouseEvents, False)
            self._new.setGeometry(self.rect())
            self._new.show()
            self._new.raise_()
            self._new = None
        for index, page in enumerate(self._pages):
            if index != self._current:
                page.hide()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if self._animation is not None:
            self._finish_animation()
        for index, page in enumerate(self._pages):
            page.setGeometry(self.rect())
            page.setVisible(index == self._current)


class SidebarDelegate(QStyledItemDelegate):
    """Keep group headings inert and draw their rules beside the labels."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.hover_index = QPersistentModelIndex()
        self.hover_progress = 0.0

    def set_hover(self, index: QModelIndex, progress: float) -> None:
        self.hover_index = (
            QPersistentModelIndex(index) if index.isValid() else QPersistentModelIndex()
        )
        self.hover_progress = progress
        parent = self.parent()
        if isinstance(parent, QWidget):
            parent.viewport().update()

    def paint(self, painter, option, index) -> None:  # noqa: N802 - Qt API
        if not index.parent().isValid():
            rect = option.rect
            text = str(index.data(Qt.DisplayRole) or "")
            painter.save()
            font = index.data(Qt.FontRole)
            painter.setFont(font if isinstance(font, QFont) else option.font)
            painter.setPen(QColor(232, 232, 232, 115))
            text_rect = rect.adjusted(12, 0, -12, 0)
            painter.drawText(
                text_rect,
                Qt.AlignLeft | Qt.AlignVCenter,
                text,
            )
            start = text_rect.left() + painter.fontMetrics().horizontalAdvance(text) + 8
            end = text_rect.right()
            if start < end:
                painter.fillRect(
                    start,
                    rect.center().y(),
                    end - start,
                    1,
                    QColor(255, 255, 255, 15),
                )
            painter.restore()
            return
        # The stylesheet paints the hover plate. Drawing a second translucent
        # layer here used to stack two highlights and brighten the row.
        super().paint(painter, option, index)


class SidebarTree(QTreeWidget):
    """A tree where only real pages respond to the pointer."""

    HOVER_DURATION = 120

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.delegate = SidebarDelegate(self)
        self.setItemDelegate(self.delegate)
        self._hover_index = QPersistentModelIndex()
        self._hover_progress = 0.0
        self._hover_target = 0.0
        self._hover_animation = QVariantAnimation(self)
        self._hover_animation.setDuration(self.HOVER_DURATION)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_animation.valueChanged.connect(self._hover_step)
        self._hover_animation.finished.connect(self._hover_finished)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        index = self.indexAt(event.position().toPoint())
        if not index.isValid() or not index.parent().isValid():
            index = QModelIndex()
        if index != self._hover_index:
            if index.isValid():
                self._hover_index = QPersistentModelIndex(index)
                self._animate_hover(1.0)
            else:
                self._animate_hover(0.0)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def _animate_hover(self, target: float) -> None:
        running = (
            self._hover_animation.state() == QAbstractAnimation.State.Running
        )
        if running and abs(self._hover_target - target) < 0.001:
            return
        self._hover_target = target
        if abs(self._hover_progress - target) < 0.001:
            self._hover_animation.stop()
            self._hover_step(target)
            self._hover_finished()
            return
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(target)
        self._hover_animation.start()

    def _hover_step(self, value) -> None:
        self._hover_progress = float(value)
        self.delegate.set_hover(self._hover_index, self._hover_progress)

    def _hover_finished(self) -> None:
        if self._hover_progress <= 0.001:
            self._hover_index = QPersistentModelIndex()
            self.delegate.set_hover(self._hover_index, 0.0)

    def _on_heading(self, event) -> bool:
        index = self.indexAt(event.position().toPoint())
        return index.isValid() and not index.parent().isValid()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._on_heading(event):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._on_heading(event):
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._on_heading(event):
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


GROUPS: list[tuple[str, list[type]]] = [
    ("Desktop", [AppearancePage, QuickSettingsPage]),
    ("Connectivity", [NetworkPage, WifiPage, BluetoothPage]),
    ("Peripherals", [DisplayPage, SoundPage, MousePage, KeyboardPage]),
    ("System", [UsersPage, PowerPage, StoragePage, DriversPage, DateTimePage]),
    ("Other", [PrintersPage, AboutPage]),
]


class SettingsWindow(QMainWindow):
    def __init__(self, application: QApplication) -> None:
        super().__init__()
        self.application = application
        self.setWindowTitle("Settings")
        self.setWindowIcon(icons.icon("settings", 32))
        self.resize(980, 700)
        self.setMinimumSize(680, 480)

        central = QWidget()
        central.setObjectName("Main")
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        layout.addWidget(splitter)

        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(180)
        sidebar.setMaximumWidth(340)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 12, 8, 12)
        side.setSpacing(10)

        self.search = QLineEdit()
        self.search.setObjectName("Search")
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        side.addWidget(self.search)

        self.tree = SidebarTree()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setFocusPolicy(Qt.NoFocus)
        self.tree.setIconSize(QSize(18, 18))
        self.tree.setUniformRowHeights(False)
        side.addWidget(self.tree, 1)
        splitter.addWidget(sidebar)

        self.stack = SlidingStack()
        self.stack.setObjectName("Stack")
        splitter.addWidget(self.stack)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([228, 752])

        self.pages: list = []
        self._page_items: list[tuple[object, QTreeWidgetItem]] = []
        self._groups: list[tuple[QTreeWidgetItem, list[QTreeWidgetItem]]] = []
        self._page_availability: dict[int, bool] = {}
        index = 0
        for group, page_types in GROUPS:
            group_item = None
            children: list[QTreeWidgetItem] = []
            for page_type in page_types:
                if group_item is None:
                    group_item = QTreeWidgetItem([group])
                    group_item.setFlags(Qt.ItemIsEnabled)
                    font = QFont(group_item.font(0))
                    font.setBold(True)
                    group_item.setFont(0, font)
                    group_item.setForeground(0, QColor(232, 232, 232, 115))
                    self.tree.addTopLevelItem(group_item)
                page = page_type()
                self.pages.append(page)
                self.stack.addWidget(page)
                item = QTreeWidgetItem([page.title])
                item.setIcon(0, icons.icon(page.icon_name, 18))
                item.setData(0, Qt.UserRole, index)
                group_item.addChild(item)
                children.append(item)
                self._page_items.append((page_type, item))
                self._page_availability[index] = True
                index += 1
            if group_item is not None:
                self._groups.append((group_item, children))
        self.tree.expandAll()
        self.tree.currentItemChanged.connect(self._current_changed)
        self.search.textChanged.connect(self._filter)

        first = self.tree.topLevelItem(0).child(0)
        self.tree.setCurrentItem(first)
        self._current_changed(first, None)
        # Probe service availability off the GUI thread: the probes call
        # subprocesses and D-Bus, and running them in the constructor froze
        # the window before it ever showed.
        types = [page_type for page_type, _item in self._page_items]
        run_async(
            lambda: self._probe_availability(types),
            self._availability_ready,
            lambda _error: None,
        )

    @staticmethod
    def _probe_availability(page_types) -> list[bool]:
        result: list[bool] = []
        for page_type in page_types:
            available = getattr(page_type, "available", None)
            if callable(available):
                try:
                    present = bool(available())
                except Exception:  # noqa: BLE001 - a broken probe is not missing
                    present = True
            else:
                present = True
            result.append(present)
        return result

    def _availability_ready(self, result: list[bool]) -> None:
        for (page_type, item), present in zip(self._page_items, result):
            index = item.data(0, Qt.UserRole)
            if isinstance(index, int):
                self._page_availability[index] = present
            if not present:
                item.setHidden(True)
        for group_item, children in self._groups:
            if all(child.isHidden() for child in children):
                group_item.setHidden(True)
        current = self.tree.currentItem()
        if current is not None and current.isHidden():
            self._select_first_visible()

    def _select_first_visible(self) -> None:
        for group_item, children in self._groups:
            if group_item.isHidden():
                continue
            for child in children:
                if not child.isHidden():
                    self.tree.setCurrentItem(child)
                    return

    # ------------------------------------------------------------- navigation

    def _current_changed(self, current, _previous) -> None:
        if current is None:
            return
        index = current.data(0, Qt.UserRole)
        if not isinstance(index, int):
            return
        # Load the page before the slide starts: the animation must not wait
        # on a page's file/DBus reads.
        self.pages[index].on_shown()
        self.stack.setCurrentIndex(index)

    def _filter(self, text: str) -> None:
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            visible = 0
            for j in range(group.childCount()):
                child = group.child(j)
                index = child.data(0, Qt.UserRole)
                if not isinstance(index, int):
                    continue
                match = (
                    self._page_availability.get(index, True)
                    and self.pages[index].matches(text)
                )
                child.setHidden(not match)
                if match:
                    visible += 1
            group.setHidden(visible == 0)
        current = self.tree.currentItem()
        if current is not None and current.isHidden():
            self._select_first_visible()

    # ------------------------------------------------------------------ misc

    def accent_changed(self, value: str) -> None:
        # Qt repaints from the application stylesheet; pages that cache a
        # color (the wallpaper preview) can refresh themselves here.
        for page in self.pages:
            refresh = getattr(page, "accent_changed", None)
            if refresh is not None:
                refresh(value)
