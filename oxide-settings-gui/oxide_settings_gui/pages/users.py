"""Local accounts, from AccountsService, and the changes that make them useful."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk

from oxide_settings import users

from .. import icons, widgets
from ..tasks import error_text, run_async
from .base import Page


class UsersPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Users",
            "users",
            keywords=(
                "users",
                "accounts",
                "login",
                "password",
                "administrator",
                "avatar",
                "sign in",
            ),
        )

        add_button = Gtk.Button()
        add_button.set_child(icons.image("add", 16))
        add_button.set_tooltip_text("Add an account")
        add_button.add_css_class("flat")
        add_button.connect("clicked", self._add_clicked)
        self.header.add_action(add_button)

        self.group = widgets.Group("Users")
        self.add(self.group)

    # -------------------------------------------------------------- loading

    def reload(self) -> None:
        self.load(users.users, self._loaded, self._failed)

    def _failed(self, err: BaseException) -> None:
        self.group.clear()
        self.group.set_visible(False)
        self.show_error(err)

    def _loaded(self, accounts) -> None:
        self.group.set_visible(True)
        self.group.clear()
        if not accounts:
            self.group.add_row(self._empty())
            return

        for account in accounts:
            details = [
                account.username,
                "admin" if account.administrator else "user",
            ]
            if account.automatic_login:
                details.append("signs in automatically")
            if account.locked:
                details.append("locked")
            if account.system_account:
                details.append("system account")

            row = widgets.Row(account.display_name, " · ".join(details))
            row.add_prefix(self._avatar(account))
            if account.current:
                row.add_title_suffix(widgets.Badge("You", "accent"))
            if account.locked:
                row.add_title_suffix(widgets.Badge("Locked", "warning"))
            if not account.system_account:
                manage = Gtk.Button(label="Manage")
                manage.add_css_class("flat")
                manage.connect(
                    "clicked", lambda _button, account=account: self._manage(account)
                )
                row.add_suffix(manage)
                row.set_action(manage)
            self.group.add(row)

    def _avatar(self, account: users.User) -> Gtk.Widget:
        if account.icon_file and Path(account.icon_file).is_file():
            image = Gtk.Image.new_from_file(account.icon_file)
            image.set_pixel_size(42)
            return image
        return icons.image("avatar", 42)

    @staticmethod
    def _empty() -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(widgets.EmptyState("No local accounts", "users"))
        return row

    # -------------------------------------------------------------- actions

    def _add_clicked(self, _button: Gtk.Button) -> None:
        UserDialog(self, None).present()

    def _manage(self, account: users.User) -> None:
        UserDialog(self, account).present()


class UserDialog(widgets.Dialog):
    """Create an account, or change one."""

    def __init__(self, page: UsersPage, account: users.User | None) -> None:
        title = "Add account" if account is None else "Account"
        super().__init__(title, "", page.get_root())
        self.page = page
        self.account = account
        self.close_on_response = False
        self.set_default_size(540, 640)
        self.set_size_request(430, 400)

        account_section = widgets.FormSection("Account")
        self.username = Gtk.Entry()
        self.username.set_hexpand(True)
        self.full_name = Gtk.Entry()
        self.full_name.set_hexpand(True)
        account_section.add(
            widgets.Field(
                "Username",
                self.username,
                hint="Lower-case letters, digits, '-' and '_' (at most 32 characters).",
            )
        )
        account_section.add(widgets.Field("Full name", self.full_name))
        self.add(account_section)

        options = widgets.FormSection("Options")
        self.admin = widgets.SwitchOption("Administrator")
        options.add(self.admin)
        self.locked: widgets.SwitchOption | None = None
        self.autologin: widgets.SwitchOption | None = None
        if account is not None:
            self.locked = widgets.SwitchOption("Locked")
            self.autologin = widgets.SwitchOption("Sign in automatically")
            options.add(self.locked)
            options.add(self.autologin)
        self.add(options)

        password_section = widgets.FormSection("Password")
        self.password = Gtk.Entry()
        self.password.set_visibility(False)
        self.password.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.password.set_placeholder_text(
            "Password" if account is None else "New password"
        )
        self.confirm = Gtk.Entry()
        self.confirm.set_visibility(False)
        self.confirm.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.confirm.set_placeholder_text("Confirm password")
        password_section.add(widgets.Field("Password", self.password))
        password_section.add(widgets.Field("Confirm password", self.confirm))
        if account is not None:
            hint = Gtk.Label(
                label="Leave both fields empty to keep the current password."
            )
            hint.set_xalign(0.0)
            hint.set_wrap(True)
            hint.add_css_class("field-hint")
            password_section.add(hint)
        self.add(password_section)

        if account is not None:
            self.username.set_text(account.username)
            self.full_name.set_text(account.real_name)
            self.admin.set_active(account.administrator)
            if self.locked is not None:
                self.locked.set_active(account.locked)
                if account.current:
                    self.locked.set_sensitive(False)
                    self.locked.set_tooltip_text(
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
                self._delete_section(account)

        self.add_response("cancel", "Cancel")
        self._save_button = self.add_response(
            "save",
            "Create" if account is None else "Save",
            "suggested",
        )
        self.set_default_response("save")
        self.connect("response", self._answered)

    # ------------------------------------------------------------- deletion

    def _delete_section(self, account: users.User) -> None:
        section = widgets.FormSection("Delete account")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        label = Gtk.Label(label=f"Delete {account.display_name}")
        label.set_xalign(0.0)
        label.set_hexpand(True)
        button = Gtk.Button(label="Delete…")
        button.add_css_class("destructive")
        button.connect("clicked", self._confirm_delete)
        row.append(label)
        row.append(button)
        section.add(row)
        self.add(section)

    def _confirm_delete(self, _button: Gtk.Button) -> None:
        if self.account is None:
            return
        dialog = widgets.Dialog(
            f"Delete {self.account.display_name}?",
            "The account will no longer be able to sign in. This cannot be undone.",
            self,
        )
        remove_files = Gtk.CheckButton(
            label="Also remove the account's home directory"
        )
        remove_files.set_margin_top(6)
        dialog.add(remove_files)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete", "destructive")
        dialog.set_default_response("cancel")

        def answered(_dialog, response: str) -> None:
            if response == "delete":
                self._delete(remove_files.get_active())

        dialog.connect("response", answered)
        dialog.present()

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
        self.page.reload()
        self.close()

    # -------------------------------------------------------------- saving

    def _answered(self, _dialog, response: str) -> None:
        if response == "cancel":
            self.close()
        elif response == "save":
            self._save()

    def _save(self) -> None:
        try:
            values = self._values()
        except ValueError as err:
            self._show_error("Check the account", err)
            return
        username, full_name, admin, locked, autologin, password = values
        if self.account is None:
            work = lambda: users.create(username, full_name, admin, password)
            self._start(work, "Account created")
        else:
            work = lambda: self._apply(
                username,
                full_name,
                admin,
                locked,
                autologin,
                password,
            )
            self._start(work, "Account saved")

    def _values(self):
        username = self.username.get_text().strip()
        full_name = self.full_name.get_text().strip()
        admin = self.admin.get_active()
        password = self.password.get_text()
        confirm = self.confirm.get_text()

        if self.account is None or username != self.account.username:
            users.validate_username(username)
        if self.account is None and not password:
            raise ValueError("Enter a password for the new account.")
        if password or confirm:
            if password != confirm:
                raise ValueError("The passwords do not match.")
            if not password:
                raise ValueError("Enter the new password in both fields.")

        locked = self.locked.get_active() if self.locked is not None else False
        autologin = (
            self.autologin.get_active() if self.autologin is not None else False
        )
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
        run_async(work, lambda _result: self._done(message), self._failed)

    def _done(self, _message: str) -> None:
        self.page.reload()
        self.close()

    def _failed(self, err: BaseException) -> None:
        self.set_sensitive(True)
        self._show_error("The account was not changed", err)

    def _show_error(self, heading: str, err: BaseException) -> None:
        existing = getattr(self, "_error_notice", None)
        if existing is not None:
            try:
                self.content.remove(existing)
            except (TypeError, ValueError):
                pass
        notice = widgets.Notice(
            heading,
            error_text(err),
            "warning",
            "warning",
        )
        self.content.prepend(notice)
        self._error_notice = notice
