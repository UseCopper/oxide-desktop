"""A very small layer over Gio's D-Bus calls.

Everything is synchronous. The caller decides where that is acceptable: the
CLI calls it directly, the GUI calls it on a worker thread. Keeping the D-Bus
code here rather than sprinkling `Gio` through the modules means a module can
be imported (and its pure parsers tested) without a bus, a display, or even
PyGObject installed.

Errors are two kinds, because callers act differently on them:
`ServiceUnavailable` means the thing is not running or not installed, which is
a state to show; `DBusError` means the thing is there and said no.
"""

from __future__ import annotations

from typing import Any, Iterable


class DBusError(RuntimeError):
    """A D-Bus call reached a service and was refused."""


class ServiceUnavailable(DBusError):
    """The service is not running, not installed, or there is no bus."""


def _gi():
    import gi

    gi.require_version("Gio", "2.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import Gio, GLib

    return Gio, GLib


def bus(system: bool):
    """The system or session bus, or `ServiceUnavailable`."""
    Gio, GLib = _gi()
    try:
        return Gio.bus_get_sync(Gio.BusType.SYSTEM if system else Gio.BusType.SESSION, None)
    except GLib.Error as err:
        kind = "system" if system else "session"
        raise ServiceUnavailable(f"no {kind} bus: {err.message}") from err


def call(
    connection,
    destination: str,
    path: str,
    interface: str,
    method: str,
    signature: str | None = None,
    args: Iterable[Any] = (),
    reply: str | None = None,
    timeout: int = 3000,
):
    """Call a method and return the reply variant.

    `timeout` is in milliseconds. A call that would take longer than that is
    not worth keeping a settings window waiting for.
    """
    Gio, GLib = _gi()
    parameters = GLib.Variant(signature, args) if signature else None
    reply_type = GLib.VariantType.new(reply) if reply else None
    try:
        return connection.call_sync(
            destination,
            path,
            interface,
            method,
            parameters,
            reply_type,
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            timeout,
            None,
        )
    except GLib.Error as err:
        message = err.message or str(err)
        lowered = message.lower()
        if (
            "serviceno" in lowered
            or "serviceunknown" in lowered
            or "namehasnoowner" in lowered
            or "not provided by any .service files" in lowered
            or "could not connect" in lowered
        ):
            raise ServiceUnavailable(message) from err
        raise DBusError(message) from err


def has_owner(connection, name: str) -> bool:
    """Whether `name` is on the bus right now.

    A name that is merely activatable is not owned; calling a method on it is
    still the right way to find out whether it exists.
    """
    reply = call(
        connection,
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "NameHasOwner",
        "(s)",
        (name,),
        "(b)",
    )
    return bool(reply.unpack()[0])


def activatable(connection, name: str) -> bool:
    """Whether the bus knows a service file for `name` that it could start."""
    reply = call(
        connection,
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "ListActivatableNames",
        None,
        (),
        "(as)",
    )
    return name in reply.unpack()[0]


def unpack(value):
    """Turn a variant into Python values, or give it back if it is not one."""
    try:
        return value.unpack()
    except Exception:
        return value


def get_property(
    connection, destination: str, path: str, interface: str, name: str
):
    reply = call(
        connection,
        destination,
        path,
        "org.freedesktop.DBus.Properties",
        "Get",
        "(ss)",
        (interface, name),
        "(v)",
    )
    return unpack(reply.unpack()[0])


def set_property(
    connection,
    destination: str,
    path: str,
    interface: str,
    name: str,
    signature: str,
    value: Any,
) -> None:
    _Gio, GLib = _gi()
    call(
        connection,
        destination,
        path,
        "org.freedesktop.DBus.Properties",
        "Set",
        "(ssv)",
        (interface, name, GLib.Variant(signature, value)),
        None,
    )


def managed_objects(connection, destination: str, path: str = "/") -> dict:
    """`GetManagedObjects`, as `{object_path: {interface: {property: value}}}`."""
    reply = call(
        connection,
        destination,
        path,
        "org.freedesktop.DBus.ObjectManager",
        "GetManagedObjects",
        None,
        (),
        "(a{oa{sa{sv}}})",
    )
    return reply.unpack()[0]
