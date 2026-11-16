from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import printers

from .. import icons, widgets
from ..tasks import error_text, run_async
from .base import Page


class PrintersPage(Page):
    @classmethod
    def available(cls) -> bool:
        return printers.available()

    def __init__(self) -> None:
        super().__init__(
            "Printers",
            "printers",
            keywords=("printers", "printing", "cups", "paper", "scanner"),
        )
        add = QPushButton()
        add.setIcon(icons.icon("add", 16))
        add.setToolTip("Add a printer")
        add.setProperty("flat", True)
        add.clicked.connect(self._add_printer)
        self.add_action(add)
        self.group = widgets.Group("Printers")
        self.add(self.group)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(printers.printers, self._loaded, self.show_error)

    def _loaded(self, found: list[printers.Printer]) -> None:
        self.group.clear()
        if not found:
            self.group.add(widgets.EmptyState("No printers", "printers"))
            return
        for printer in found:
            row = widgets.Row(printer.name, printer.state, "printers")
            if printer.is_default:
                row.add_suffix(widgets.Badge("Default", "accent"))
            else:
                set_default = QPushButton("Set Default")
                set_default.setProperty("flat", True)
                set_default.clicked.connect(
                    lambda _button, name=printer.name: self._set_default(name)
                )
                row.add_suffix(set_default)
            remove = QPushButton("Remove")
            remove.setProperty("flat", True)
            remove.setProperty("kind", "destructive")
            remove.clicked.connect(
                lambda _button, name=printer.name: self._remove(name)
            )
            row.add_suffix(remove)
            self.group.add(row)

    def _set_default(self, name: str) -> None:
        run_async(
            lambda: printers.set_default(name),
            lambda _result: self.reload(),
            self.show_error,
        )

    def _add_printer(self) -> None:
        dialog = widgets.Dialog(
            "Add Printer",
            "Printers on the network are found automatically. You can also "
            "enter an address by hand.",
            self.window(),
        )
        dialog.setMinimumSize(560, 560)
        dialog.close_on_response = False

        stack = QStackedWidget()
        dialog.add(stack)

        scan_page = QWidget()
        scan_layout = QVBoxLayout(scan_page)
        scan_layout.setContentsMargins(0, 0, 0, 0)
        scan_layout.setSpacing(10)
        status = QLabel("Scanning the network…")
        scan_layout.addWidget(status)
        found_list = QListWidget()
        found_list.setMinimumHeight(260)
        scan_layout.addWidget(found_list, 1)
        rescan = QPushButton("Rescan")
        rescan.setProperty("flat", True)
        scan_layout.addWidget(rescan, 0, Qt.AlignRight)
        stack.addWidget(scan_page)

        manual_page = QWidget()
        manual_layout = QVBoxLayout(manual_page)
        manual_layout.setContentsMargins(0, 0, 0, 0)
        manual_layout.setSpacing(10)
        section = widgets.FormSection("Printer")
        name = widgets.Field("Name", QLineEdit())
        name.entry.setPlaceholderText("Office")
        address = widgets.Field("Address", QLineEdit())
        address.entry.setPlaceholderText("ipp://printer.local/ipp/print")
        location = widgets.Field("Location", QLineEdit())
        location.entry.setPlaceholderText("Optional")
        section.add(name)
        section.add(address)
        section.add(location)
        manual_layout.addWidget(section)
        manual_layout.addStretch(1)
        stack.addWidget(manual_page)

        cancel = dialog.add_response("cancel", "Cancel")
        manual = dialog.add_response("manual", "Add Manually")
        add = dialog.add_response("add", "Add", "suggested")
        add.setVisible(False)
        dialog.set_default_response("add")
        _ = cancel

        def fill(found: list[printers.Discovered]) -> None:
            found_list.clear()
            if not found:
                status.setText("No printers found. Add one by address.")
                return
            status.setText(
                f"Found {len(found)} printer{'s' if len(found) != 1 else ''}."
            )
            for printer in found:
                item = QListWidgetItem(f"{printer.name}   ·   {printer.uri}")
                item.setData(Qt.UserRole, (printer.name, printer.uri))
                found_list.addItem(item)
            found_list.setCurrentRow(0)
            add.setVisible(True)

        def scan() -> None:
            status.setText("Scanning the network…")
            found_list.clear()
            add.setVisible(False)
            run_async(printers.discover, fill, lambda err: status.setText(error_text(err)))

        rescan.clicked.connect(scan)

        def answered(response: str) -> None:
            if response == "cancel":
                dialog.accept()
            elif response == "manual":
                if stack.currentIndex() == 0:
                    stack.setCurrentIndex(1)
                    manual.setText("Back")
                    add.setVisible(True)
                else:
                    stack.setCurrentIndex(0)
                    manual.setText("Add Manually")
                    add.setVisible(found_list.count() > 0)
            elif response == "add":
                if stack.currentIndex() == 0:
                    item = found_list.currentItem()
                    if item is None:
                        return
                    printer_name, uri = item.data(Qt.UserRole)
                    run_async(
                        lambda: printers.add(printer_name, uri),
                        lambda _result: self._added(dialog),
                        self.show_error,
                    )
                else:
                    run_async(
                        lambda: printers.add(
                            name.entry.text(),
                            address.entry.text(),
                            location.entry.text(),
                        ),
                        lambda _result: self._added(dialog),
                        self.show_error,
                    )

        dialog.response.connect(answered)
        scan()
        dialog.present()

    def _added(self, dialog: widgets.Dialog) -> None:
        dialog.accept()
        self.reload()

    def _remove(self, name: str) -> None:
        dialog = widgets.Dialog(
            f"Remove {name}?",
            "The printer will be removed from this computer. It can be added again.",
            self.window(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove", "destructive")
        dialog.set_default_response("cancel")
        dialog.response.connect(
            lambda response: self._remove_answer(name, response)
        )
        dialog.present()

    def _remove_answer(self, name: str, response: str) -> None:
        if response == "remove":
            run_async(
                lambda: printers.remove(name),
                lambda _result: self.reload(),
                self.show_error,
            )
