"""Base page: a title, header actions, and a scrollable card area."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..tasks import error_text, run_async
from ..widgets import Notice


class Page(QWidget):
    def __init__(
        self,
        title: str,
        icon_name: str,
        keywords: tuple[str, ...] = (),
    ) -> None:
        super().__init__()
        self.title = title
        self.icon_name = icon_name
        self.keywords = keywords
        self._error_notice: Notice | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(18)

        header = QHBoxLayout()
        header.setSpacing(12)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PageTitle")
        header.addWidget(self.title_label, 0, Qt.AlignVCenter)
        header.addStretch(1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        header.addLayout(self.actions)
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        self.content = QVBoxLayout(holder)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(18)
        self.content.addStretch(1)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

    def add(self, widget: QWidget) -> None:
        self.content.insertWidget(self.content.count() - 1, widget)

    def add_expanding(self, widget: QWidget) -> None:
        """Add a widget that takes the remaining vertical space."""
        self.content.insertWidget(self.content.count() - 1, widget, 1)
        self.content.setStretch(self.content.count() - 1, 0)

    def add_action(self, widget: QWidget) -> None:
        self.actions.addWidget(widget, 0, Qt.AlignVCenter)

    def load(
        self,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        failed: Callable[[BaseException], None] | None = None,
    ) -> None:
        self.clear_error()
        run_async(work, done, failed or self.show_error)

    def clear_error(self) -> None:
        if self._error_notice is None:
            return
        self.content.removeWidget(self._error_notice)
        self._error_notice.deleteLater()
        self._error_notice = None

    def show_error(self, err: BaseException) -> None:
        self.clear_error()
        notice = Notice("Something went wrong", error_text(err), "warning")
        self.content.insertWidget(0, notice)
        self._error_notice = notice

    def notice(self, title: str, body: str, icon_name: str = "warning") -> None:
        self.content.insertWidget(0, Notice(title, body, icon_name))

    def on_shown(self) -> None:
        pass

    def matches(self, query: str) -> bool:
        needle = query.strip().casefold()
        if not needle:
            return True
        haystack = " ".join((self.title, *self.keywords))
        return needle in haystack.casefold()
