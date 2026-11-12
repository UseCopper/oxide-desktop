"""The settings window: sidebar, search, and stacked pages."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import icons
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
    SoundPage,
    UsersPage,
    WifiPage,
)
from .widgets import Toast

class SidebarDelegate(QStyledItemDelegate):
    """Keep group headings inert and draw their rules beside the labels."""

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
                    QColor(255, 255, 255, 40),
                )
            painter.restore()
            return
        if option.state & QStyle.State_MouseOver and not (
            option.state & QStyle.State_Selected
        ):
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 18))
            painter.drawRoundedRect(option.rect.adjusted(0, 1, 0, -1), 8, 8)
            painter.restore()
        super().paint(painter, option, index)


class SidebarTree(QTreeWidget):
    """A tree where only real pages respond to the pointer."""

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
    ("Desktop", [AppearancePage]),
    ("Connectivity", [NetworkPage, WifiPage, BluetoothPage]),
    ("Peripherals", [DisplayPage, SoundPage, MousePage, KeyboardPage]),
    ("System", [UsersPage, PowerPage, DriversPage, DateTimePage]),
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
        self.tree.setItemDelegate(SidebarDelegate(self.tree))
        side.addWidget(self.tree, 1)
        splitter.addWidget(sidebar)

        self.stack = QStackedWidget()
        splitter.addWidget(self.stack)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([228, 752])

        self.pages: list = []
        index = 0
        for group, page_types in GROUPS:
            group_item = None
            for page_type in page_types:
                available = getattr(page_type, "available", None)
                if callable(available) and not available():
                    continue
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
                index += 1
        self.tree.expandAll()
        self.tree.currentItemChanged.connect(self._current_changed)
        self.search.textChanged.connect(self._filter)

        self.toast = Toast(central)
        self.toast.setParent(central)
        self.toast.hide()

        first = self.tree.topLevelItem(0).child(0)
        self.tree.setCurrentItem(first)
        self._current_changed(first, None)

    # ------------------------------------------------------------- navigation

    def _current_changed(self, current, _previous) -> None:
        if current is None:
            return
        index = current.data(0, Qt.UserRole)
        if not isinstance(index, int):
            return
        self.stack.setCurrentIndex(index)
        self.pages[index].on_shown()

    def _filter(self, text: str) -> None:
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            visible = 0
            for j in range(group.childCount()):
                child = group.child(j)
                index = child.data(0, Qt.UserRole)
                if not isinstance(index, int):
                    continue
                match = self.pages[index].matches(text)
                child.setHidden(not match)
                if match:
                    visible += 1
            group.setHidden(visible == 0)
        current = self.tree.currentItem()
        if current is not None and current.isHidden():
            for i in range(self.tree.topLevelItemCount()):
                group = self.tree.topLevelItem(i)
                if group.isHidden():
                    continue
                for j in range(group.childCount()):
                    child = group.child(j)
                    if not child.isHidden():
                        self.tree.setCurrentItem(child)
                        return

    # ------------------------------------------------------------------ misc

    def show_error(self, title: str, message: str) -> None:
        self.toast.error(title, message)

    def accent_changed(self, value: str) -> None:
        # Qt repaints from the application stylesheet; pages that cache a
        # color (the wallpaper preview) can refresh themselves here.
        for page in self.pages:
            refresh = getattr(page, "accent_changed", None)
            if refresh is not None:
                refresh(value)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self.toast._place()
