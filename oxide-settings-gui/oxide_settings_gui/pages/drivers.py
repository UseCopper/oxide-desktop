"""Display adapters and the drivers bound to them. Read-only."""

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

        self.adapters_group = Adw.PreferencesGroup(
            title="Display adapters",
            description="What each card is and what the kernel is driving it with.",
        )
        self.add(self.adapters_group)

        self.packages_group = Adw.PreferencesGroup(title="Driver packages")
        self.add(self.packages_group)

        self.reload()

    def reload(self) -> None:
        self.load(
            lambda: (drivers.report(), drivers.packagekit_available()),
            self._loaded,
        )

    def _loaded(self, result) -> None:
        report, packagekit = result
        clear(self.adapters_group)
        if not report:
            add(self.adapters_group, empty_row("No display adapter found", "video-display-symbolic"))
        for item in report:
            details = []
            if item.gpu.module:
                details.append(item.gpu.module + (" (loaded)" if item.loaded else " (not loaded)"))
            if item.version:
                details.append(f"version {item.version}")
            expander = Adw.ExpanderRow(
                title=item.gpu.description,
                subtitle=" · ".join(details) or "no kernel driver bound",
            )
            expander.add_prefix(Gtk.Image.new_from_icon_name("video-display-symbolic"))
            expander.add_row(row("Driver", item.note))
            expander.add_row(row("Card", item.gpu.card))
            if item.gpu.vendor_id is not None and item.gpu.device_id is not None:
                expander.add_row(
                    row("PCI ids", f"{item.gpu.vendor_id:04x}:{item.gpu.device_id:04x}")
                )
            expander.add_row(row("Kernel driver", item.gpu.driver or "none"))
            add(self.adapters_group, expander)

        clear(self.packages_group)
        add(self.packages_group, 
            row(
                "PackageKit",
                "available" if packagekit else "not available",
                "system-software-install-symbolic",
            )
        )
        add(self.packages_group, 
            row(
                "Installing and removing drivers",
                "The next piece. PackageKit is the interface for packages and fwupd "
                "is the interface for firmware; neither is wired up in this prototype.",
                "dialog-information-symbolic",
            )
        )
