from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from oxide_settings import users

from .. import icons, widgets
from ..tasks import run_async
from .base import Page


class UsersPage(Page):
    @classmethod
    def available(cls) -> bool:
        return users.available()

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
        add = QPushButton()
        add.setIcon(icons.icon("add", 16))
        add.setToolTip("Add an account")
        add.setProperty("flat", True)
        add.clicked.connect(lambda: UserDialog(self, None).present())
        self.add_action(add)
        self.group = widgets.Group("Users")
        self.add(self.group)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(users.users, self._loaded, self.show_error)

    def _loaded(self, accounts) -> None:
        self.group.clear()
        if not accounts:
            self.group.add(widgets.EmptyState("No local accounts", "users"))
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
                manage = QPushButton("Manage")
                manage.setProperty("flat", True)
                manage.clicked.connect(
                    lambda _button, account=account: UserDialog(
                        self, account
                    ).present()
                )
                row.add_suffix(manage)
                row.set_action(manage)
            self.group.add(row)

    @staticmethod
    def _avatar(account: users.User) -> QWidget:
        label = QLabel()
        if account.icon_file and Path(account.icon_file).is_file():
            pixmap = QPixmap(account.icon_file)
            if not pixmap.isNull():
                label.setPixmap(
                    pixmap.scaled(42, 42, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                return label
        label.setPixmap(icons.icon("avatar", 42).pixmap(42, 42))
        return label


class UserDialog(widgets.Dialog):
    def __init__(self, page: UsersPage, account: users.User | None) -> None:
        title = "Add account" if account is None else "Account"
        super().__init__(title, "", page.window())
        self.page = page
        self.account = account
        self.close_on_response = False
        self.setMinimumSize(540, 640)
        self._error_notice: QWidget | None = None

        account_section = widgets.FormSection()
        self.username = QLineEdit()
        self.full_name = QLineEdit()
        account_section.add(
            widgets.Field(
                "Username",
                self.username,
                "Lower-case letters, digits, '-' and '_' (at most 32 characters).",
            )
        )
        account_section.add(widgets.Field("Full name", self.full_name))
        self.add(account_section)

        options = widgets.FormSection()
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

        password_section = widgets.FormSection()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText(
            "Password" if account is None else "New password"
        )
        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.Password)
        self.confirm.setPlaceholderText("Confirm password")
        password_section.add(widgets.Field("Password", self.password))
        password_section.add(widgets.Field("Confirm password", self.confirm))
        if account is not None:
            hint = QLabel("Leave both fields empty to keep the current password.")
            hint.setObjectName("FieldHint")
            hint.setWordWrap(True)
            password_section.add(hint)
        self.add(password_section)

        if account is not None:
            self.username.setText(account.username)
            self.full_name.setText(account.real_name)
            self.admin.set_active(account.administrator)
            if self.locked is not None:
                self.locked.set_active(account.locked)
                self.locked.setEnabled(not account.current)
            if self.autologin is not None:
                self.autologin.set_active(account.automatic_login)
            if not account.current:
                self._delete_section(account)

        self.add_response("cancel", "Cancel")
        self._save_button = self.add_response(
            "save", "Create" if account is None else "Save", "suggested"
        )
        self.set_default_response("save")
        self.response.connect(self._answered)

    def _delete_section(self, account: users.User) -> None:
        section = widgets.FormSection()
        row = widgets.Row(f"Delete {account.display_name}")
        button = QPushButton("Delete…")
        button.setProperty("kind", "destructive")
        button.clicked.connect(lambda: self._confirm_delete(account))
        row.add_suffix(button)
        row.set_action(button)
        section.add(row)
        self.add(section)

    def _confirm_delete(self, account: users.User) -> None:
        dialog = widgets.Dialog(
            f"Delete {account.display_name}?",
            "The account will no longer be able to sign in. This cannot be undone.",
            self,
        )
        remove_files = widgets.SwitchOption("Also remove the home directory")
        dialog.add(remove_files)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete", "destructive")
        dialog.set_default_response("cancel")

        def answered(response: str) -> None:
            if response == "delete":
                self.setEnabled(False)
                run_async(
                    lambda: users.delete(account.path, remove_files.get_active()),
                    lambda _result: self._deleted(),
                    self._failed,
                )

        dialog.response.connect(answered)
        dialog.present()

    def _deleted(self) -> None:
        self.page.reload()
        self.accept()

    def _answered(self, response: str) -> None:
        if response == "cancel":
            self.accept()
        elif response == "save":
            self._save()

    def _values(self):
        username = self.username.text().strip()
        full_name = self.full_name.text().strip()
        admin = self.admin.get_active()
        password = self.password.text()
        confirm = self.confirm.text()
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

    def _save(self) -> None:
        try:
            values = self._values()
        except ValueError as err:
            self._show_error("Check the account", err)
            return
        username, full_name, admin, locked, autologin, password = values
        if self.account is None:
            work = lambda: users.create(username, full_name, admin, password)
        else:
            work = lambda: self._apply(
                username, full_name, admin, locked, autologin, password
            )
        self.setEnabled(False)
        run_async(work, lambda _result: self._done(), self._failed)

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

    def _done(self) -> None:
        self.page.reload()
        self.accept()

    def _failed(self, err: BaseException) -> None:
        self.setEnabled(True)
        self._show_error("The account was not changed", err)

    def _show_error(self, heading: str, err: BaseException) -> None:
        if self._error_notice is not None:
            self.content.removeWidget(self._error_notice)
            self._error_notice.deleteLater()
        notice = widgets.Notice(heading, str(err), "warning")
        self.content.insertWidget(0, notice)
        self._error_notice = notice
