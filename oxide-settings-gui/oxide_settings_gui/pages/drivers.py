"""Graphics cards, their drivers, and the versions on offer.

The card is named by `lspci`, not by a PCI id; a driver is changed through
PackageKit, not through a distribution's package manager. The menu lists the
variants and the installed, newer and older versions of each, because that is
what "which driver" actually means.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk

from oxide_settings import drivers

from ..util import add, clear, empty_row, row
from .base import Page


class DriversPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Drivers")
        self.set_icon_name("video-display-symbolic")

        self.group = Adw.PreferencesGroup(
            title="Graphics Cards",
            description="What each card is, and the driver it is running.",
        )
        self.add(self.group)

        self.reload()

    def reload(self) -> None:
        self.load(
            lambda: (drivers.report(), drivers.packagekit_available()),
            self._loaded,
        )

    def _loaded(self, result) -> None:
        report, packagekit = result
        clear(self.group)
        if not report:
            add(self.group, empty_row("No graphics card found", "video-display-symbolic"))
        for item in report:
            module = item.gpu.module or "no kernel driver"
            version = f" {item.version}" if item.version else ""
            action = Adw.ActionRow(
                title=item.gpu.description,
                subtitle=f"{module}{version}",
            )
            action.add_prefix(Gtk.Image.new_from_icon_name("video-display-symbolic"))
            action.set_tooltip_text(item.note)

            menu = Gtk.MenuButton(label="Versions")
            menu.add_css_class("flat")
            popover = Gtk.Popover()
            contents = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            contents.set_margin_top(12)
            contents.set_margin_bottom(12)
            contents.set_margin_start(12)
            contents.set_margin_end(12)
            loading = Gtk.Label(label="Looking for driver packages…")
            loading.set_xalign(0.0)
            contents.append(loading)
            popover.set_child(contents)
            menu.set_popover(popover)
            action.add_suffix(menu)
            add(self.group, action)

            if packagekit:
                self._search(item.gpu.vendor, contents)
            else:
                self._menu_message(contents, "PackageKit is not available")

        if not packagekit:
            add(
                self.group,
                row(
                    "PackageKit is not available",
                    "Changing a driver needs the package manager.",
                    "dialog-warning-symbolic",
                ),
            )

    def _search(self, vendor: str, contents: Gtk.Box) -> None:
        drivers.search_driver_packages(
            vendor,
            lambda packages: self._fill_menu(contents, packages),
            lambda err: self._menu_message(contents, str(err)),
        )

    def _menu_message(self, contents: Gtk.Box, text: str) -> None:
        clear_box(contents)
        label = Gtk.Label(label=text)
        label.set_xalign(0.0)
        label.set_wrap(True)
        contents.append(label)

    def _fill_menu(self, contents: Gtk.Box, packages) -> None:
        clear_box(contents)
        if not packages:
            label = Gtk.Label(label="No driver packages found")
            label.set_xalign(0.0)
            contents.append(label)
            return
        current = None
        for package in packages:
            if package.name != current:
                heading = Gtk.Label(label=package.name)
                heading.add_css_class("heading")
                heading.set_xalign(0.0)
                contents.append(heading)
                current = package.name
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            version = Gtk.Label(label=f"{package.version}  {package.arch}")
            version.set_xalign(0.0)
            version.set_hexpand(True)
            line.append(version)
            state = Gtk.Label(label="installed" if package.installed else package.repo)
            state.add_css_class("dim-label")
            line.append(state)
            if not package.installed:
                install = Gtk.Button(label="Install")
                install.add_css_class("flat")
                install.connect("clicked", lambda _b, pkg=package: self._install(pkg))
                line.append(install)
            contents.append(line)

    def _install(self, package: drivers.DriverPackage) -> None:
        dialog = Adw.AlertDialog(
            heading=f"Install {package.name} {package.version}?",
            body=f"Change the driver to {package.name} {package.version} ({package.arch})?",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("install", "Install")
        dialog.set_default_response("install")
        dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)

        def answered(_dialog, response: str) -> None:
            if response == "install":
                self._do_install(package)

        dialog.connect("response", answered)
        dialog.present(self.get_root())

    def _do_install(self, package: drivers.DriverPackage) -> None:
        self.toast(f"Changing {package.name} to {package.version}…")
        drivers.install_package(
            package.package_id,
            lambda ok: self._installed(package, ok),
            lambda err: self.failed_action(err),
        )

    def _installed(self, package: drivers.DriverPackage, ok: bool) -> None:
        if ok:
            self.toast(f"Changed {package.name} to {package.version}")
        else:
            self.toast(f"PackageKit did not install {package.name} {package.version}")
        self.reload()


def clear_box(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        box.remove(child)
        child = box.get_first_child()
