"""The machine and the session."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk

from oxide_settings import system

from .. import icons, widgets
from .base import Page


class AboutPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "About",
            "about",
            keywords=(
                "about",
                "system",
                "hardware",
                "kernel",
                "memory",
                "cpu",
                "gpu",
                "session",
                "version",
                "hostname",
                "network",
                "interfaces",
            ),
        )
        self._info: system.SystemInfo | None = None

        copy_button = Gtk.Button()
        copy_button.set_child(icons.image("copy", 16))
        copy_button.set_tooltip_text("Copy system details")
        copy_button.add_css_class("flat")
        copy_button.connect("clicked", self._copy)
        self.header.add_action(copy_button)

        self.cards = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.add(self.cards)

    # -------------------------------------------------------------- loading

    def reload(self) -> None:
        self.load(system.system_info, self._loaded, self._failed)

    def _failed(self, err: BaseException) -> None:
        self._clear_cards()
        self.show_error(err)

    def _loaded(self, info: system.SystemInfo) -> None:
        self._info = info
        self.clear_error()
        self._clear_cards()

        self.cards.append(self._hero(info))

        machine = widgets.Group("System")
        machine.add(self._row("Host", info.hostname, "computer"))
        machine.add(
            self._row(
                "Operating system",
                info.os_name,
                "settings",
            )
        )
        machine.add(
            self._row(
                "Kernel",
                info.kernel,
                "kernel",
            )
        )
        self.cards.append(machine)

        hardware = widgets.Group("Hardware")
        hardware.add(self._row("Processor", info.cpu, "cpu"))
        hardware.add(self._row("Memory", info.memory, "memory"))
        for gpu in info.gpus:
            hardware.add(
                self._row(
                    gpu.display_name,
                    f"{gpu.card} · {gpu.driver or 'no driver'}",
                    "gpu",
                )
            )
        self.cards.append(hardware)

        network = widgets.Group("Interfaces")
        if not info.interfaces:
            network.add(
                self._row(
                    "No network interfaces",
                    "",
                    "network",
                )
            )
        for interface in info.interfaces:
            detail = interface.state
            if interface.address:
                detail = f"{detail} · {interface.address}"
            if interface.wireless:
                detail += " · wireless"
            network.add(
                self._row(
                    interface.name,
                    detail,
                    "wifi" if interface.wireless else "ethernet",
                )
            )
        self.cards.append(network)

        session = widgets.Group("Session")
        session.add(
            self._row(
                "Desktop",
                info.desktop,
                "session",
            )
        )
        session.add(
            self._row(
                "Session type",
                info.session_type,
                "kernel",
            )
        )
        self.cards.append(session)

    def _hero(self, info: system.SystemInfo) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        card.add_css_class("hero-card")

        tile = Gtk.CenterBox()
        tile.add_css_class("hero-icon")
        tile.set_valign(Gtk.Align.CENTER)
        tile.set_center_widget(icons.image("computer", 34))
        card.append(tile)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text.set_hexpand(True)
        text.set_valign(Gtk.Align.CENTER)

        title = Gtk.Label(label=info.os_name)
        title.set_xalign(0.0)
        title.set_wrap(True)
        title.add_css_class("hero-title")
        text.append(title)

        subtitle = Gtk.Label(
            label=f"{info.hostname} · kernel {info.kernel}",
        )
        subtitle.set_xalign(0.0)
        subtitle.set_wrap(True)
        subtitle.add_css_class("hero-subtitle")
        text.append(subtitle)

        detail = Gtk.Label(
            label=f"{info.desktop} · {info.session_type} session",
        )
        detail.set_xalign(0.0)
        detail.set_wrap(True)
        detail.add_css_class("driver-meta")
        text.append(detail)

        card.append(text)
        return card

    def _clear_cards(self) -> None:
        child = self.cards.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.cards.remove(child)
            child = following

    @staticmethod
    def _row(title: str, subtitle: str = "", icon: str | None = None) -> widgets.Row:
        row = widgets.Row(title, subtitle)
        if icon:
            row.set_icon(icon)
        return row

    # ---------------------------------------------------------------- copy

    def _copy(self, _button: Gtk.Button) -> None:
        info = self._info
        if info is None:
            return
        lines = [
            f"Host: {info.hostname}",
            f"Operating system: {info.os_name}",
            f"Kernel: {info.kernel}",
            f"Processor: {info.cpu}",
            f"Memory: {info.memory}",
            f"Desktop: {info.desktop}",
            f"Session: {info.session_type}",
        ]
        for gpu in info.gpus:
            lines.append(f"GPU: {gpu.card} — {gpu.description}")
        for interface in info.interfaces:
            lines.append(f"Network: {interface.name} — {interface.state}")
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set_text("\n".join(lines))
