"""Local user accounts, through AccountsService.

AccountsService is the daemon that already owns the answer to "who is on this
machine": it is what a display manager and a desktop login screen read. Going
to `/etc/passwd` instead would show system accounts and miss avatars, so the
rows here would be both noisier and emptier.

The changes go through AccountsService's own methods rather than editing
`/etc/passwd`: creating a user, deleting one, changing a username, an account
type, a password or whether an account is locked. Those methods are policy
checked. The first sensitive call makes the system ask for authentication
(through whichever polkit agent the session has); without an agent the call is
refused and the caller gets a `DBusError` saying so, not a quiet no-op.

`SetPassword` takes a crypt(3) hash, not a clear password. `hash_password`
makes a SHA-512 one with `openssl` (or Python's `crypt` where that still
exists); the clear password never appears in an argument list, only on the
helper's standard input.
"""

from __future__ import annotations

import os
import pwd
import re
import subprocess
from dataclasses import dataclass

from . import dbus

ACCOUNTS = "org.freedesktop.Accounts"
ACCOUNTS_PATH = "/org/freedesktop/Accounts"
USER = "org.freedesktop.Accounts.User"

ACCOUNT_TYPE_STANDARD = 0
ACCOUNT_TYPE_ADMINISTRATOR = 1

# A login name for a person, not a system daemon: lower case, no spaces, and
# short enough for the tools that still assume a traditional login name.
USERNAME_PATTERN = re.compile(r"[a-z_][a-z0-9_-]{0,31}\Z")

# Authentication can take a while: the polkit prompt is a window the user has
# to read and answer. A short D-Bus timeout would turn "thinking about it" into
# a failure.
AUTH_TIMEOUT = 60_000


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
    uid: int

    @property
    def current(self) -> bool:
        return self.username == current_username() or self.uid == os.getuid()

    @property
    def administrator(self) -> bool:
        return self.account_type == "administrator"

    @property
    def display_name(self) -> str:
        return self.real_name or self.username


def current_username() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return os.environ.get("USER", "")


def validate_username(username: str) -> str:
    """Return a usable login name or explain why it is not one.

    The rules are the conservative ones every account tool agrees on. A name
    that exists is left for AccountsService to refuse: only it knows about
    accounts that are not cached yet.
    """
    value = username.strip()
    if not USERNAME_PATTERN.fullmatch(value):
        raise ValueError(
            "A username must start with a lower-case letter or underscore, "
            "then use lower-case letters, digits, '-' or '_' (at most 32 characters)."
        )
    return value


def hash_password(password: str) -> str:
    """A SHA-512 crypt(3) hash for AccountsService.

    The clear password goes to the helper on stdin, never in argv where
    `ps` could see it. Python 3.13 removed the `crypt` module, so `openssl` is
    the first choice and `crypt` is the fallback for older interpreters.
    """
    if not password:
        raise ValueError("The password cannot be empty.")
    try:
        completed = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"],
            input=password,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        hashed = _crypt_fallback(password)
        if hashed is None:
            raise RuntimeError(
                "No crypt(3) helper is available to hash the password."
            ) from err
        return hashed
    hashed = completed.stdout.strip()
    if completed.returncode != 0 or not hashed.startswith("$6$"):
        # openssl is present but could not do the job. Fall back to the
        # interpreter's crypt where it still exists rather than refusing a
        # password the machine could hash.
        fallback = _crypt_fallback(password)
        if fallback is not None:
            return fallback
        raise RuntimeError("The password could not be hashed.")
    return hashed


def _crypt_fallback(password: str) -> str | None:
    try:
        import crypt  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        hashed = crypt.crypt(password, crypt.mksalt(crypt.METHOD_SHA512))
    except (OSError, ValueError):
        return None
    return hashed if hashed and hashed.startswith("$6$") else None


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
                uid=int(_property(connection, path, "Uid", 0) or 0),
            )
        )
    return sorted(result, key=lambda user: (not user.current, user.username.casefold()))


def _mutate(
    connection,
    path: str,
    interface: str,
    method: str,
    signature: str | None,
    args,
) -> None:
    """Run a policy-checked method, with the bus's refusal made readable."""
    try:
        dbus.call(
            connection,
            ACCOUNTS,
            path,
            interface,
            method,
            signature,
            args,
            None,
            timeout=AUTH_TIMEOUT,
        )
    except dbus.DBusError as err:
        message = str(err)
        lowered = message.lower()
        if (
            "not authorized" in lowered
            or "notauthorized" in lowered
            or "insufficient privileges" in lowered
            or "not permitted" in lowered
        ):
            raise dbus.DBusError(
                "The change was not authorized. Approve the authentication prompt, "
                "or ask an administrator to make it."
            ) from err
        if "cancelled" in lowered or "canceled" in lowered or "dismissed" in lowered:
            raise dbus.DBusError("The authentication prompt was cancelled.") from err
        raise


def _set_password_hash(connection, path: str, hashed: str, hint: str = "") -> None:
    _mutate(connection, path, USER, "SetPassword", "(ss)", (hashed, hint))


def create(
    username: str,
    full_name: str,
    administrator: bool,
    password: str,
    hint: str = "",
) -> str:
    """Create a local account and give it its first password.

    AccountsService creates the account without a password (which leaves it
    unusable from a login screen), so setting one is part of the operation. If
    that second step fails, the half-made account is removed rather than left
    as a surprise in the account list.
    """
    name = validate_username(username)
    if not password:
        raise ValueError("A password is required for a new account.")
    hashed = hash_password(password)
    connection = _bus()
    reply = dbus.call(
        connection,
        ACCOUNTS,
        ACCOUNTS_PATH,
        ACCOUNTS,
        "CreateUser",
        "(ssi)",
        (
            name,
            full_name.strip(),
            ACCOUNT_TYPE_ADMINISTRATOR if administrator else ACCOUNT_TYPE_STANDARD,
        ),
        "(o)",
        timeout=AUTH_TIMEOUT,
    )
    path = reply.unpack()[0]
    try:
        _set_password_hash(connection, path, hashed, hint)
    except Exception:
        try:
            uid = int(_property(connection, path, "Uid", 0) or 0)
            if uid > 0:
                dbus.call(
                    connection,
                    ACCOUNTS,
                    ACCOUNTS_PATH,
                    ACCOUNTS,
                    "DeleteUser",
                    "(xb)",
                    (uid, False),
                    None,
                    timeout=AUTH_TIMEOUT,
                )
        except Exception:
            # The original failure is the one worth reporting; the cleanup is
            # best effort and may itself need an authentication the user has
            # already dismissed.
            pass
        raise
    return path


def delete(path: str, remove_files: bool = False) -> None:
    """Delete an account, optionally along with its home directory."""
    connection = _bus()
    if bool(_property(connection, path, "SystemAccount", False)):
        raise ValueError("System accounts cannot be deleted here.")
    uid = int(_property(connection, path, "Uid", 0) or 0)
    if uid <= 0:
        raise ValueError("That account has no user id to delete.")
    if uid == os.getuid():
        raise ValueError("You cannot delete the account you are signed in to.")
    _mutate(connection, ACCOUNTS_PATH, ACCOUNTS, "DeleteUser", "(xb)", (uid, bool(remove_files)))


def set_username(path: str, username: str) -> None:
    name = validate_username(username)
    _mutate(_bus(), path, USER, "SetUserName", "(s)", (name,))


def set_real_name(path: str, real_name: str) -> None:
    _mutate(_bus(), path, USER, "SetRealName", "(s)", (real_name.strip(),))


def set_account_type(path: str, administrator: bool) -> None:
    _mutate(
        _bus(),
        path,
        USER,
        "SetAccountType",
        "(i)",
        (ACCOUNT_TYPE_ADMINISTRATOR if administrator else ACCOUNT_TYPE_STANDARD,),
    )


def set_locked(path: str, locked: bool) -> None:
    if locked:
        connection = _bus()
        if int(_property(connection, path, "Uid", 0) or 0) == os.getuid():
            raise ValueError("You cannot lock the account you are signed in to.")
    _mutate(_bus(), path, USER, "SetLocked", "(b)", (bool(locked),))


def set_automatic_login(path: str, enabled: bool) -> None:
    _mutate(_bus(), path, USER, "SetAutomaticLogin", "(b)", (bool(enabled),))


def set_password(path: str, password: str, hint: str = "") -> None:
    """Change a password. AccountsService expects the hash, not the clear text."""
    hashed = hash_password(password)
    _set_password_hash(_bus(), path, hashed, hint)
