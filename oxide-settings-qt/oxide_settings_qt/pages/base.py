"""Base page: a title, header actions, and a scrollable card area."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..tasks import error_text, run_async
from ..widgets import LoadingRow, Notice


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
        self._loading_row: LoadingRow | None = None
        self._load_token = 0
        self._pending_load: int | None = None
        self._loading_timer = QTimer(self)
        self._loading_timer.setSingleShot(True)
        self._loading_timer.setInterval(150)
        self._loading_timer.timeout.connect(self._show_loading)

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
        *,
        show_spinner: bool = True,
    ) -> None:
        self.clear_error()
        # A spinner appears only if the read takes long enough to notice, so a
        # fast page does not flash one for a frame. A button that started the
        # read already shows its own spinner; the page one stays out of the way.
        self._load_token += 1
        token = self._load_token
        self._pending_load = token
        if show_spinner:
            self._loading_timer.start()
        else:
            self._loading_timer.stop()

        def finished(value: Any) -> None:
            self._load_finished(token)
            done(value)

        def failed_with(err: BaseException) -> None:
            self._load_finished(token)
            (failed or self.show_error)(err)

        run_async(work, finished, failed_with)

    def _show_loading(self) -> None:
        if self._pending_load is None or self._loading_row is not None:
            return
        self._loading_row = LoadingRow()
        self.content.insertWidget(0, self._loading_row)

    def _load_finished(self, token: int) -> None:
        if token != self._load_token:
            return
        self._pending_load = None
        self._loading_timer.stop()
        if self._loading_row is not None:
            self.content.removeWidget(self._loading_row)
            self._loading_row.deleteLater()
            self._loading_row = None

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
