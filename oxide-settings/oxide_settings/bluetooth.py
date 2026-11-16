"""BlueZ: adapters and the things paired or in range of them."""

from __future__ import annotations

from dataclasses import dataclass

from . import dbus

BLUEZ = "org.bluez"
ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"


@dataclass(frozen=True)
class Adapter:
    path: str
    address: str
    name: str
    powered: bool
    discovering: bool


@dataclass(frozen=True)
class BluetoothDevice:
    path: str
    address: str
    name: str
    paired: bool
    connected: bool
    trusted: bool
    icon: str
    adapter: str


def _bus():
    return dbus.bus(system=True)


def available() -> bool:
    """Whether BlueZ is actually running.

    A name that is only activatable is not enough: on a machine without a
    Bluetooth controller the activation fails, and a page whose every answer
    is an error notice is a page that should not be there.
    """
    connection = _bus()
    return dbus.has_owner(connection, BLUEZ)


def _objects() -> dict:
    return dbus.managed_objects(_bus(), BLUEZ)


def adapters() -> list[Adapter]:
    result: list[Adapter] = []
    for path, interfaces in _objects().items():
        properties = interfaces.get(ADAPTER)
        if properties is None:
            continue
        result.append(
            Adapter(
                path=path,
                address=str(properties.get("Address", "")),
                name=str(properties.get("Alias") or properties.get("Name") or properties.get("Address", "")),
                powered=bool(properties.get("Powered", False)),
                discovering=bool(properties.get("Discovering", False)),
            )
        )
    return sorted(result, key=lambda adapter: adapter.address)


def devices() -> list[BluetoothDevice]:
    result: list[BluetoothDevice] = []
    for path, interfaces in _objects().items():
        properties = interfaces.get(DEVICE)
        if properties is None:
            continue
        result.append(
            BluetoothDevice(
                path=path,
                address=str(properties.get("Address", "")),
                name=str(properties.get("Alias") or properties.get("Name") or properties.get("Address", "")),
                paired=bool(properties.get("Paired", False)),
                connected=bool(properties.get("Connected", False)),
                trusted=bool(properties.get("Trusted", False)),
                icon=str(properties.get("Icon", "")),
                adapter=str(properties.get("Adapter", "")),
            )
        )
    # Connected first, then paired, then the rest; that is the order someone
    # opens this page in.
    return sorted(
        result,
        key=lambda device: (not device.connected, not device.paired, device.name.casefold()),
    )


def set_powered(adapter: str, powered: bool) -> None:
    dbus.set_property(_bus(), BLUEZ, adapter, ADAPTER, "Powered", "b", powered)


def start_discovery(adapter: str) -> None:
    dbus.call(_bus(), BLUEZ, adapter, ADAPTER, "StartDiscovery", None, (), timeout=5000)


def stop_discovery(adapter: str) -> None:
    dbus.call(_bus(), BLUEZ, adapter, ADAPTER, "StopDiscovery", None, (), timeout=5000)


def pair(device: str) -> None:
    dbus.call(_bus(), BLUEZ, device, DEVICE, "Pair", None, (), timeout=60000)


def connect(device: str) -> None:
    dbus.call(_bus(), BLUEZ, device, DEVICE, "Connect", None, (), timeout=30000)


def disconnect(device: str) -> None:
    dbus.call(_bus(), BLUEZ, device, DEVICE, "Disconnect", None, (), timeout=10000)


def remove(adapter: str, device: str) -> None:
    """Forget a paired device; it is gone until it is paired again."""
    dbus.call(
        _bus(),
        BLUEZ,
        adapter,
        ADAPTER,
        "RemoveDevice",
        "(o)",
        (device,),
        timeout=10000,
    )
