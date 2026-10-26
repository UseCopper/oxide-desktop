"""Local user accounts, through AccountsService.

AccountsService is the daemon that already owns the answer to "who is on this
machine": it is what a display manager and a desktop login screen read. Going
to `/etc/passwd` instead would show system accounts and miss avatars, so the
rows here would be both noisier and emptier.

Creating users and changing passwords need policy authorisation and are not in
this prototype. The list is what a first account page can do honestly.
"""

from __future__ import annotations

import os
import pwd
from dataclasses import dataclass

from . import dbus

ACCOUNTS = "org.freedesktop.Accounts"
ACCOUNTS_PATH = "/org/freedesktop/Accounts"
USER = "org.freedesktop.Accounts.User"

ACCOUNT_TYPE_STANDARD = 0
ACCOUNT_TYPE_ADMINISTRATOR = 1


@dataclass(frozen=True)
class User:
    path: str
    username: str
    real_name: str
    account_type: str
    icon_file: str
    system_account: bool
    automatic_login: bool
    locked: bool

    @property
    def current(self) -> bool:
        return self.username == current_username()

    @property
    def display_name(self) -> str:
        return self.real_name or self.username


def current_username() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return os.environ.get("USER", "")


def _bus():
    return dbus.bus(system=True)


def available() -> bool:
    return dbus.has_owner(_bus(), ACCOUNTS)


def _property(connection, path: str, name: str, default=None):
    try:
        return dbus.get_property(connection, ACCOUNTS, path, USER, name)
    except dbus.DBusError:
        return default


def users() -> list[User]:
    connection = _bus()
    reply = dbus.call(
        connection,
        ACCOUNTS,
        ACCOUNTS_PATH,
        ACCOUNTS,
        "ListCachedUsers",
        None,
        (),
        "(ao)",
    )
    paths = reply.unpack()[0]
    result: list[User] = []
    for path in paths:
        username = str(_property(connection, path, "UserName", ""))
        if not username:
            continue
        account_type = int(_property(connection, path, "AccountType", ACCOUNT_TYPE_STANDARD) or 0)
        result.append(
            User(
                path=path,
                username=username,
                real_name=str(_property(connection, path, "RealName", "") or ""),
                account_type=(
                    "administrator"
                    if account_type == ACCOUNT_TYPE_ADMINISTRATOR
                    else "standard"
                ),
                icon_file=str(_property(connection, path, "IconFile", "") or ""),
                system_account=bool(_property(connection, path, "SystemAccount", False)),
                automatic_login=bool(_property(connection, path, "AutomaticLogin", False)),
                locked=bool(_property(connection, path, "Locked", False)),
            )
        )
    return sorted(result, key=lambda user: (not user.current, user.username.casefold()))
