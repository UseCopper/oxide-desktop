"""The machine and the session."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw

from oxide_settings import system

from ..util import add, clear, row
from .base import Page


class AboutPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("About")
        self.set_icon_name("help-about-symbolic")

        self.system_group = Adw.PreferencesGroup(title="System")
        self.add(self.system_group)
        self.hardware_group = Adw.PreferencesGroup(title="Hardware")
        self.add(self.hardware_group)
        self.session_group = Adw.PreferencesGroup(title="Session")
        self.add(self.session_group)

        self.load(system.system_info, self._loaded)

    def _loaded(self, info: system.SystemInfo) -> None:
        clear(self.system_group)
        add(self.system_group, row("Host", info.hostname, "computer-symbolic"))
        add(self.system_group, row("Operating system", info.os_name, "distributor-logo-symbolic"))
        add(self.system_group, row("Kernel", info.kernel, "application-x-executable-symbolic"))

        clear(self.hardware_group)
        add(self.hardware_group, row("Processor", info.cpu, "cpu-symbolic"))
        add(self.hardware_group, row("Memory", info.memory, "memory-symbolic"))
        for gpu in info.gpus:
            add(self.hardware_group, row(gpu.card, gpu.description, "video-display-symbolic"))

        clear(self.session_group)
        add(self.session_group, row("Desktop", info.desktop, "preferences-desktop-symbolic"))
        add(self.session_group, row("Session", info.session_type, "utilities-terminal-symbolic"))
        for interface in info.interfaces:
            state = interface.state
            if interface.address:
                state = f"{state} · {interface.address}"
            add(
                self.session_group,
                row(
                    interface.name,
                    state + (" · wireless" if interface.wireless else ""),
                    "network-wireless-symbolic" if interface.wireless else "network-wired-symbolic",
                ),
            )
