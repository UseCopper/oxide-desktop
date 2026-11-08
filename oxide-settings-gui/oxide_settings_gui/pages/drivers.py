"""Graphics cards and their driver updates."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk

from oxide_settings import drivers

from .. import icons, widgets
from ..tasks import error_text
from .base import Page


class DriversPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Updates & Drivers",
            "updates",
            keywords=(
                "updates",
                "drivers",
                "graphics",
                "gpu",
                "nvidia",
                "amd",
                "intel",
                "mesa",
            ),
        )
        self.cards = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.add(self.cards)

    # -------------------------------------------------------------- loading

    def reload(self) -> None:
        self.load(
            lambda: (drivers.report(), drivers.packagekit_available()),
            self._loaded,
            self._failed,
        )

    def _failed(self, err: BaseException) -> None:
        self._clear_cards()
        self.show_error(err)

    def _loaded(self, result) -> None:
        report, packagekit = result
        self.clear_error()
        self._clear_cards()

        if not packagekit:
            self.cards.append(
                widgets.Notice(
                    "Driver updates need the software manager",
                    "PackageKit is not running or not installed.",
                    "warning",
                    "warning",
                )
            )

        if not report:
            self.cards.append(
                widgets.EmptyState("No graphics card found", "drivers")
            )
            return

        for item in report:
            card = DriverCard(self, item, packagekit)
            self.cards.append(card)
            if packagekit:
                card._check()

    def _clear_cards(self) -> None:
        child = self.cards.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.cards.remove(child)
            child = following


class DriverCard(Gtk.Box):
    """One card: the card's name, its driver, and the update check."""

    def __init__(self, page: DriversPage, item: drivers.GpuDriver, packagekit: bool) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.page = page
        self.item = item
        self.packagekit = packagekit
        self._state = {"loaded": False, "running": False}
        self.add_css_class("driver-card")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        header.set_valign(Gtk.Align.START)

        icon = icons.image("gpu", 28)
        icon.set_valign(Gtk.Align.START)
        header.append(icon)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text.set_hexpand(True)
        name = Gtk.Label(label=item.gpu.display_name)
        name.set_xalign(0.0)
        name.set_wrap(True)
        name.add_css_class("driver-title")
        text.append(name)

        meta = Gtk.Label(label=self._meta_text())
        meta.set_xalign(0.0)
        meta.set_wrap(True)
        meta.add_css_class("driver-meta")
        text.append(meta)
        header.append(text)

        self.check_button = Gtk.Button(label="Check for updates")
        self.check_button.add_css_class("flat")
        self.check_button.set_valign(Gtk.Align.START)
        self.check_button.set_sensitive(packagekit)
        if not packagekit:
            self.check_button.set_tooltip_text("PackageKit is not available")
        self.check_button.connect("clicked", self._check)
        header.append(self.check_button)
        self.append(header)

        self.updates = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.updates.add_css_class("driver-updates")
        self.updates.set_visible(False)
        self.append(self.updates)

    def _meta_text(self) -> str:
        module = self.item.gpu.module or self.item.gpu.driver or "no kernel module"
        parts = [module]
        if self.item.version:
            parts.append(f"version {self.item.version}")
        parts.append("loaded" if self.item.loaded else "not loaded")
        return " · ".join(parts)

    # --------------------------------------------------------------- search

    def _check(self, _button: Gtk.Button | None = None) -> None:
        if not self.packagekit:
            return
        if self._state["loaded"] or self._state["running"]:
            return
        self._state["running"] = True
        self.check_button.set_sensitive(False)
        self.check_button.set_label("Checking…")
        self.updates.set_visible(True)
        self._show_notice("Checking for updates…", "Reading the package database.")
        GLib.idle_add(self._search)

    def _search(self) -> bool:
        try:
            drivers.search_driver_packages(
                self.item.gpu.vendor,
                self._filled,
                self._search_failed,
            )
        except Exception as err:  # noqa: BLE001 - shown in the card
            self._search_failed(err)
        return False

    def _search_failed(self, err: BaseException) -> None:
        self._state["loaded"] = False
        self._state["running"] = False
        self.check_button.set_sensitive(True)
        self.check_button.set_label("Check again")
        self._show_notice(
            "Could not check for updates",
            error_text(err),
            "warning",
        )

    def _filled(self, packages) -> None:
        self._state["loaded"] = True
        self._state["running"] = False
        self.check_button.set_sensitive(True)
        self.check_button.set_label("Check again")
        self._clear_updates()

        update = drivers.update_summary(packages)
        if update.installed_version is None:
            self._show_notice(
                "No driver update is available",
                "This card is using the driver built into the system.",
            )
            return
        if not update.available:
            self._show_notice(
                "Your driver is up to date",
                f"Version {update.installed_version} is installed.",
            )
            return

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        text.set_hexpand(True)
        title = Gtk.Label(label="Update available")
        title.set_xalign(0.0)
        title.add_css_class("row-title")
        text.append(title)
        detail = Gtk.Label(
            label=f"Version {update.target_version} is ready to install."
        )
        detail.set_xalign(0.0)
        detail.set_wrap(True)
        detail.add_css_class("row-subtitle")
        text.append(detail)
        row.append(text)

        button = Gtk.Button(label="Update")
        button.add_css_class("suggested")
        button.set_valign(Gtk.Align.CENTER)
        button.connect("clicked", lambda _button, update=update: self._confirm(update))
        row.append(button)
        self.updates.append(row)

        installed = Gtk.Label(
            label=f"Installed version {update.installed_version}"
        )
        installed.set_xalign(0.0)
        installed.add_css_class("driver-meta")
        self.updates.append(installed)

    # --------------------------------------------------------------- update

    def _confirm(self, update: drivers.DriverUpdate) -> None:
        dialog = widgets.Dialog(
            "Update graphics driver?",
            (
                f"Install version {update.target_version}? This can take a few "
                "minutes, and the screen may flicker while it is applied."
            ),
            self.page.get_root(),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("update", "Update", "suggested")
        dialog.set_default_response("update")

        def answered(_dialog, response: str) -> None:
            if response == "update":
                self._install(update)

        dialog.connect("response", answered)
        dialog.present()

    def _install(self, update: drivers.DriverUpdate) -> None:
        self.check_button.set_sensitive(False)
        self.check_button.set_label("Installing…")
        drivers.install_packages(update.package_ids, self._installed, self._install_failed)

    def _installed(self, _ok: bool) -> None:
        self.page.reload()

    def _install_failed(self, err: BaseException) -> None:
        self.check_button.set_sensitive(True)
        self.check_button.set_label("Check again")
        self._show_notice(
            "The driver was not updated",
            error_text(err),
            "warning",
        )

    # ---------------------------------------------------------------- pieces

    def _show_notice(
        self,
        title: str,
        body: str = "",
        tone: str = "info",
    ) -> None:
        self._clear_updates()
        self.updates.set_visible(True)
        icon = {
            "info": "info",
            "warning": "warning",
            "error": "error",
        }.get(tone, "info")
        self.updates.append(widgets.Notice(title, body, icon, tone))

    def _clear_updates(self) -> None:
        child = self.updates.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.updates.remove(child)
            child = following
