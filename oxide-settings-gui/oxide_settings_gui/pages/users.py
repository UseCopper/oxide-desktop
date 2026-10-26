"""Local accounts, from AccountsService."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk

from oxide_settings import users

from ..util import add, clear, empty_row
from .base import Page


class UsersPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Users")
        self.set_icon_name("system-users-symbolic")

        self.group = Adw.PreferencesGroup(
            title="Accounts",
            description="People who can sign in to this machine.",
        )
        self.add(self.group)

        note = Adw.PreferencesGroup(title="Changing accounts")
        note.add(
            Adw.ActionRow(
                title="Not in this prototype",
                subtitle="Creating users and changing passwords need policy authorisation. "
                "The list is the part that can be shown honestly without it.",
            )
        )
        self.add(note)

        self.reload()

    def reload(self) -> None:
        self.load(users.users, self._loaded)

    def _loaded(self, accounts) -> None:
        clear(self.group)
        if not accounts:
            add(self.group, empty_row("No local accounts", "system-users-symbolic"))
            return
        for account in accounts:
            details = [f"@{account.username}", account.account_type]
            if account.automatic_login:
                details.append("signs in automatically")
            if account.system_account:
                details.append("system account")
            if account.current:
                details.append("you")
            action = Adw.ActionRow(
                title=account.display_name,
                subtitle=" · ".join(details),
            )
            action.add_prefix(self._avatar(account))
            add(self.group, action)

    def _avatar(self, account: users.User) -> Gtk.Widget:
        if account.icon_file and Path(account.icon_file).is_file():
            image = Gtk.Image.new_from_file(account.icon_file)
            image.set_pixel_size(40)
            image.add_css_class("avatar")
            return image
        image = Gtk.Image.new_from_icon_name("avatar-default-symbolic")
        image.set_pixel_size(40)
        return image
