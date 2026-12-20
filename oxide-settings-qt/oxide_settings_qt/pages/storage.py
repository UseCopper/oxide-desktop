from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import storage

from .. import icons, widgets
from .base import Page


def mount_title(filesystem: storage.Filesystem) -> str:
    """The name a person recognises for a mountpoint."""
    if filesystem.mountpoint == "/":
        return "This Computer"
    if filesystem.mountpoint == "/home":
        return "Home"
    if filesystem.mountpoint == "/boot":
        return "Boot"
    if filesystem.mountpoint == "/boot/efi":
        return "EFI System"
    tail = Path(filesystem.mountpoint).name
    return tail or filesystem.mountpoint


class FilesystemCard(QFrame):
    """One mounted filesystem: name, device, capacity and a usage bar."""

    def __init__(self, filesystem: storage.Filesystem) -> None:
        super().__init__()
        self.filesystem = filesystem
        self.setObjectName("GroupCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(12)
        image = QLabel()
        image.setPixmap(icons.icon("storage", 24).pixmap(24, 24))
        image.setAlignment(Qt.AlignTop)
        header.addWidget(image, 0, Qt.AlignTop)

        titles = QVBoxLayout()
        titles.setSpacing(3)
        self.title_label = QLabel(mount_title(filesystem))
        self.title_label.setObjectName("RowTitle")
        titles.addWidget(self.title_label)
        if filesystem.mountpoint == mount_title(filesystem):
            detail = f"{filesystem.device} · {filesystem.filesystem}"
        else:
            detail = (
                f"{filesystem.mountpoint} · {filesystem.device} · "
                f"{filesystem.filesystem}"
            )
        self.detail_label = QLabel(detail)
        self.detail_label.setObjectName("RowSubtitle")
        self.detail_label.setWordWrap(True)
        titles.addWidget(self.detail_label)
        header.addLayout(titles, 1)

        self.percent_label = QLabel(f"{filesystem.percent}%")
        self.percent_label.setObjectName("RowTitle")
        header.addWidget(self.percent_label, 0, Qt.AlignTop)
        layout.addLayout(header)

        self.bar = widgets.AnimatedProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(filesystem.percent)
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.usage_label = QLabel(
            f"{storage.format_size(filesystem.used_bytes)} used of "
            f"{storage.format_size(filesystem.total_bytes)} · "
            f"{storage.format_size(filesystem.free_bytes)} free"
        )
        self.usage_label.setObjectName("RowSubtitle")
        self.usage_label.setWordWrap(True)
        footer.addWidget(self.usage_label, 1)
        if filesystem.read_only:
            footer.addWidget(widgets.Badge("Read only", "accent"))
        if filesystem.percent >= 90 and not filesystem.read_only:
            footer.addWidget(widgets.Badge("Low space", "warning"))
        layout.addLayout(footer)


class StoragePage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Storage",
            "storage",
            keywords=(
                "storage",
                "disk",
                "drive",
                "space",
                "capacity",
                "filesystem",
                "mount",
                "ssd",
                "hard drive",
                "usb",
                "free space",
            ),
        )
        self._busy = False
        self.cards: list[FilesystemCard] = []

        self.refresh = widgets.BusyButton("Refresh")
        self.refresh.setProperty("flat", True)
        self.refresh.clicked.connect(lambda: self.reload(from_button=True))
        self.add_action(self.refresh)

        self.holder = QWidget()
        self.cards_layout = QVBoxLayout(self.holder)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(18)
        self.add(self.holder)

    def on_shown(self) -> None:
        self.reload()

    def reload(self, from_button: bool = False) -> None:
        if self._busy:
            return
        self._busy = True
        self.refresh.set_busy(from_button)
        self.load(
            storage.filesystems,
            self._loaded,
            self._failed,
            show_spinner=not from_button,
        )

    def _clear(self) -> None:
        self.cards = []
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _loaded(self, filesystems: list[storage.Filesystem]) -> None:
        self._busy = False
        self.refresh.set_busy(False)
        self._clear()
        if not filesystems:
            self.cards_layout.addWidget(
                widgets.EmptyState(
                    "No mounted storage",
                    "storage",
                    "Filesystems with a capacity will appear here.",
                )
            )
            return
        for filesystem in filesystems:
            card = FilesystemCard(filesystem)
            self.cards.append(card)
            self.cards_layout.addWidget(card)

    def _failed(self, err: BaseException) -> None:
        self._busy = False
        self.refresh.set_busy(False)
        self._clear()
        self.show_error(err)
