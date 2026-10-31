"""A preferences page that loads itself off the main thread."""

from __future__ import annotations

from typing import Any, Callable

from gi.repository import Adw, Gtk

from ..util import clear, error_text, run_async


class Page(Adw.PreferencesPage):
    def __init__(self) -> None:
        super().__init__()
        self._generation = 0
        self._error_group: Adw.PreferencesGroup | None = None

    def load(self, work: Callable[[], Any], done: Callable[[Any], None], failed=None) -> None:
        """Run `work` off the main thread and apply it unless superseded.

        A page can be reloaded while an earlier load is still in a D-Bus call
        (Refresh while the network scan is running). The token is what stops
        the older answer landing after the newer one.
        """
        self._generation += 1
        generation = self._generation

        def deliver_done(value: Any) -> None:
            if generation == self._generation:
                # A load that worked replaces the last one's error row. Without
                # this the error stays under fresh data forever.
                self.clear_error()
                done(value)

        def deliver_failed(err: BaseException) -> None:
            if generation == self._generation:
                (failed or self.show_error)(err)

        run_async(work, deliver_done, deliver_failed)

    def show_error(self, err: BaseException) -> None:
        self.clear_error()
        group = Adw.PreferencesGroup()
        action = Adw.ActionRow(title="This page could not be loaded", subtitle=error_text(err))
        action.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        group.add(action)
        self.add(group)
        self._error_group = group

    def clear_error(self) -> None:
        if self._error_group is not None:
            self.remove(self._error_group)
            self._error_group = None

    def toast(self, text: str) -> None:
        window = self.get_root()
        if window is not None and hasattr(window, "toast"):
            window.toast(text)

    def failed_action(self, err: BaseException) -> None:
        self.toast(error_text(err))


def clear_rows(group: Adw.PreferencesGroup) -> None:
    clear(group)
