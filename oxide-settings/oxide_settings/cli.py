"""`oxide-settings`: the same model the GUI uses, on a command line."""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import json
import sys
import time
from typing import Any

from . import appearance, bluetooth, dbus, drivers, network, oxide, storage, system, users


def _dump(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return {field.name: _dump(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, tuple):
        return [_dump(item) for item in value]
    if isinstance(value, list):
        return [_dump(item) for item in value]
    return value


def _print(value: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(_dump(value), indent=2, ensure_ascii=False))
        return
    if isinstance(value, str):
        print(value)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            print(f"{key:<22} {item}")
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            print(item)
        return
    print(value)


def _table(rows: list[tuple[str, str]]) -> str:
    if not rows:
        return "  (nothing)"
    width = max(len(left) for left, _ in rows)
    return "\n".join(f"  {left:<{width}}  {right}" for left, right in rows)


def _info(args) -> None:
    info = system.system_info()
    if args.json:
        _print(
            {
                **dataclasses.asdict(info),
                "memory": info.memory,
            },
            True,
        )
        return
    _print(
        {
            "host": info.hostname,
            "os": info.os_name,
            "kernel": info.kernel,
            "desktop": info.desktop,
            "session": info.session_type,
            "cpu": info.cpu,
            "memory": info.memory,
        },
        False,
    )
    if info.gpus:
        print("\ngpus")
        print(_table([(gpu.card, f"{gpu.description}, driver {gpu.driver or 'none'}") for gpu in info.gpus]))
    if info.interfaces:
        print("\ninterfaces")
        print(
            _table(
                [
                    (interface.name, f"{interface.state}, {interface.address}{' (wireless)' if interface.wireless else ''}")
                    for interface in info.interfaces
                ]
            )
        )


def _gpus(args) -> None:
    info = system.system_info()
    rows = [
        {
            "card": gpu.card,
            "vendor": gpu.vendor,
            "pci": gpu.description,
            "driver": gpu.driver,
            "module": gpu.module,
        }
        for gpu in info.gpus
    ]
    if args.json:
        _print(rows, True)
        return
    print(
        _table(
            [
                (gpu.card, f"{gpu.description}, driver {gpu.driver or 'none'}")
                for gpu in info.gpus
            ]
        )
    )


def _network(args) -> None:
    if args.action == "devices":
        devices = network.devices()
        if args.json:
            _print(
                [
                    {
                        "device": device.name,
                        "kind": device.kind,
                        "state": device.state,
                        "connection": device.connection,
                    }
                    for device in devices
                ],
                True,
            )
            return
        print(
            _table(
                [
                    (
                        device.name,
                        f"{device.kind}, {device.state}"
                        + (f", {device.connection}" if device.connection else ""),
                    )
                    for device in devices
                ]
            )
        )
        return
    if args.action == "on":
        network.set_wifi_enabled(True)
        print("Wi-Fi on")
        return
    if args.action == "off":
        network.set_wifi_enabled(False)
        print("Wi-Fi off")
        return
    if args.action == "connect":
        password = args.password
        if password is None:
            # Open networks have no secret, and a prompt for one would be a
            # prompt for nothing. Ask only when the network says it wants one.
            target = next(
                (found for found in network.wifi_networks() if found.ssid == args.ssid),
                None,
            )
            if target is not None and target.needs_password:
                password = getpass.getpass("Password: ") or None
        network.connect_wifi(args.ssid, password)
        print(f"connecting to {args.ssid}")
        return
    networks = network.wifi_networks(do_scan=args.scan)
    if args.json:
        _print([dataclasses.asdict(found) for found in networks], True)
        return
    if not networks:
        print("  (no networks in range)")
        return
    print(
        _table(
            [
                (
                    found.ssid,
                    f"{found.strength:>3}%  {'secured' if found.secure else 'open'}"
                    f"{'  connected' if found.active else ''}",
                )
                for found in networks
            ]
        )
    )


def _bluetooth(args) -> None:
    if args.action in ("on", "off"):
        adapters = bluetooth.adapters()
        if not adapters:
            raise ValueError("no Bluetooth adapter")
        for adapter in adapters:
            bluetooth.set_powered(adapter.path, args.action == "on")
        print(f"Bluetooth {args.action}")
        return
    if args.action == "scan":
        adapters = [adapter for adapter in bluetooth.adapters() if adapter.powered]
        if not adapters:
            raise ValueError("Bluetooth is off, or there is no adapter")
        for adapter in adapters:
            bluetooth.start_discovery(adapter.path)
        try:
            time.sleep(max(1, args.seconds))
        finally:
            for adapter in adapters:
                try:
                    bluetooth.stop_discovery(adapter.path)
                except dbus.DBusError:
                    pass
        args.action = "list"
    if args.action == "pair":
        device = _find_bluetooth_device(args.address)
        bluetooth.pair(device.path)
        print(f"paired with {device.name}")
        return
    if args.action == "connect":
        device = _find_bluetooth_device(args.address)
        bluetooth.connect(device.path)
        print(f"connected to {device.name}")
        return
    if args.action == "disconnect":
        device = _find_bluetooth_device(args.address)
        bluetooth.disconnect(device.path)
        print(f"disconnected from {device.name}")
        return

    adapters = bluetooth.adapters()
    devices = bluetooth.devices()
    if args.json:
        _print(
            {
                "adapters": [dataclasses.asdict(adapter) for adapter in adapters],
                "devices": [dataclasses.asdict(device) for device in devices],
            },
            True,
        )
        return
    for adapter in adapters:
        print(
            f"  {adapter.name}  {adapter.address}  "
            f"{'on' if adapter.powered else 'off'}"
            f"{', discovering' if adapter.discovering else ''}"
        )
    print(_table([(device.name, f"{device.address}  {'connected' if device.connected else 'paired' if device.paired else 'nearby'}") for device in devices]))


def _find_bluetooth_device(address: str) -> bluetooth.BluetoothDevice:
    for device in bluetooth.devices():
        if device.address.lower() == address.lower() or device.name == address:
            return device
    raise ValueError(f"no Bluetooth device matching {address!r}")


def _users(args) -> None:
    if getattr(args, "action", "list") == "list":
        accounts = users.users()
        if args.json:
            _print([dataclasses.asdict(user) for user in accounts], True)
            return
        print(
            _table(
                [
                    (
                        account.display_name,
                        f"@{account.username} · {account.account_type}"
                        + (" · you" if account.current else ""),
                    )
                    for account in accounts
                ]
            )
        )
        return

    if getattr(args, "action", "list") == "create":
        if not args.username:
            raise ValueError("create needs a username")
        password = _ask_password(f"Password for {args.username}: ")
        users.create(args.username, args.full_name, args.admin, password)
        print(f"created {args.username}")
        return

    account = _find_user(args.username)
    if args.action == "delete":
        users.delete(account.path, args.remove_files)
        print(f"deleted {account.username}")
    elif args.action == "password":
        password = _ask_password(f"New password for {account.username}: ")
        users.set_password(account.path, password)
        print(f"changed the password for {account.username}")
    elif args.action == "rename":
        if not args.new_name:
            raise ValueError("rename needs --new-name")
        users.set_username(account.path, args.new_name)
        print(f"renamed {account.username} to {args.new_name}")


def _find_user(username: str | None) -> users.User:
    if not username:
        raise ValueError("a username is required")
    for account in users.users():
        if account.username == username:
            return account
    raise ValueError(f"no local account named {username!r}")


def _ask_password(prompt: str) -> str:
    first = getpass.getpass(prompt)
    second = getpass.getpass("Repeat: ")
    if first != second:
        raise ValueError("the passwords do not match")
    if not first:
        raise ValueError("the password cannot be empty")
    return first


def _drivers(args) -> None:
    report = drivers.report()
    if args.json:
        _print(
            [
                {
                    **dataclasses.asdict(item.gpu),
                    "loaded": item.loaded,
                    "version": item.version,
                    "note": item.note,
                }
                for item in report
            ],
            True,
        )
        return
    for item in report:
        print(f"  {item.gpu.card}  {item.gpu.description}")
        print(f"    module  {item.gpu.module or 'none'}{' (loaded)' if item.loaded else ''}")
        if item.version:
            print(f"    version {item.version}")
        print(f"    {item.note}")
    print(f"\n  PackageKit: {'available' if drivers.packagekit_available() else 'not available'}")
    print("  Installing or removing driver packages is not part of this prototype.")


def _storage(args) -> None:
    filesystems = storage.filesystems()
    if args.json:
        _print([dataclasses.asdict(item) for item in filesystems], True)
        return
    if not filesystems:
        print("  (no mounted storage)")
        return
    print(
        _table(
            [
                (
                    item.mountpoint,
                    f"{storage.format_size(item.used_bytes)} / "
                    f"{storage.format_size(item.total_bytes)}  {item.percent}%"
                    f"  {item.device} ({item.filesystem}"
                    f"{', read-only' if item.read_only else ''})",
                )
                for item in filesystems
            ]
        )
    )


def _appearance(args) -> None:
    changed = False
    if args.accent:
        appearance.set_accent(args.accent)
        changed = True
    if args.wallpaper:
        appearance.set_wallpaper(args.wallpaper, args.wallpaper_mode)
        changed = True
    current = appearance.current()
    if args.json:
        _print(dataclasses.asdict(current), True)
        return
    _print(
        {
            "theme": current.theme or "unknown",
            "icons": current.icon_theme or "unknown",
            "scheme": "dark" if current.dark else "light",
            "accent": f"{current.accent} ({current.accent_source})",
            "wallpaper": current.wallpaper or "unknown",
            "wallpaper mode": appearance.mode_name(current.mode),
            "live": "yes" if current.live else "no — oxide-desktop is not running",
        },
        False,
    )
    if changed:
        print("\n  The compositor applied it to the running session and wrote its own config.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="oxide-settings",
        description="Manage this machine and oxide-desktop. A prototype of the system side.",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("info", help="host, OS, CPU, memory, GPUs and interfaces")
    commands.add_parser("gpus", help="display adapters and their drivers")
    commands.add_parser("drivers", help="GPU driver state (read only)")
    commands.add_parser("storage", help="mounted filesystems and free space")
    users_parser = commands.add_parser("users", help="local user accounts")
    users_parser.add_argument(
        "action",
        choices=["list", "create", "delete", "password", "rename"],
        nargs="?",
        default="list",
    )
    users_parser.add_argument("username", nargs="?")
    users_parser.add_argument("--full-name", default="", help="full name for a new account")
    users_parser.add_argument(
        "--admin", action="store_true", help="make a new account an administrator"
    )
    users_parser.add_argument(
        "--remove-files",
        action="store_true",
        help="remove the home directory when deleting",
    )
    users_parser.add_argument("--new-name", help="new login name for rename")
    appearance_parser = commands.add_parser("appearance", help="theme, accent and wallpaper")
    appearance_parser.add_argument("--accent", metavar="#RRGGBB", help="change the running desktop's accent")
    appearance_parser.add_argument("--wallpaper", metavar="PATH", help="change the running desktop's wallpaper")
    appearance_parser.add_argument(
        "--wallpaper-mode",
        choices=[mode for mode, _name in appearance.MODES],
        default="fill",
        help="how the wallpaper is fitted",
    )

    network_parser = commands.add_parser("network", aliases=["wifi", "net"], help="Wi-Fi and wired networks")
    network_parser.add_argument(
        "action",
        choices=["list", "devices", "on", "off", "connect"],
        nargs="?",
        default="list",
    )
    network_parser.add_argument("ssid", nargs="?")
    network_parser.add_argument("--password")
    network_parser.add_argument("--scan", action="store_true", help="ask for a fresh scan first")

    bluetooth_parser = commands.add_parser("bluetooth", aliases=["bt"], help="Bluetooth adapters and devices")
    bluetooth_parser.add_argument(
        "action",
        choices=["list", "on", "off", "scan", "pair", "connect", "disconnect"],
        nargs="?",
        default="list",
    )
    bluetooth_parser.add_argument("address", nargs="?")
    bluetooth_parser.add_argument("--seconds", type=int, default=8, help="how long a scan runs")

    args = parser.parse_args(argv)
    if args.command in ("network", "wifi", "net") and args.action == "connect" and not args.ssid:
        parser.error("connect needs an SSID")

    try:
        if args.command == "info":
            _info(args)
        elif args.command == "gpus":
            _gpus(args)
        elif args.command == "drivers":
            _drivers(args)
        elif args.command == "storage":
            _storage(args)
        elif args.command == "users":
            _users(args)
        elif args.command == "appearance":
            _appearance(args)
        elif args.command in ("network", "wifi", "net"):
            _network(args)
        elif args.command in ("bluetooth", "bt"):
            _bluetooth(args)
        else:  # pragma: no cover - argparse catches this
            parser.error(f"unknown command {args.command}")
    except dbus.ServiceUnavailable as err:
        print(f"oxide-settings: {err}", file=sys.stderr)
        return 1
    except dbus.DBusError as err:
        print(f"oxide-settings: the service refused: {err}", file=sys.stderr)
        return 1
    except ValueError as err:
        print(f"oxide-settings: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        # A helper that could not do its job (for example hashing a password):
        # a managed message, not a traceback.
        print(f"oxide-settings: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
