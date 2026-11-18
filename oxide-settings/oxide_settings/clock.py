"""The clock and the time zone, through systemd-timedated.

`timedatectl show` is key=value, which is the stable half of its output; the
table it prints for people is not. Setting the clock's source or zone needs
polkit, so a refusal is passed on as the daemon's own message.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Status:
    timezone: str
    ntp: bool
    can_ntp: bool
    synchronized: bool
    local_rtc: bool


def _run(*args: str) -> str:
    try:
        result = subprocess.run(
            ["timedatectl", *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as err:
        raise RuntimeError("Date and time are not managed by systemd here.") from err
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "The clock service did not answer.")
    return result.stdout


def status() -> Status:
    values: dict[str, str] = {}
    for line in _run("show").splitlines():
        key, separator, value = line.partition("=")
        if separator:
            values[key.strip()] = value.strip()
    return Status(
        timezone=values.get("Timezone", ""),
        ntp=values.get("NTP", "no") == "yes",
        can_ntp=values.get("CanNTP", "no") == "yes",
        synchronized=values.get("NTPSynchronized", "no") == "yes",
        local_rtc=values.get("LocalRTC", "no") == "yes",
    )


def timezones() -> list[str]:
    return [line.strip() for line in _run("list-timezones").splitlines() if line.strip()]


TIMEDATED_PATH = "/org/freedesktop/timedate1"
TIMEDATED_INTERFACE = "org.freedesktop.timedate1"


def _timedated(method: str, signature: str, args) -> None:
    """Ask systemd-timedated, with polkit doing the asking.

    The helper tools (`timedatectl`) carry their own conversation with the
    authority; calling the daemon directly lets this session's polkit agent be
    the one that shows the password prompt.
    """
    from . import dbus

    connection = dbus.bus(system=True)
    dbus.call(
        connection,
        TIMEDATED,
        TIMEDATED_PATH,
        TIMEDATED_INTERFACE,
        method,
        signature,
        args,
        None,
        timeout=120_000,
    )


def set_ntp(enabled: bool) -> None:
    _timedated("SetNTP", "(bb)", (enabled, True))


def set_timezone(zone: str) -> None:
    _timedated("SetTimezone", "(sb)", (zone.strip(), True))


def set_time(when: datetime) -> None:
    """Set the clock by hand; only meaningful while NTP is off.

    timedated takes microseconds since the epoch, in UTC, with a flag for a
    relative adjustment and one for interactive authentication.
    """
    usec = int(round(when.timestamp() * 1_000_000))
    _timedated("SetTime", "(xbb)", (usec, False, True))

TIMEDATED = "org.freedesktop.timedate1"


def available() -> bool:
    """Whether the clock is managed here at all."""
    from . import dbus

    try:
        connection = dbus.bus(system=True)
    except dbus.DBusError:
        return False
    return dbus.has_owner(connection, TIMEDATED) or dbus.activatable(
        connection, TIMEDATED
    )
