"""The settings window: a page per thing, behind a sidebar."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gtk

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
        # A plain, draggable titlebar instead of Adw.HeaderBar or
        # Gtk.WindowHandle: both of those implement double-click-to-maximize,
        # which is what turns a move into a work-area-sized window. Dragging
        # this bar starts a move and does nothing else; the maximize button in
        # the window controls still works when it is actually pressed.
        bar = Gtk.CenterBox()
        bar.add_css_class("settings-titlebar")
        bar.set_hexpand(True)
        title = Gtk.Label(label="System Settings")
        title.add_css_class("title")
        bar.set_center_widget(title)

        end = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        refresh = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh.set_tooltip_text("Reload this page")
        refresh.add_css_class("flat")
        refresh.connect("clicked", self._refresh)
        end.append(refresh)
        if hasattr(Gtk, "WindowControls"):
            end.append(Gtk.WindowControls(side=Gtk.PackType.END))
        bar.set_end_widget(end)

        move = Gtk.GestureDrag()
        move.set_button(1)
        move.connect("drag-begin", self._title_drag_begin)
        bar.add_controller(move)
        toolbar.add_top_bar(bar)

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

    def _title_drag_begin(self, gesture: Gtk.GestureDrag, x: float, y: float) -> None:
        """Start a compositor move from the titlebar: no double-click maximize."""
        surface = self.get_surface()
        device = gesture.get_current_event_device()
        if surface is None or device is None:
            return
        surface.begin_move(device, 1, x, y, gesture.get_current_event_time())

    def _closing(self, _window) -> bool:
        for page in self.pages:
            if hasattr(page, "close"):
                page.close()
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
