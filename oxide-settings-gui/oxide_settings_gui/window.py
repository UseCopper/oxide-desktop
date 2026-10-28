"""The settings window: a page per thing, behind a sidebar."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from oxide_settings import system

from .pages.about import AboutPage
from .pages.appearance import AppearancePage
from .pages.bluetooth import BluetoothPage
from .pages.drivers import DriversPage
from .pages.ethernet import EthernetPage
from .pages.users import UsersPage
from .pages.wifi import WifiPage


class SettingsWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.set_title("System Settings")
        # No size request and no default size: the window opens at its natural
        # size and, from then on, its size belongs to the user and the window
        # manager. Anything set here is something the user cannot undo.

        self.toasts = Adw.ToastOverlay()

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        refresh = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh.set_tooltip_text("Reload this page")
        refresh.add_css_class("flat")
        refresh.connect("clicked", self._refresh)
        header.pack_end(refresh)
        toolbar.add_top_bar(header)

        # A maximize request (titlebar double-click, or the second click of
        # "focus, then drag") must not leave a settings window filling the work
        # area. It is resizable; it simply stays floating. This is also what
        # keeps the host compositor's maximize animation from becoming the
        # window's size.
        self.connect("notify::maximized", self._maximized)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)

        self.pages = [AppearancePage()]
        if system.has_wifi():
            self.pages.append(WifiPage())
        self.pages.append(EthernetPage())
        if system.has_bluetooth():
            self.pages.append(BluetoothPage())
        self.pages += [UsersPage(), DriversPage(), AboutPage()]
        for page in self.pages:
            self.stack.add_titled(page, page.get_title(), page.get_title())

        sidebar = Gtk.StackSidebar(stack=self.stack)
        sidebar.add_css_class("sidebar")

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        body.append(sidebar)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        body.append(self.stack)
        toolbar.set_content(body)

        self.toasts.set_child(toolbar)
        self.set_content(self.toasts)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key_pressed)
        self.add_controller(keys)
        self.connect("close-request", self._closing)

        # The first visible-child notification happens while the pages are
        # being added. Do not reload then: each page has just loaded itself.
        self._ready = False
        self.stack.connect("notify::visible-child", self._page_switched)
        self._ready = True

    def _closing(self, _window) -> bool:
        for page in self.pages:
            if hasattr(page, "close"):
                page.close()
        return False

    def _maximized(self, window: Adw.ApplicationWindow, _pspec) -> None:
        if window.is_maximized():
            GLib.idle_add(self._unmaximize)

    def _unmaximize(self) -> bool:
        if self.is_maximized():
            self.unmaximize()
        return False

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast.new(text))

    def _refresh(self, _button: Gtk.Button) -> None:
        page = self.stack.get_visible_child()
        if page is not None and hasattr(page, "reload"):
            page.reload()

    def _page_switched(self, _stack, _pspec) -> None:
        if not self._ready:
            return
        # A page that was opened an age ago and is opened again may be stale:
        # networks associate, Bluetooth devices connect, accounts change.
        page = self.stack.get_visible_child()
        if page is not None and hasattr(page, "reload"):
            page.reload()

    def _key_pressed(self, _controller, keyval, _keycode, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False
