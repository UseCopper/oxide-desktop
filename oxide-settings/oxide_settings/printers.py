"""Printers, through CUPS' `lpstat`.

A printer that is not in `lpstat` is not a printer the session can use. The
default is a CUPS property, not a field on the printer, so it is parsed from
the same call and attached to the entry it names.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

_PRINTER = re.compile(r"^printer\s+(\S+)\s+(?:is\s+)?(.+?)(?:\.\s|$)", re.IGNORECASE)
_DEFAULT = re.compile(r"^system default destination:\s*(\S+)", re.IGNORECASE)


@dataclass(frozen=True)
class Printer:
    name: str
    state: str
    is_default: bool


@dataclass(frozen=True)
class Discovered:
    name: str
    uri: str


def discover(timeout: int = 4) -> list[Discovered]:
    """Printers advertising IPP on the local network.

    mDNS is asked first, because it carries the name a person recognises; the
    IPP browser is the fallback for a host without avahi.
    """
    found = _discover_avahi(timeout)
    if not found:
        found = _discover_ippfind(timeout)
    unique = {printer.uri: printer for printer in found}
    return sorted(unique.values(), key=lambda printer: printer.name.casefold())


def _unescape(value: str) -> str:
    """Undo the octal escapes avahi's parseable output uses for spaces."""
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 10)), value)


def _discover_avahi(timeout: int) -> list[Discovered]:
    try:
        result = subprocess.run(
            ["avahi-browse", "-rtp", "_ipp._tcp"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    found: list[Discovered] = []
    for line in result.stdout.splitlines():
        if not line.startswith("="):
            continue
        parts = line.split(";", 9)
        if len(parts) < 10 or parts[2] != "IPv4":
            continue
        name = _unescape(parts[3].strip())
        host = parts[6].strip() or parts[7].strip()
        port = parts[8].strip() or "631"
        if not host:
            continue
        resource = "ipp/print"
        match = re.search(r'"rp=([^"]+)"', parts[9])
        if match:
            resource = match.group(1).strip("/")
        found.append(
            Discovered(
                name=name or host,
                uri=f"ipp://{host}:{port}/{resource}",
            )
        )
    return found


def _discover_ippfind(timeout: int) -> list[Discovered]:
    try:
        result = subprocess.run(
            ["ippfind", "-T", str(timeout), "-x", "echo", "{}", ";"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout + 2,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    found: list[Discovered] = []
    for line in result.stdout.splitlines():
        uri = line.strip()
        if not uri.startswith(("ipp://", "ipps://")):
            continue
        tail = uri.rstrip("/").rsplit("/", 1)[-1]
        found.append(Discovered(name=tail or uri, uri=uri))
    return found


def _run(*args: str) -> str:
    try:
        result = subprocess.run(
            ["lpstat", *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as err:
        raise RuntimeError("CUPS is not installed.") from err
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "CUPS did not answer.")
    return result.stdout


def printers() -> list[Printer]:
    try:
        output = _run("-p", "-d")
    except RuntimeError as err:
        message = str(err).lower()
        # A machine with no printers is not a broken printer service.
        if "no destinations added" in message or "no system default" in message:
            return []
        raise
    default = ""
    found: list[tuple[str, str]] = []
    for line in output.splitlines():
        match = _DEFAULT.match(line)
        if match:
            default = match.group(1)
            continue
        match = _PRINTER.match(line)
        if match:
            found.append((match.group(1), match.group(2).strip()))

    return [
        Printer(
            name=name,
            state=state,
            is_default=name == default,
        )
        for name, state in found
    ]


# cups-pk-helper is the CUPS administration service: its methods carry polkit
# actions, so the password prompt comes from this session's agent instead of
# from `pkexec` asking in its own way.
CUPS_HELPER = "org.opensuse.CupsPkHelper.Mechanism"


def _helper_available() -> bool:
    try:
        from . import dbus

        connection = dbus.bus(system=True)
        return dbus.has_owner(connection, CUPS_HELPER) or dbus.activatable(
            connection, CUPS_HELPER
        )
    except dbus.DBusError:
        return False


def _helper(method: str, signature: str, args) -> None:
    from . import dbus

    reply = dbus.call(
        dbus.bus(system=True),
        CUPS_HELPER,
        "/",
        CUPS_HELPER,
        method,
        signature,
        args,
        "(s)",
        timeout=300_000,
    )
    error = reply.unpack()[0]
    if error:
        raise RuntimeError(error)


def set_default(name: str) -> None:
    if _helper_available():
        _helper("PrinterSetDefault", "(s)", (name,))
        return
    try:
        result = subprocess.run(
            ["lpoptions", "-d", name],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as err:
        raise RuntimeError("CUPS is not installed.") from err
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "Could not set the default printer.")


def open_settings() -> None:
    """Open the thing that can add a printer.

    CUPS' own web interface is the one that is always there. A dedicated
    printer tool is nicer when it is installed, so it is preferred.
    """
    from gi.repository import Gio

    for command in (["system-config-printer"], ["xdg-open", "http://localhost:631"]):
        try:
            Gio.Subprocess.new(command, Gio.SubprocessFlags.NONE)
            return
        except Exception:  # noqa: BLE001 - try the next one
            continue
    raise RuntimeError("No printer setup tool was found.")


def add(name: str, uri: str, location: str = "") -> None:
    """Add a printer through CUPS, asking polkit for the privilege."""
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", name.strip()).strip("-")
    uri = uri.strip()
    if not name or not uri:
        raise ValueError("A printer needs a name and a device address.")

    if _helper_available():
        ppd = "everywhere" if uri.startswith(("ipp://", "ipps://")) else ""
        _helper(
            "PrinterAdd",
            "(sssss)",
            (name, uri, ppd, "", location.strip()),
        )
        return

    command = ["lpadmin", "-p", name, "-E", "-v", uri]
    if location.strip():
        command += ["-L", location.strip()]
    if uri.startswith(("ipp://", "ipps://")):
        command += ["-m", "everywhere"]

    import shutil

    if shutil.which("pkexec"):
        command.insert(0, "pkexec")
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError as err:
        raise RuntimeError("CUPS is not installed.") from err
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "CUPS refused the printer.")


def remove(name: str) -> None:
    """Remove a printer through CUPS, asking polkit for the privilege."""
    if _helper_available():
        _helper("PrinterDelete", "(s)", (name,))
        return

    command = ["lpadmin", "-x", name]
    import shutil

    if shutil.which("pkexec"):
        command.insert(0, "pkexec")
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError as err:
        raise RuntimeError("CUPS is not installed.") from err
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "CUPS refused to remove the printer.")


def available() -> bool:
    """Whether CUPS is here to ask.

    No printers is not the same as no CUPS: the page is where a printer gets
    added, so only a missing or unreachable scheduler hides it.
    """
    try:
        _run("-r")
    except RuntimeError:
        return False
    return True
