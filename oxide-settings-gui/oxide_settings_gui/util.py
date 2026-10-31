"""Threading and widget helpers shared by the pages."""

from __future__ import annotations

import threading
from typing import Any, Callable

from gi.repository import Adw, Gtk, GLib

_ADDED = "_oxide_added_children"


def run_async(
    work: Callable[[], Any],
    done: Callable[[Any], None],
    failed: Callable[[BaseException], None],
) -> None:
    """Run `work` on a thread and deliver its result on the GTK main loop.

    Every D-Bus call in the model is synchronous. That is right for the CLI and
    wrong for a window, so the window never makes one itself: it hands the call
    to a thread and comes back through `idle_add`.
    """

    def deliver(callback: Callable[[Any], None], value: Any) -> bool:
        callback(value)
        return False

    def target() -> None:
        try:
            result = work()
        except BaseException as err:  # a page must show the failure, not die in a thread
            GLib.idle_add(deliver, failed, err)
        else:
            GLib.idle_add(deliver, done, result)

    threading.Thread(target=target, daemon=True).start()


def add(group: Adw.PreferencesGroup, child: Gtk.Widget) -> None:
    """Add a row and remember it, so a rebuild removes exactly what we added.

    `Adw.PreferencesGroup` is not a container you can enumerate: its first
    child is an internal box, not a row, so walking `get_first_child()` and
    calling `remove()` on it removes nothing and loops forever. A page that
    rebuilds a group keeps its own list instead.

    The list lives on the group rather than in a module-global table keyed by
    `id(group)`: object ids are reused after a group is collected, and a stale
    entry could then make a rebuild remove rows it never added.
    """
    group.add(child)
    children = getattr(group, _ADDED, None)
    if children is None:
        children = []
        setattr(group, _ADDED, children)
    children.append(child)


def clear(group: Adw.PreferencesGroup) -> None:
    """Remove the rows this module added to `group`, leaving its title."""
    for child in getattr(group, _ADDED, []):
        try:
            group.remove(child)
        except Exception:
            # It was already taken out, or the group went away with its page.
            pass
    setattr(group, _ADDED, [])


def error_text(err: BaseException) -> str:
    message = str(err) or err.__class__.__name__
    if err.__class__.__name__ == "ServiceUnavailable":
        return f"{message}\nThe service is not running or not installed."
    return message


def row(title: str, subtitle: str = "", icon: str | None = None) -> Adw.ActionRow:
    action = Adw.ActionRow(title=title, subtitle=subtitle)
    if icon:
        action.add_prefix(Gtk.Image.new_from_icon_name(icon))
    return action


def empty_row(text: str, icon: str = "dialog-information-symbolic") -> Adw.ActionRow:
    action = Adw.ActionRow(title=text)
    action.add_prefix(Gtk.Image.new_from_icon_name(icon))
    return action


def action_row(
    title: str,
    subtitle: str,
    button: str,
    callback: Callable[[Gtk.Button], None],
    icon: str | None = None,
) -> Adw.ActionRow:
    action = row(title, subtitle, icon)
    control = Gtk.Button(label=button)
    control.add_css_class("flat")
    control.connect("clicked", callback)
    action.add_suffix(control)
    return action
