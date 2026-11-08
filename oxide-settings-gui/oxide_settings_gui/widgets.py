"""The small GTK4 kit the settings window is built from.

Plain GTK widgets only: pages, titled groups, rows, switches, badges, notices,
a modal dialog, a toast overlay and a colour swatch. No libadwaita.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, GLib, GObject, Gtk, Pango

from . import icons
from .tasks import error_text, run_async

PAGE_MARGIN = 28
GROUP_GAP = 22
ROW_X = 14
ROW_Y = 12


def _label(
    text: str = "",
    css_class: str | None = None,
    *,
    wrap: bool = False,
    ellipsize: bool = False,
) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.set_xalign(0.0)
    if css_class:
        label.add_css_class(css_class)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if ellipsize:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    return label


class PageHeader(Gtk.Box):
    """The title and actions above a page's scrolling content."""

    def __init__(self, title: str) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.add_css_class("page-header")
        self.set_margin_top(22)
        self.set_margin_bottom(10)
        self.set_margin_start(PAGE_MARGIN)
        self.set_margin_end(PAGE_MARGIN)

        self._title = _label(title, "page-title", ellipsize=True)
        self._title.set_hexpand(True)
        self._title.set_valign(Gtk.Align.CENTER)
        self.append(self._title)

        self._actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._actions.set_valign(Gtk.Align.CENTER)
        self.append(self._actions)

    def add_action(self, widget: Gtk.Widget) -> None:
        self._actions.append(widget)

    def set_title(self, title: str) -> None:
        self._title.set_text(title)


class Page(Gtk.Box):
    """A page with a fixed header and a scrolling body."""

    def __init__(
        self,
        title: str,
        icon_name: str | None = None,
        keywords: tuple[str, ...] = (),
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.title = title
        self.icon_name = icon_name or ""
        self.keywords = keywords
        self._generation = 0
        self._shown = False
        self._error: Gtk.Widget | None = None

        self.header = PageHeader(title)
        self.append(self.header)

        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_overlay_scrolling(True)
        self.scroll.set_propagate_natural_width(False)
        self.scroll.set_propagate_natural_height(False)
        self.scroll.set_hexpand(True)
        self.scroll.set_vexpand(True)
        self.append(self.scroll)

        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=GROUP_GAP)
        self.content.set_margin_top(6)
        self.content.set_margin_bottom(PAGE_MARGIN)
        self.content.set_margin_start(PAGE_MARGIN)
        self.content.set_margin_end(PAGE_MARGIN)
        self.content.set_hexpand(True)
        self.content.set_valign(Gtk.Align.START)
        self.scroll.set_child(self.content)

    # ------------------------------------------------------------ contents

    def add(self, widget: Gtk.Widget) -> None:
        self.content.append(widget)

    def remove(self, widget: Gtk.Widget) -> None:
        try:
            self.content.remove(widget)
        except (TypeError, ValueError):
            pass

    def clear(self) -> None:
        child = self.content.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.content.remove(child)
            child = following
        self._error = None

    # ------------------------------------------------------------- loading

    def load(
        self,
        work: Callable[[], object],
        done: Callable[[object], None],
        failed: Callable[[BaseException], None] | None = None,
    ) -> None:
        """Run ``work`` off the main thread unless a newer load has won."""
        self._generation += 1
        generation = self._generation

        def deliver_done(value: object) -> None:
            if generation == self._generation:
                self.clear_error()
                done(value)

        def deliver_failed(err: BaseException) -> None:
            if generation == self._generation:
                (failed or self.show_error)(err)

        run_async(work, deliver_done, deliver_failed)

    def show_error(self, err: BaseException) -> None:
        self.clear_error()
        notice = Notice(
            "This page could not be loaded",
            error_text(err),
            "warning",
            "warning",
        )
        group = Group()
        group.add_row(self._wrap_notice(notice))
        self.content.prepend(group)
        self._error = group

    def clear_error(self) -> None:
        if self._error is not None:
            self.remove(self._error)
            self._error = None

    @staticmethod
    def _wrap_notice(notice: Gtk.Widget) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(notice)
        return row

    def toast(self, text: str) -> None:
        root = self.get_root()
        if root is not None and hasattr(root, "toast"):
            root.toast(text)

    # -------------------------------------------------------------- lifecycle

    def on_shown(self) -> None:
        self._shown = True
        self.reload()

    def on_hidden(self) -> None:
        self._shown = False

    def reload(self) -> None:
        pass

    def close(self) -> None:
        pass

    def matches(self, query: str) -> bool:
        needle = query.strip().casefold()
        if not needle:
            return True
        haystack = " ".join((self.title, *self.keywords))
        return needle in haystack.casefold()


class Group(Gtk.Box):
    """A section heading and the bordered list beneath it."""

    def __init__(self, title: str = "") -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._rows: list[Gtk.Widget] = []

        self._header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._header.add_css_class("group-header")
        self._title = _label(title, "group-title", ellipsize=True)
        self._title.set_hexpand(True)
        self._title.set_valign(Gtk.Align.CENTER)
        self._header.append(self._title)

        self._suffix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._suffix.set_valign(Gtk.Align.CENTER)
        self._header.append(self._suffix)
        self.append(self._header)

        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list.set_show_separators(True)
        self.list.set_activate_on_single_click(True)
        self.list.add_css_class("group-list")
        self.list.set_valign(Gtk.Align.START)
        self.list.connect("row-activated", self._row_activated)
        self.append(self.list)

        self._sync_visible()

    def set_title(self, title: str) -> None:
        self._title.set_text(title)
        self._sync_visible()

    def set_header_suffix(self, widget: Gtk.Widget) -> None:
        while (child := self._suffix.get_first_child()) is not None:
            self._suffix.remove(child)
        widget.set_valign(Gtk.Align.CENTER)
        self._suffix.append(widget)
        self._sync_visible()

    def _row_activated(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        action = getattr(row, "_action", None)
        if action is not None:
            action()

    def add(self, row: Gtk.Widget) -> None:
        self.add_row(row)

    def add_row(self, row: Gtk.Widget) -> None:
        self.list.append(row)
        self._rows.append(row)
        self._sync_visible()

    def remove(self, row: Gtk.Widget) -> None:
        try:
            self.list.remove(row)
            self._rows.remove(row)
        except (TypeError, ValueError):
            pass
        self._sync_visible()

    def clear(self) -> None:
        for row in list(self._rows):
            try:
                self.list.remove(row)
            except (TypeError, ValueError):
                pass
        self._rows.clear()
        self._sync_visible()

    def _sync_visible(self) -> None:
        has_header = bool(self._title.get_text())
        has_suffix = self._suffix.get_first_child() is not None
        self._header.set_visible(has_header or has_suffix)
        self.list.set_visible(bool(self._rows))
        self.set_visible(has_header or has_suffix or bool(self._rows))


class Row(Gtk.ListBoxRow):
    """One row in a group: icon, title/subtitle, and suffix controls."""

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        icon_name: str | None = None,
        *,
        activatable: bool = False,
    ) -> None:
        super().__init__()
        self.set_activatable(activatable)
        self.set_focusable(False)
        self.add_css_class("settings-row")

        self.body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.body.add_css_class("row-content")
        self.set_child(self.body)

        # Hidden until something is in it: an empty box still takes the body's
        # 14px spacing, which would indent an iconless row's title by twice the
        # card's padding.
        self.prefix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.prefix.set_valign(Gtk.Align.CENTER)
        self.prefix.set_visible(False)
        self.body.append(self.prefix)

        self._icon: Gtk.Image | None = None
        if icon_name:
            self.set_icon(icon_name)

        self.text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.text.set_hexpand(True)
        self.text.set_valign(Gtk.Align.CENTER)
        self.title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.title_label = _label(title, "row-title", ellipsize=True)
        self.title_suffix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.title_suffix.set_visible(False)
        self.title_row.append(self.title_label)
        self.title_row.append(self.title_suffix)
        self.subtitle_label = _label(subtitle, "row-subtitle", wrap=True)
        self.subtitle_label.set_visible(bool(subtitle))
        self.text.append(self.title_row)
        self.text.append(self.subtitle_label)
        self.body.append(self.text)

        self.suffix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.suffix.set_valign(Gtk.Align.CENTER)
        self.suffix.set_visible(False)
        self.body.append(self.suffix)

        self._action = None

    def set_title(self, title: str) -> None:
        self.title_label.set_text(title)

    def get_title(self) -> str:
        return self.title_label.get_text()

    def set_subtitle(self, subtitle: str) -> None:
        self.subtitle_label.set_text(subtitle)
        self.subtitle_label.set_visible(bool(subtitle))

    def get_subtitle(self) -> str:
        return self.subtitle_label.get_text()

    def set_icon(self, icon_name: str) -> None:
        if self._icon is None:
            self._icon = icons.image(icon_name, 20)
            self.prefix.append(self._icon)
            self.prefix.set_visible(True)
        else:
            self._icon.set_from_icon_name(icons.resolve(icon_name))

    def add_prefix(self, widget: Gtk.Widget) -> None:
        widget.set_valign(Gtk.Align.CENTER)
        self.prefix.append(widget)
        self.prefix.set_visible(True)

    def add_title_suffix(self, widget: Gtk.Widget) -> None:
        """Put a badge next to the title instead of at the end of the row."""
        widget.set_valign(Gtk.Align.CENTER)
        self.title_suffix.append(widget)
        self.title_suffix.set_visible(True)

    def add_suffix(self, widget: Gtk.Widget) -> None:
        widget.set_valign(Gtk.Align.CENTER)
        self.suffix.append(widget)
        self.suffix.set_visible(True)

    def set_action(self, action) -> None:
        """Make the whole row act as the control inside it.

        A click on the row's title or empty space runs `action`; a click on a
        child control (button, switch, dropdown, slider) is consumed by that
        control, so the row only fills in the space around it.
        """
        if isinstance(action, Gtk.Button):
            self._action = lambda: action.emit("clicked")
        else:
            self._action = action
        self.set_activatable(True)
        self.add_css_class("actionable")


class SwitchRow(Row):
    """A row with a switch, with a callback that is not fired by updates."""

    def __init__(self, title: str = "", subtitle: str = "", icon_name: str | None = None) -> None:
        super().__init__(title, subtitle, icon_name)
        self.switch = Gtk.Switch()
        self.switch.set_valign(Gtk.Align.CENTER)
        self._handler = self.switch.connect("notify::active", self._changed)
        self._callback: Callable[[SwitchRow, bool], None] | None = None
        self.add_suffix(self.switch)
        self.set_action(self._toggle)

    def connect_toggled(self, callback: Callable[[SwitchRow, bool], None]) -> None:
        self._callback = callback

    def _toggle(self) -> None:
        self.switch.set_active(not self.switch.get_active())

    def _changed(self, switch: Gtk.Switch, _pspec) -> None:
        if self._callback is not None:
            self._callback(self, switch.get_active())

    def set_active(self, active: bool) -> None:
        self.switch.handler_block(self._handler)
        try:
            self.switch.set_active(active)
        finally:
            self.switch.handler_unblock(self._handler)

    def get_active(self) -> bool:
        return self.switch.get_active()


class SliderRow(Row):
    """A row whose suffix is a slider and the value it is on."""

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        icon_name: str | None = None,
        *,
        minimum: float = 0,
        maximum: float = 100,
        step: float = 1,
        value: float = 0,
        fmt: Callable[[float], str] | None = None,
    ) -> None:
        super().__init__(title, subtitle, icon_name)
        self._fmt = fmt or (lambda number: f"{round(number)}%")
        self._callback: Callable[[float], None] | None = None

        self.value_label = Gtk.Label(label=self._fmt(value))
        self.value_label.add_css_class("row-subtitle")
        self.value_label.set_valign(Gtk.Align.CENTER)
        self.value_label.set_width_chars(5)
        self.value_label.set_xalign(1.0)
        self.add_suffix(self.value_label)

        self.scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, minimum, maximum, step
        )
        self.scale.set_draw_value(False)
        self.scale.set_hexpand(True)
        self.scale.set_size_request(160, -1)
        self.scale.set_valign(Gtk.Align.CENTER)
        self.scale.set_value(value)
        self.scale.set_tooltip_text(title)
        self.add_suffix(self.scale)

        self._handler = self.scale.connect("value-changed", self._changed)

    def _changed(self, scale: Gtk.Scale) -> None:
        value = scale.get_value()
        self.value_label.set_text(self._fmt(value))
        if self._callback is not None:
            self._callback(value)

    def connect_changed(self, callback: Callable[[float], None]) -> None:
        self._callback = callback

    def get_value(self) -> float:
        return self.scale.get_value()

    def set_value(self, value: float) -> None:
        self.scale.handler_block(self._handler)
        try:
            self.scale.set_value(value)
            self.value_label.set_text(self._fmt(value))
        finally:
            self.scale.handler_unblock(self._handler)


class Badge(Gtk.Label):
    """A short state label beside a row title."""

    def __init__(self, text: str = "", tone: str = "neutral") -> None:
        super().__init__(label=text)
        self.add_css_class("badge")
        self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
        for name in ("neutral", "accent", "success", "warning", "danger"):
            self.remove_css_class(f"badge-{name}")
        self.add_css_class(f"badge-{tone}")


class Notice(Gtk.Box):
    """An inline explanation, warning or error."""

    def __init__(
        self,
        title: str,
        body: str = "",
        icon_name: str = "dialog-information-symbolic",
        tone: str = "info",
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.add_css_class("notice")
        self.add_css_class(f"notice-{tone}")
        self.set_valign(Gtk.Align.START)

        icon = icons.image(icon_name, 20)
        icon.set_valign(Gtk.Align.START)
        self.append(icon)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        text.set_hexpand(True)
        self.title_label = _label(title, "notice-title", wrap=True)
        self.body_label = _label(body, "notice-body", wrap=True)
        self.body_label.set_visible(bool(body))
        text.append(self.title_label)
        text.append(self.body_label)
        self.append(text)

    def set_body(self, body: str) -> None:
        self.body_label.set_text(body)
        self.body_label.set_visible(bool(body))


class EmptyState(Gtk.Box):
    """A quiet, centred answer for a list with nothing in it."""

    def __init__(self, title: str, icon_name: str = "info") -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("empty-state")
        self.set_halign(Gtk.Align.FILL)
        self.set_valign(Gtk.Align.CENTER)
        self.set_vexpand(True)

        icon = icons.image(icon_name, 34)
        icon.set_halign(Gtk.Align.CENTER)
        icon.add_css_class("empty-icon")
        self.append(icon)

        heading = _label(title, "empty-title", wrap=True)
        heading.set_halign(Gtk.Align.CENTER)
        heading.set_justify(Gtk.Justification.CENTER)
        self.append(heading)


class Dialog(Gtk.Window):
    """A modal question with named responses and an optional body."""

    __gsignals__ = {"response": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    def __init__(
        self,
        title: str,
        description: str = "",
        parent: Gtk.Window | None = None,
    ) -> None:
        super().__init__(transient_for=parent, modal=True, title=title)
        self.set_icon_name("preferences-system")
        self.set_decorated(True)
        self.set_titlebar(None)
        self.set_default_size(520, 230)
        self.set_resizable(True)
        self.add_css_class("settings-dialog")

        self._responses: dict[str, Gtk.Button] = {}
        self._default: str | None = None
        self.close_on_response = True

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.add_css_class("dialog-plate")
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_propagate_natural_width(False)
        self.scroll.set_propagate_natural_height(False)
        self.scroll.set_min_content_height(80)
        self.scroll.set_vexpand(True)
        outer.append(self.scroll)

        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.content.add_css_class("dialog-content")
        self.content.set_margin_top(22)
        self.content.set_margin_bottom(18)
        self.content.set_margin_start(24)
        self.content.set_margin_end(24)
        self.scroll.set_child(self.content)

        if description:
            self.content.append(_label(description, "dialog-description", wrap=True))

        self.footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.footer.add_css_class("dialog-footer")
        self.footer.set_halign(Gtk.Align.END)
        self.footer.set_margin_top(10)
        self.footer.set_margin_bottom(18)
        self.footer.set_margin_start(24)
        self.footer.set_margin_end(24)
        outer.append(self.footer)
        self.set_child(outer)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key_pressed)
        self.add_controller(keys)

    def add(self, widget: Gtk.Widget) -> None:
        self.content.append(widget)

    def add_response(self, response_id: str, label: str, appearance: str | None = None) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda _button: self._respond(response_id))
        if appearance == "suggested":
            button.add_css_class("suggested")
        elif appearance == "destructive":
            button.add_css_class("destructive")
        self.footer.append(button)
        self._responses[response_id] = button
        return button

    def set_default_response(self, response_id: str) -> None:
        self._default = response_id
        button = self._responses.get(response_id)
        if button is not None:
            button.add_css_class("suggested")
            self.set_default_widget(button)

    def _respond(self, response_id: str) -> None:
        self.emit("response", response_id)
        if self.close_on_response:
            self.close()

    def _key_pressed(self, _controller, keyval, _keycode, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False


class FormSection(Gtk.Box):
    """A labelled card of fields inside a dialog."""

    def __init__(self, title: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        heading = _label(title, "section-title")
        self.append(heading)
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.card.add_css_class("form-card")
        self.append(self.card)

    def add(self, widget: Gtk.Widget) -> None:
        self.card.append(widget)


class Field(Gtk.Box):
    """A label above an entry."""

    def __init__(self, label: str, entry: Gtk.Entry | None = None, hint: str = "") -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(_label(label, "field-label"))
        self.entry = entry or Gtk.Entry()
        self.entry.set_hexpand(True)
        self.append(self.entry)
        if hint:
            self.append(_label(hint, "field-hint", wrap=True))


class SwitchOption(Gtk.Box):
    """A title and switch, for dialog options."""

    def __init__(self, title: str) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        text.set_hexpand(True)
        text.append(_label(title, "row-title"))
        self.append(text)
        self.switch = Gtk.Switch()
        self.switch.set_valign(Gtk.Align.CENTER)
        self.append(self.switch)

    def get_active(self) -> bool:
        return self.switch.get_active()

    def set_active(self, active: bool) -> None:
        self.switch.set_active(active)

    def set_sensitive(self, sensitive: bool) -> None:
        super().set_sensitive(sensitive)


class ToastOverlay(Gtk.Overlay):
    """The window body with short-lived messages over its foot."""

    def __init__(self) -> None:
        super().__init__()
        self._toasts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._toasts.set_halign(Gtk.Align.CENTER)
        self._toasts.set_valign(Gtk.Align.END)
        self._toasts.set_margin_bottom(20)
        self._toasts.set_margin_start(24)
        self._toasts.set_margin_end(24)
        self.add_overlay(self._toasts)

    def toast(self, text: str, timeout: int = 3) -> None:
        frame = Gtk.Box()
        frame.add_css_class("toast-frame")
        label = _label(text, "toast", wrap=True)
        label.set_max_width_chars(52)
        frame.append(label)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        revealer.set_transition_duration(160)
        revealer.set_child(frame)
        self._toasts.append(revealer)
        revealer.set_reveal_child(True)

        def hide() -> bool:
            revealer.set_reveal_child(False)
            GLib.timeout_add(200, remove)
            return False

        def remove() -> bool:
            try:
                self._toasts.remove(revealer)
            except (TypeError, ValueError):
                pass
            return False

        GLib.timeout_add_seconds(timeout, hide)
