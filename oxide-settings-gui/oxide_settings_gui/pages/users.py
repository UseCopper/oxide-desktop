"""Local accounts, from AccountsService, and the changes that make them useful."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk

from oxide_settings import users

from ..util import add, clear, empty_row, error_text, run_async
from .base import Page


class UsersPage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Users")
        self.set_icon_name("system-users-symbolic")

        self.group = Adw.PreferencesGroup(
            title="Accounts",
            description="Creating, changing or deleting an account asks for authentication.",
        )
        add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        add_button.set_tooltip_text("Add an account")
        add_button.add_css_class("flat")
        add_button.connect("clicked", self._add_clicked)
        self.group.set_header_suffix(add_button)
        self.add(self.group)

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
            if account.locked:
                details.append("locked")
            if account.system_account:
                details.append("system account")
            if account.current:
                details.append("you")
            action = Adw.ActionRow(
                title=account.display_name,
                subtitle=" · ".join(details),
            )
            action.add_prefix(self._avatar(account))
            if not account.system_account:
                manage = Gtk.Button(label="Manage")
                manage.add_css_class("flat")
                manage.connect("clicked", lambda _b, account=account: self._manage(account))
                action.add_suffix(manage)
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

    def _add_clicked(self, _button: Gtk.Button) -> None:
        UserDialog(self, None).present()

    def _manage(self, account: users.User) -> None:
        UserDialog(self, account).present()


class UserDialog(Adw.Window):
    """Create an account, or change one.

    The save runs on a worker: AccountsService asks polkit for authorisation,
    and the prompt is another window the user has to answer. Editing is not a
    place to freeze the settings window while that happens.
    """

    def __init__(self, page: UsersPage, account: users.User | None) -> None:
        super().__init__(modal=True, title="Add Account" if account is None else "Account")
        self.page = page
        self.account = account
        self.set_default_size(480, 640)
        root = page.get_root()
        if isinstance(root, Gtk.Window):
            self.set_transient_for(root)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: self.close())
        self.save_button = Gtk.Button(label="Create" if account is None else "Save")
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", self._save)
        header.pack_start(cancel)
        header.pack_end(self.save_button)
        toolbar.add_top_bar(header)

        content = Adw.PreferencesPage()

        account_group = Adw.PreferencesGroup(title="Account")
        self.username = Adw.EntryRow(title="Username")
        self.full_name = Adw.EntryRow(title="Full name")
        self.admin = Adw.SwitchRow(
            title="Administrator",
            subtitle="Can change system settings and manage other accounts.",
        )
        account_group.add(self.username)
        account_group.add(self.full_name)
        account_group.add(self.admin)
        self.locked: Adw.SwitchRow | None = None
        self.autologin: Adw.SwitchRow | None = None
        if account is not None:
            self.locked = Adw.SwitchRow(
                title="Locked",
                subtitle="The account keeps its files but cannot sign in.",
            )
            self.autologin = Adw.SwitchRow(
                title="Sign in automatically",
                subtitle="Only one account can sign in without a password.",
            )
            account_group.add(self.locked)
            account_group.add(self.autologin)
        content.add(account_group)

        password_group = Adw.PreferencesGroup(
            title="Password",
            description=(
                "A password is required for a new account."
                if account is None
                else "Leave both fields blank to keep the current password."
            ),
        )
        self.password = Adw.PasswordEntryRow(
            title="Password" if account is None else "New password"
        )
        self.confirm = Adw.PasswordEntryRow(title="Confirm password")
        password_group.add(self.password)
        password_group.add(self.confirm)
        content.add(password_group)

        if account is not None:
            self.username.set_text(account.username)
            self.full_name.set_text(account.real_name)
            self.admin.set_active(account.administrator)
            if self.locked is not None:
                self.locked.set_active(account.locked)
                if account.current:
                    self.locked.set_sensitive(False)
                    self.locked.set_subtitle(
                        "You cannot lock the account you are signed in to."
                    )
            if self.autologin is not None:
                self.autologin.set_active(account.automatic_login)
            if account.current:
                self.username.set_tooltip_text(
                    "Changing the login name of the account you are signed in to "
                    "can end the session."
                )
            if not account.current:
                danger = Adw.PreferencesGroup(title="Delete Account")
                delete_row = Adw.ActionRow(
                    title=f"Delete {account.display_name}",
                    subtitle="The account is removed; the files can be kept.",
                )
                delete_button = Gtk.Button(label="Delete…")
                delete_button.add_css_class("destructive-action")
                delete_button.connect("clicked", self._confirm_delete)
                delete_row.add_suffix(delete_button)
                danger.add(delete_row)
                content.add(danger)

        toolbar.set_content(content)
        self.set_content(toolbar)
        self.save_button.grab_focus()

    def _save(self, _button: Gtk.Button) -> None:
        try:
            username, full_name, admin, locked, autologin, password = self._values()
        except ValueError as err:
            self._show_error("Check the account", err)
            return
        if self.account is None:
            work = lambda: users.create(username, full_name, admin, password)
            self._start(work, "Account created")
        else:
            work = lambda: self._apply(username, full_name, admin, locked, autologin, password)
            self._start(work, "Account saved")

    def _values(self):
        username = self.username.get_text().strip()
        full_name = self.full_name.get_text().strip()
        admin = self.admin.get_active()
        password = self.password.get_text()
        confirm = self.confirm.get_text()
        if self.account is None or username != self.account.username:
            users.validate_username(username)
        if self.account is None:
            if not password:
                raise ValueError("Enter a password for the new account.")
        if password or confirm:
            if password != confirm:
                raise ValueError("The passwords do not match.")
            if not password:
                raise ValueError("Enter the new password in both fields.")
        locked = self.locked.get_active() if self.locked is not None else False
        autologin = self.autologin.get_active() if self.autologin is not None else False
        return username, full_name, admin, locked, autologin, password

    def _apply(
        self,
        username: str,
        full_name: str,
        admin: bool,
        locked: bool,
        autologin: bool,
        password: str,
    ) -> None:
        assert self.account is not None
        account = self.account
        if username != account.username:
            users.set_username(account.path, username)
        if full_name != account.real_name:
            users.set_real_name(account.path, full_name)
        if admin != account.administrator:
            users.set_account_type(account.path, admin)
        if locked != account.locked:
            users.set_locked(account.path, locked)
        if autologin != account.automatic_login:
            users.set_automatic_login(account.path, autologin)
        if password:
            users.set_password(account.path, password)

    def _start(self, work, message: str) -> None:
        self.set_sensitive(False)
        run_async(
            work,
            lambda _result: self._done(message),
            self._failed,
        )

    def _done(self, message: str) -> None:
        self.page.toast(message)
        self.page.reload()
        self.close()

    def _failed(self, err: BaseException) -> None:
        self.set_sensitive(True)
        self._show_error("The account was not changed", err)

    def _show_error(self, heading: str, err: BaseException) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=error_text(err))
        dialog.add_response("close", "Close")
        dialog.set_default_response("close")
        dialog.present(self)

    def _confirm_delete(self, _button: Gtk.Button) -> None:
        if self.account is None:
            return
        dialog = Adw.AlertDialog(
            heading=f"Delete {self.account.display_name}?",
            body="The account will no longer be able to sign in. "
            "This cannot be undone.",
        )
        remove_files = Gtk.CheckButton(label="Also remove the account's home directory")
        remove_files.set_margin_top(12)
        dialog.set_extra_child(remove_files)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_default_response("cancel")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def answered(_dialog: Adw.AlertDialog, response: str) -> None:
            if response == "delete":
                self._delete(remove_files.get_active())

        dialog.connect("response", answered)
        dialog.present(self)

    def _delete(self, remove_files: bool) -> None:
        if self.account is None:
            return
        self.set_sensitive(False)
        run_async(
            lambda: users.delete(self.account.path, remove_files),
            lambda _result: self._deleted(),
            self._failed,
        )

    def _deleted(self) -> None:
        self.page.toast("Account deleted")
        self.page.reload()
        self.close()
