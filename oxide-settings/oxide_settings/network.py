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

# NM80211ApSecurityFlags: the key-management bits an access point advertises.
KEY_MGMT_PSK = 0x100
KEY_MGMT_802_1X = 0x200
KEY_MGMT_SAE = 0x400
KEY_MGMT_OWE = 0x800
KEY_MGMT_OWE_TM = 0x1000
KEY_MGMT_EAP_SUITE_B_192 = 0x2000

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
    # One of `open`, `owe`, `wpa-psk`, `sae`, `wpa-eap`, `wep`. Kept as a
    # name rather than as the D-Bus flags so the GUI and CLI can decide what
    # to ask for without re-deriving it.
    security: str = "open"

    @property
    def needs_password(self) -> bool:
        """Whether joining this network needs a secret from the person."""
        return self.security in ("wpa-psk", "sae", "wep")

    @property
    def supported(self) -> bool:
        """Whether this page can build a working NetworkManager profile."""
        return self.security not in ("wpa-eap", "wep")


def security_name(privacy: bool, wpa: int, rsn: int) -> str:
    """The key management an access point's flags call for.

    WPA3 transition networks advertise both SAE and PSK; WPA2 is the one every
    client and access point in that pair accepts, so those stay `wpa-psk`.
    Enterprise (802.1X) and WEP need configuration this page does not collect,
    and are named rather than guessed at.
    """
    if rsn & (KEY_MGMT_OWE | KEY_MGMT_OWE_TM):
        return "owe"
    if rsn & KEY_MGMT_SAE:
        if rsn & KEY_MGMT_PSK or wpa & KEY_MGMT_PSK:
            return "wpa-psk"
        return "sae"
    if wpa & KEY_MGMT_PSK or rsn & KEY_MGMT_PSK:
        return "wpa-psk"
    if (
        wpa & KEY_MGMT_802_1X
        or rsn & KEY_MGMT_802_1X
        or rsn & KEY_MGMT_EAP_SUITE_B_192
    ):
        return "wpa-eap"
    if privacy:
        return "wep"
    return "open"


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
            security = security_name(privacy, wpa, rsn)
            network = WifiNetwork(
                ssid=ssid,
                strength=strength,
                secure=security != "open",
                active=active_ap == ap,
                device=device,
                ap=ap,
                security=security,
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
    if target.security in ("wpa-psk", "sae"):
        if not password:
            raise ValueError("this network needs a password")
        settings["802-11-wireless-security"] = {
            "key-mgmt": v("s", "sae" if target.security == "sae" else "wpa-psk"),
            "psk": v("s", password),
        }
    elif target.security == "owe":
        settings["802-11-wireless-security"] = {
            "key-mgmt": v("s", "owe"),
        }
    elif target.security == "wpa-eap":
        raise ValueError(
            "enterprise Wi-Fi needs a username, certificate and EAP method; "
            "this settings app does not configure those yet"
        )
    elif target.security == "wep":
        raise ValueError("WEP networks are not supported")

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


SETTINGS = "org.freedesktop.NetworkManager.Settings"
SETTINGS_PATH = "/org/freedesktop/NetworkManager/Settings"
CONNECTION = "org.freedesktop.NetworkManager.Settings.Connection"


def forget(ssid: str) -> None:
    """Delete the saved profile whose connection id is `ssid`."""
    connection = _bus()
    paths = dbus.get_property(connection, NM, SETTINGS_PATH, SETTINGS, "Connections") or []
    for path in paths:
        try:
            settings = dbus.call(
                connection,
                NM,
                path,
                CONNECTION,
                "GetSettings",
                None,
                "(a{sa{sv}})",
            ).unpack()[0]
        except dbus.DBusError:
            continue
        identifier = settings.get("connection", {}).get("id")
        if identifier == ssid:
            dbus.call(connection, NM, path, CONNECTION, "Delete", None, ())
            return
    raise RuntimeError(f"There is no saved profile for {ssid!r}.")


def airplane_mode() -> bool | None:
    """Whether every radio is soft-blocked, or `None` when there are none."""
    import subprocess

    try:
        result = subprocess.run(
            ["rfkill", "list"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return None
    if not result.stdout.strip():
        return None
    return "Soft blocked: yes" in result.stdout


def set_airplane_mode(enabled: bool) -> None:
    import shutil
    import subprocess

    command = ["rfkill", "block" if enabled else "unblock", "all"]
    # rfkill is a root operation. pkexec asks polkit, so the prompt is the
    # session's own authentication agent rather than a silent refusal.
    if shutil.which("pkexec"):
        command.insert(0, "pkexec")
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "rfkill refused the change.")


def wifi_available() -> bool:
    """Whether NetworkManager is here and a Wi-Fi radio exists."""
    if not available():
        return False
    try:
        return bool(_wifi_device_paths())
    except dbus.DBusError:
        return False


def _modem_device_paths() -> list[str]:
    connection = _bus()
    paths: list[str] = []
    for path in _device_paths():
        try:
            kind = int(dbus.get_property(connection, NM, path, DEVICE, "DeviceType"))
        except dbus.DBusError:
            continue
        if kind == DEVICE_TYPE_MODEM:
            paths.append(path)
    return paths


def wwan_status() -> tuple[bool, bool]:
    """(modem present, mobile data enabled) from NetworkManager."""
    if not available():
        return False, False
    try:
        connection = _bus()
        if not _modem_device_paths():
            return False, False
        enabled = bool(
            dbus.get_property(connection, NM, NM_PATH, NM, "WwanEnabled")
        )
        return True, enabled
    except dbus.DBusError:
        return False, False


def set_wwan_enabled(enabled: bool) -> None:
    connection = _bus()
    dbus.set_property(connection, NM, NM_PATH, NM, "WwanEnabled", "b", enabled)


def wifi_status() -> tuple[bool, bool, str, int]:
    """(hardware present, radio enabled, active SSID, strength) in one read.

    The bar's status glyph needs the radio state and the connected network's
    strength, not the full access-point scan the quick menu lists. This asks
    only the properties that answer those four things so a live watcher can
    call it on every NetworkManager signal and on its idle heartbeat.
    """
    if not available():
        return False, False, "", 0
    try:
        connection = _bus()
        paths = _wifi_device_paths()
        if not paths:
            return False, False, "", 0
        enabled = bool(
            dbus.get_property(connection, NM, NM_PATH, NM, "WirelessEnabled")
        )
        if not enabled:
            return True, False, "", 0
        for device in paths:
            try:
                active_ap = dbus.get_property(
                    connection, NM, device, WIRELESS, "ActiveAccessPoint"
                )
            except dbus.DBusError:
                continue
            if not active_ap or active_ap == "/":
                continue
            try:
                ssid = ssid_text(
                    dbus.get_property(connection, NM, active_ap, ACCESS_POINT, "Ssid")
                )
                strength = int(
                    dbus.get_property(
                        connection, NM, active_ap, ACCESS_POINT, "Strength"
                    )
                )
            except dbus.DBusError:
                continue
            if ssid:
                return True, True, ssid, strength
        return True, True, "", 0
    except dbus.DBusError:
        return False, False, "", 0
