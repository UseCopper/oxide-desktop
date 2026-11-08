"""Printers: the ones CUPS knows about, discovery, adding and removing."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk

from oxide_settings import printers

from .. import icons, widgets
from ..tasks import error_text, run_async
from .base import Page


class PrintersPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Printers",
            "printers",
            keywords=("printers", "printing", "cups", "paper", "scanner"),
        )
        add = Gtk.Button()
        add.set_child(icons.image("add", 16))
        add.add_css_class("flat")
        add.set_tooltip_text("Add a printer")
        add.connect("clicked", self._add_printer)
        self.header.add_action(add)

        self.group = widgets.Group("Printers")
        self.add(self.group)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(printers.printers, self._loaded, self._failed)

    def _loaded(self, found: list[printers.Printer]) -> None:
        self.clear_error()
        self.group.clear()
        if not found:
            self.group.add_row(self._empty("No printers", "printers"))
            return

        for printer in found:
            row = widgets.Row(
                printer.name,
                printer.state,
                "printers",
            )
            if printer.is_default:
                row.add_suffix(widgets.Badge("Default", "accent"))
            else:
                button = Gtk.Button(label="Set Default")
                button.add_css_class("flat")
                button.connect(
                    "clicked",
                    lambda _button, name=printer.name: self._set_default(name),
                )
                row.add_suffix(button)
                row.set_action(button)

            remove = Gtk.Button(label="Remove")
            remove.add_css_class("flat")
            remove.add_css_class("destructive")
            remove.connect(
                "clicked",
                lambda _button, name=printer.name: self._remove(name),
            )
            row.add_suffix(remove)
            self.group.add(row)

    @staticmethod
    def _empty(title: str, icon: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(widgets.EmptyState(title, icon))
        return row

    # -------------------------------------------------------------- actions

    def _set_default(self, name: str) -> None:
        run_async(
            lambda: printers.set_default(name),
            lambda _result: self.reload(),
            self._failed,
        )

    def _add_printer(self, _button: Gtk.Button) -> None:
        dialog = widgets.Dialog(
            "Add Printer",
            "Printers on the network are found automatically. You can also enter "
            "an address by hand.",
            self.get_root(),
        )
        dialog.set_default_size(560, 560)
        dialog.close_on_response = False

        stack = Gtk.Stack()
        stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        stack.set_vexpand(True)

        # ---------------------------------------------------------- scan page
        scan_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scan_page.set_margin_top(4)

        scanning = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        spinner = Gtk.Spinner()
        status = Gtk.Label(label="Scanning the network…")
        status.set_xalign(0.0)
        status.set_hexpand(True)
        scanning.append(spinner)
        scanning.append(status)
        rescan = Gtk.Button(label="Rescan")
        rescan.add_css_class("flat")
        scanning.append(rescan)
        scan_page.append(scanning)

        found_list = Gtk.ListBox()
        found_list.set_selection_mode(Gtk.SelectionMode.NONE)
        found_list.set_activate_on_single_click(True)
        found_list.add_css_class("group-list")
        found_list.connect(
            "row-activated",
            lambda _list, row: getattr(row, "_action", None)
            and row._action(),
        )
        found_scroll = Gtk.ScrolledWindow()
        found_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        found_scroll.set_vexpand(True)
        found_scroll.set_child(found_list)
        scan_page.append(found_scroll)
        stack.add_named(scan_page, "scan")

        # -------------------------------------------------------- manual page
        manual_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        manual_page.set_margin_top(4)
        section = widgets.FormSection("Printer")
        name = widgets.Field("Name", Gtk.Entry())
        name.entry.set_placeholder_text("Office")
        address = widgets.Field("Address", Gtk.Entry())
        address.entry.set_placeholder_text("ipp://printer.local/ipp/print")
        location = widgets.Field("Location", Gtk.Entry())
        location.entry.set_placeholder_text("Optional")
        section.add(name)
        section.add(address)
        section.add(location)
        manual_page.append(section)
        stack.add_named(manual_page, "manual")

        dialog.add(stack)

        cancel_button = dialog.add_response("cancel", "Cancel")
        manual_button = dialog.add_response("manual", "Add Manually")
        add_button = dialog.add_response("add", "Add", "suggested")
        add_button.set_visible(False)
        dialog.set_default_response("add")

        def fill(found: list[printers.Discovered]) -> None:
            while (child := found_list.get_first_child()) is not None:
                found_list.remove(child)
            if not found:
                row = Gtk.ListBoxRow()
                row.set_activatable(False)
                row.add_css_class("notice-row")
                row.set_child(
                    widgets.EmptyState("No printers found", "printers")
                )
                found_list.append(row)
                status.set_text("No printers found. Add one by address.")
                return
            status.set_text(
                f"Found {len(found)} printer{'s' if len(found) != 1 else ''}."
            )
            for printer in found:
                row = widgets.Row(printer.name, printer.uri, "printers")
                add = Gtk.Button(label="Add")
                add.add_css_class("flat")
                add.connect(
                    "clicked",
                    lambda _button, printer=printer: self._add_discovered(
                        dialog, printer
                    ),
                )
                row.add_suffix(add)
                row.set_action(add)
                found_list.append(row)

        def scan() -> None:
            spinner.start()
            status.set_text("Scanning the network…")
            while (child := found_list.get_first_child()) is not None:
                found_list.remove(child)
            run_async(
                printers.discover,
                lambda result: self._scan_done(dialog, spinner, fill, result),
                lambda err: self._scan_failed(dialog, spinner, status, err),
            )

        rescan.connect("clicked", lambda _button: scan())

        def answered(_dialog, response: str) -> None:
            if response == "cancel":
                dialog.close()
            elif response == "manual":
                if stack.get_visible_child_name() == "scan":
                    stack.set_visible_child_name("manual")
                    manual_button.set_label("Back")
                    add_button.set_visible(True)
                else:
                    stack.set_visible_child_name("scan")
                    manual_button.set_label("Add Manually")
                    add_button.set_visible(False)
            elif response == "add":
                run_async(
                    lambda: printers.add(
                        name.entry.get_text(),
                        address.entry.get_text(),
                        location.entry.get_text(),
                    ),
                    lambda _result: self._added(dialog),
                    self._failed,
                )

        dialog.connect("response", answered)
        scan()
        dialog.present()

    def _scan_done(self, dialog, spinner, fill, found) -> None:
        if not dialog.get_visible():
            return
        spinner.stop()
        fill(found)

    def _scan_failed(self, dialog, spinner, status, err: BaseException) -> None:
        if not dialog.get_visible():
            return
        spinner.stop()
        status.set_text(error_text(err))

    def _add_discovered(self, dialog, printer: printers.Discovered) -> None:
        run_async(
            lambda: printers.add(printer.name, printer.uri),
            lambda _result: self._added(dialog),
            self._failed,
        )

    def _added(self, dialog) -> None:
        dialog.close()
        self.reload()

    def _remove(self, name: str) -> None:
        dialog = widgets.Dialog(
            f"Remove {name}?",
            "The printer will be removed from this computer. It can be added again.",
            self.get_root(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove", "destructive")
        dialog.set_default_response("cancel")

        def answered(_dialog, response: str) -> None:
            if response == "remove":
                run_async(
                    lambda: printers.remove(name),
                    lambda _result: self.reload(),
                    self._failed,
                )

        dialog.connect("response", answered)
        dialog.present()

    def _failed(self, err: BaseException) -> None:
        self.show_error(err)
