"""NetworkManager, for Wi-Fi and wired networks.

NetworkManager's D-Bus API is large. What is here is the part a settings app
needs on its first day: what radios and devices exist, which access points are
in range, joining one, and leaving it. The rest (profiles, VPNs, static
addresses) is a page of its own and not a reason to reach for `nmcli`.

The module imports no GI at load time: `network.ssid_text` and the state maps
can be tested without a bus.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from . import dbus

NM = "org.freedesktop.NetworkManager"
NM_PATH = "/org/freedesktop/NetworkManager"
DEVICE = "org.freedesktop.NetworkManager.Device"
WIRELESS = "org.freedesktop.NetworkManager.Device.Wireless"
ACCESS_POINT = "org.freedesktop.NetworkManager.AccessPoint"
ACTIVE = "org.freedesktop.NetworkManager.Connection.Active"

DEVICE_TYPE_ETHERNET = 1
DEVICE_TYPE_WIFI = 2
DEVICE_TYPE_MODEM = 8

# The device states, shortened to what a row can say.
DEVICE_STATES = {
    10: "unmanaged",
    20: "unavailable",
    30: "disconnected",
    40: "connecting",
    50: "connecting",
    60: "needs a secret",
    70: "connecting",
    80: "connecting",
    90: "connecting",
    100: "connected",
    110: "disconnecting",
    120: "failed",
}


@dataclass(frozen=True)
class WifiNetwork:
    ssid: str
    strength: int
    secure: bool
    active: bool
    device: str
    ap: str


@dataclass(frozen=True)
class Device:
    path: str
    name: str
    kind: str
    state: str
    connection: str | None


def ssid_text(raw) -> str:
    """The bytes of an SSID as text.

    An SSID is bytes, not a string: a network is free to call itself something
    that is not UTF-8, and `replace` shows that as it is instead of throwing the
    network away.
    """
    if isinstance(raw, str):
        return raw
    try:
        return bytes(raw).decode("utf-8", "replace")
    except Exception:
        return str(raw)


def device_state_name(state: int) -> str:
    return DEVICE_STATES.get(int(state), f"state {state}")


def _bus():
    return dbus.bus(system=True)


def available() -> bool:
    return dbus.has_owner(_bus(), NM)


def wifi_enabled() -> bool:
    connection = _bus()
    return bool(dbus.get_property(connection, NM, NM_PATH, NM, "WirelessEnabled"))


def set_wifi_enabled(enabled: bool) -> None:
    connection = _bus()
    dbus.set_property(connection, NM, NM_PATH, NM, "WirelessEnabled", "b", enabled)


def _device_paths() -> list[str]:
    connection = _bus()
    return list(dbus.get_property(connection, NM, NM_PATH, NM, "Devices") or [])


def _connection_name(connection, path: str) -> str | None:
    if not path or path == "/":
        return None
    try:
        return dbus.get_property(connection, NM, path, ACTIVE, "Id")
    except dbus.DBusError:
        return None


def devices() -> list[Device]:
    connection = _bus()
    result: list[Device] = []
    for path in _device_paths():
        try:
            kind = int(dbus.get_property(connection, NM, path, DEVICE, "DeviceType"))
            name = dbus.get_property(connection, NM, path, DEVICE, "Interface")
            state = int(dbus.get_property(connection, NM, path, DEVICE, "State"))
            active = dbus.get_property(connection, NM, path, DEVICE, "ActiveConnection")
        except dbus.DBusError:
            continue
        kind_name = "wifi" if kind == DEVICE_TYPE_WIFI else "ethernet" if kind == DEVICE_TYPE_ETHERNET else "modem" if kind == DEVICE_TYPE_MODEM else "device"
        result.append(
            Device(
                path=path,
                name=str(name),
                kind=kind_name,
                state=device_state_name(state),
                connection=_connection_name(connection, active or "/"),
            )
        )
    return result


def _wifi_device_paths() -> list[str]:
    connection = _bus()
    paths: list[str] = []
    for path in _device_paths():
        try:
            kind = int(dbus.get_property(connection, NM, path, DEVICE, "DeviceType"))
        except dbus.DBusError:
            continue
        if kind == DEVICE_TYPE_WIFI:
            paths.append(path)
    return paths


def scan() -> None:
    """Ask every Wi-Fi device for a scan.

    `RequestScan` is allowed to fail with "already scanning"; that is not an
    error the user caused or can do anything about.
    """
    connection = _bus()
    _Gio, GLib = dbus._gi()
    for path in _wifi_device_paths():
        try:
            dbus.call(
                connection,
                NM,
                path,
                WIRELESS,
                "RequestScan",
                "(a{sv})",
                ({},),
            )
        except dbus.DBusError:
            continue


def wifi_networks(do_scan: bool = False) -> list[WifiNetwork]:
    if do_scan:
        scan()
    connection = _bus()
    found: dict[str, WifiNetwork] = {}
    for device in _wifi_device_paths():
        try:
            active_ap = dbus.get_property(connection, NM, device, WIRELESS, "ActiveAccessPoint")
        except dbus.DBusError:
            active_ap = "/"
        try:
            access_points = dbus.get_property(connection, NM, device, WIRELESS, "AccessPoints") or []
        except dbus.DBusError:
            continue
        for ap in access_points:
            try:
                ssid = ssid_text(dbus.get_property(connection, NM, ap, ACCESS_POINT, "Ssid"))
                strength = int(dbus.get_property(connection, NM, ap, ACCESS_POINT, "Strength"))
                flags = int(dbus.get_property(connection, NM, ap, ACCESS_POINT, "Flags"))
                wpa = int(dbus.get_property(connection, NM, ap, ACCESS_POINT, "WpaFlags"))
                rsn = int(dbus.get_property(connection, NM, ap, ACCESS_POINT, "RsnFlags"))
            except dbus.DBusError:
                continue
            if not ssid:
                # A hidden network has no name to show. Joining it needs a
                # hidden-network profile, which is a later page.
                continue
            privacy = bool(flags & 0x1)
            network = WifiNetwork(
                ssid=ssid,
                strength=strength,
                secure=privacy or bool(wpa) or bool(rsn),
                active=active_ap == ap,
                device=device,
                ap=ap,
            )
            current = found.get(ssid)
            if current is None or network.active or (not current.active and network.strength > current.strength):
                found[ssid] = network
    return sorted(found.values(), key=lambda network: (not network.active, -network.strength, network.ssid.casefold()))


def connect_wifi(ssid: str, password: str | None = None) -> str:
    """Join `ssid` and return the active connection's object path.

    The profile is built in the same shape `nmcli` builds one: a connection
    section, the wireless section with the SSID as bytes, and a security
    section only when there is a secret to put in it.
    """
    _Gio, GLib = dbus._gi()
    networks = wifi_networks()
    target = next((network for network in networks if network.ssid == ssid), None)
    if target is None:
        raise ValueError(f"{ssid!r} is not in range")

    def v(signature: str, value):
        return GLib.Variant(signature, value)

    settings = {
        "connection": {
            "id": v("s", ssid),
            "type": v("s", "802-11-wireless"),
            "uuid": v("s", str(uuid.uuid4())),
        },
        "802-11-wireless": {
            "ssid": v("ay", ssid.encode("utf-8")),
        },
    }
    if target.secure:
        if not password:
            raise ValueError("this network needs a password")
        settings["802-11-wireless-security"] = {
            "key-mgmt": v("s", "wpa-psk"),
            "psk": v("s", password),
        }

    connection = _bus()
    reply = dbus.call(
        connection,
        NM,
        NM_PATH,
        NM,
        "AddAndActivateConnection",
        "(a{sa{sv}}oo)",
        (settings, target.device, target.ap),
        "(oo)",
        timeout=15000,
    )
    _profile, active = reply.unpack()
    return active


def disconnect(device_path: str) -> None:
    connection = _bus()
    dbus.call(connection, NM, device_path, DEVICE, "Disconnect", None, ())
