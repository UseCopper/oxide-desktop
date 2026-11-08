"""The settings window: a page per thing, behind a searchable sidebar."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk

from . import icons, widgets
from .pages.about import AboutPage
from .pages.appearance import AppearancePage
from .pages.bluetooth import BluetoothPage
from .pages.datetime import DateTimePage
from .pages.display import DisplayPage
from .pages.drivers import DriversPage
from .pages.keyboard import KeyboardPage
from .pages.mouse import MousePage
from .pages.network import NetworkPage
from .pages.power import PowerPage
from .pages.printers import PrintersPage
from .pages.sound import SoundPage
from .pages.users import UsersPage
from .pages.wifi import WifiPage


class SettingsWindow(Gtk.ApplicationWindow):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.set_title("Oxide Settings")
        self.set_icon_name("preferences-system")
        self.set_decorated(True)
        # No custom titlebar: GTK asks the compositor for server-side
        # decorations, and Oxide draws the titlebar.
        self.set_titlebar(None)
        self.add_css_class("settings-window")
        self.set_default_size(980, 700)
        self.set_size_request(680, 480)
        self.set_resizable(True)

        self.toasts = widgets.ToastOverlay()

        self._page_groups: list[tuple[str, list[widgets.Page]]] = [
            ("Desktop", [AppearancePage()]),
            (
                "Connectivity",
                [NetworkPage(), WifiPage(), BluetoothPage()],
            ),
            (
                "Peripherals",
                [
                    DisplayPage(),
                    SoundPage(),
                    MousePage(),
                    KeyboardPage(),
                ],
            ),
            (
                "System",
                [
                    UsersPage(),
                    PowerPage(),
                    DriversPage(),
                    DateTimePage(),
                ],
            ),
            (
                "Other",
                [
                    PrintersPage(),
                    AboutPage(),
                ],
            ),
        ]
        self.pages: list[widgets.Page] = [
            page for _title, group in self._page_groups for page in group
        ]

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        for page in self.pages:
            self.stack.add_titled(page, page.title, page.title)

        self._rows: dict[widgets.Page, Gtk.ListBoxRow] = {}
        sidebar = self._build_sidebar()
        self.paned = Gtk.Paned.new(Gtk.Orientation.HORIZONTAL)
        self.paned.add_css_class("settings-paned")
        self.paned.set_start_child(sidebar)
        self.paned.set_end_child(self.stack)
        self.paned.set_position(236)
        self.paned.set_resize_start_child(False)
        self.paned.set_shrink_start_child(False)
        self.paned.set_resize_end_child(True)
        self.paned.set_wide_handle(True)
        self.toasts.set_child(self.paned)
        self.set_child(self.toasts)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key_pressed)
        self.add_controller(keys)
        self.connect("close-request", self._closing)

        self._current_page: widgets.Page | None = None
        self._ready = False
        self.stack.connect("notify::visible-child", self._page_switched)
        first = self.pages[0]
        self.nav.select_row(self._rows[first])
        self._ready = True
        self._activate(first)
        GLib.idle_add(self._fit_sidebar)

    def _fit_sidebar(self) -> bool:
        _minimum, natural, *_baselines = self.sidebar.measure(
            Gtk.Orientation.HORIZONTAL, -1
        )
        self.paned.set_position(max(190, natural))
        return False

    # --------------------------------------------------------------- sidebar

    def _build_sidebar(self) -> Gtk.Box:
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        sidebar.add_css_class("sidebar")
        sidebar.set_size_request(180, -1)
        self.sidebar = sidebar

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search")
        self.search.set_hexpand(True)
        self.search.connect("search-changed", self._search_changed)
        sidebar.append(self.search)

        self._no_results = Gtk.Label(label="No settings found")
        self._no_results.set_xalign(0.0)
        self._no_results.add_css_class("sidebar-empty")
        self._no_results.set_visible(False)
        sidebar.append(self._no_results)

        nav_scroll = Gtk.ScrolledWindow()
        nav_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        nav_scroll.set_overlay_scrolling(True)
        nav_scroll.set_propagate_natural_width(False)
        nav_scroll.set_propagate_natural_height(False)
        nav_scroll.set_vexpand(True)

        self.nav = Gtk.ListBox()
        self.nav.add_css_class("nav-list")
        self.nav.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.nav.connect("row-activated", self._nav_activated)

        self._nav_categories: list[tuple[Gtk.ListBoxRow, list[Gtk.ListBoxRow]]] = []
        for title, pages in self._page_groups:
            header = Gtk.ListBoxRow()
            header.set_activatable(False)
            header.set_selectable(False)
            header.set_focusable(False)
            header.add_css_class("nav-category-row")
            header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            header_box.add_css_class("nav-category")
            header_label = Gtk.Label(label=title)
            header_label.set_xalign(0.0)
            header_label.add_css_class("nav-category-label")
            header_line = Gtk.Box()
            header_line.set_size_request(-1, 1)
            header_line.set_valign(Gtk.Align.CENTER)
            header_line.set_hexpand(True)
            header_line.add_css_class("nav-category-line")
            header_box.append(header_label)
            header_box.append(header_line)
            header.set_child(header_box)
            self.nav.append(header)

            rows: list[Gtk.ListBoxRow] = []
            for page in pages:
                row = Gtk.ListBoxRow()
                row.add_css_class("nav-row")
                content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                content.add_css_class("nav-row-content")
                content.append(icons.image(page.icon_name, 18))
                label = Gtk.Label(label=page.title)
                label.set_xalign(0.0)
                label.set_hexpand(True)
                label.add_css_class("nav-label")
                content.append(label)
                row.set_child(content)
                row.page = page
                self.nav.append(row)
                self._rows[page] = row
                rows.append(row)
            self._nav_categories.append((header, rows))

        nav_scroll.set_child(self.nav)
        sidebar.append(nav_scroll)
        return sidebar

    # -------------------------------------------------------------- switching

    def _nav_activated(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        page = getattr(row, "page", None)
        if page is not None:
            self.stack.set_visible_child(page)

    def _page_switched(self, _stack: Gtk.Stack, _pspec) -> None:
        if not self._ready:
            return
        page = self.stack.get_visible_child()
        if isinstance(page, widgets.Page):
            self._activate(page)

    def _activate(self, page: widgets.Page) -> None:
        if page is self._current_page:
            return
        if self._current_page is not None:
            self._current_page.on_hidden()
        self._current_page = page
        row = self._rows.get(page)
        if row is not None:
            self.nav.select_row(row)
        page.on_shown()
        if not self.search.has_focus():
            self.nav.grab_focus()

    def _search_changed(self, entry: Gtk.SearchEntry) -> None:
        query = entry.get_text()
        visible: list[widgets.Page] = []
        for page, row in self._rows.items():
            matches = page.matches(query)
            row.set_visible(matches)
            if matches:
                visible.append(page)
        for header, rows in self._nav_categories:
            header.set_visible(any(row.get_visible() for row in rows))
        self._no_results.set_visible(not visible)
        if visible and self._current_page not in visible:
            row = self._rows.get(visible[0])
            if row is not None:
                self.nav.select_row(row)
                self.stack.set_visible_child(visible[0])

    def _key_pressed(self, _controller, keyval, _keycode, state) -> bool:
        control = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if control and keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self.search.grab_focus()
            return True
        if keyval == Gdk.KEY_F11:
            if self.is_fullscreen():
                self.unfullscreen()
            else:
                self.fullscreen()
            return True
        if keyval == Gdk.KEY_Escape:
            if self.search.get_text():
                self.search.set_text("")
                return True
            self.close()
            return True
        return False

    # --------------------------------------------------------------- closing

    def _closing(self, _window) -> bool:
        for page in self.pages:
            page.close()
        return False

    # --------------------------------------------------------------- helpers

    def toast(self, text: str) -> None:
        self.toasts.toast(text)

    def accent_changed(self, value: str, source: str = "oxide") -> None:
        for page in self.pages:
            update = getattr(page, "set_accent", None)
            if update is not None:
                update(value, source)
                break
