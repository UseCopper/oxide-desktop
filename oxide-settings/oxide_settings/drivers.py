"""What is driving the display adapters, and what a driver page can say about it.

Read-only on purpose. A real driver change is PackageKit's
(`org.freedesktop.PackageKit`), and firmware is fwupd's; calling a
distribution's package manager directly would be a different, worse interface
that only works on one distribution. The state shown here — which card, which
kernel module, which version, in-tree or not — is the part that has to be
right before offering to change anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import dbus, system

PACKAGEKIT = "org.freedesktop.PackageKit"


@dataclass(frozen=True)
class GpuDriver:
    gpu: system.Gpu
    loaded: bool
    version: str | None
    note: str


def loaded_modules(path: Path = Path("/proc/modules")) -> set[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return set()
    return {line.split(" ", 1)[0] for line in text.splitlines() if line}


def module_version(module: str, root: Path = Path("/sys/module")) -> str | None:
    try:
        return (root / module / "version").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def note_for(gpu: system.Gpu, module: str | None) -> str:
    vendor = gpu.vendor
    module = module or ""
    if vendor == "NVIDIA":
        if module == "nvidia":
            return "Proprietary NVIDIA kernel module, with the NVIDIA user-space driver."
        if module == "nvidia_drm" or module.startswith("nvidia"):
            return "NVIDIA kernel module loaded; the display driver follows it."
        if module == "nouveau":
            return "Open-source nouveau. The NVIDIA driver is the one for performance and newer features."
        return "No NVIDIA driver bound; install the NVIDIA driver or use nouveau."
    if vendor == "AMD":
        if module == "amdgpu":
            return "In-tree amdgpu, with Mesa in user space. This is the supported driver."
        if module == "radeon":
            return "Legacy radeon; amdgpu is the driver for supported cards."
        return "No AMD driver bound."
    if vendor == "Intel":
        if module in ("xe", "i915"):
            return f"In-tree {module}, with Mesa in user space. This is the supported driver."
        return "No Intel display driver bound."
    if vendor.startswith("Red Hat"):
        return "A virtual display; the driver is part of the hypervisor's device model."
    return "Unrecognised display adapter; no driver suggestion."


def report() -> list[GpuDriver]:
    loaded = loaded_modules()
    result: list[GpuDriver] = []
    for gpu in system.gpus():
        module = gpu.module or gpu.driver
        result.append(
            GpuDriver(
                gpu=gpu,
                loaded=bool(module and module in loaded),
                version=module_version(module) if module else None,
                note=note_for(gpu, module),
            )
        )
    return result


def packagekit_available() -> bool:
    connection = dbus.bus(system=True)
    return dbus.has_owner(connection, PACKAGEKIT) or dbus.activatable(connection, PACKAGEKIT)


# ---------------------------------------------------------------- PackageKit
#
# The package manager is the only thing that may install or remove a driver.
# Two transactions are used: one search, one install. Both are asynchronous on
# the caller's main loop — PackageKit reports results as signals on the
# transaction object — so the window never blocks on the package database.

PACKAGEKIT_PATH = "/org/freedesktop/PackageKit"
TRANSACTION = "org.freedesktop.PackageKit.Transaction"

# PkInfoEnum: the only member that means "this one is already here".
INFO_INSTALLED = 1

# PkTransactionFlagEnum: only trusted packages, and allow a downgrade because
# the versions menu offers older ones on purpose.
INSTALL_FLAGS = 1 | 8

# A GDBus connection only stays open while something holds it. The signal
# subscription is held by the connection, so the search callback is what would
# keep it alive — a cycle, and not one to rely on. The connection is kept here
# from subscribe to Finished.
_PENDING: dict[int, tuple] = {}


@dataclass(frozen=True)
class DriverPackage:
    name: str
    version: str
    arch: str
    repo: str
    installed: bool
    package_id: str
    summary: str


@dataclass(frozen=True)
class DriverUpdate:
    """A person-sized answer to “is there a driver update?”.

    The package names, architectures and repositories are implementation
    details; a settings page only needs the version in use, the version on
    offer, and the package ids that would install it.
    """

    installed_version: str | None
    target_version: str | None
    package_ids: tuple[str, ...]

    @property
    def available(self) -> bool:
        return bool(self.package_ids)


def display_version(version: str) -> str:
    """Drop a package epoch from a version: `3:610.57.04` is `610.57.04`."""
    epoch, separator, rest = version.partition(":")
    if separator and epoch.isdigit() and rest:
        return rest
    return version


def update_summary(packages: list[DriverPackage]) -> DriverUpdate:
    """The one update worth offering, or that the installed driver is current.

    Only package names that are actually installed are considered. Each one is
    taken to its newest available version, so a driver split over several
    packages moves as one set rather than offering a list.
    """
    installed = [package for package in packages if package.installed]
    if not installed:
        return DriverUpdate(None, None, ())

    installed_latest: dict[str, DriverPackage] = {}
    available_latest: dict[str, DriverPackage] = {}
    for package in packages:
        current = available_latest.get(package.name)
        if current is None or _version_key(package.version) > _version_key(current.version):
            available_latest[package.name] = package
        if package.installed:
            current = installed_latest.get(package.name)
            if current is None or _version_key(package.version) > _version_key(current.version):
                installed_latest[package.name] = package

    updates = [
        available_latest[name]
        for name, current in installed_latest.items()
        if name in available_latest
        and _version_key(available_latest[name].version) > _version_key(current.version)
    ]
    installed_version = max(installed, key=lambda package: _version_key(package.version))
    target = max(updates, key=lambda package: _version_key(package.version), default=None)
    return DriverUpdate(
        installed_version=display_version(installed_version.version),
        target_version=display_version(target.version) if target else None,
        package_ids=tuple(package.package_id for package in updates),
    )


def _gi():
    import gi

    gi.require_version("Gio", "2.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import Gio, GLib

    return Gio, GLib


def parse_package_id(package_id: str) -> tuple[str, str, str, str] | None:
    """`name;version;arch;repo` from a PackageKit package id."""
    parts = package_id.split(";")
    if len(parts) < 4 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1], parts[2], parts[3]


def package_patterns(vendor: str) -> list[str]:
    # SearchNames matches package names; the vendor's driver stack is named
    # after the vendor. AMD and Intel are both Mesa on the user-space side.
    return {
        "nvidia": ["nvidia"],
        "amd": ["mesa"],
        "intel": ["mesa"],
    }.get(vendor.strip().lower(), ["mesa"])


def _version_key(version: str):
    import re

    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r"(\d+)", version)
        if part
    )


# The packages that are a driver variant rather than one component of every
# variant. A package database has dozens of `nvidia-*` names; a versions menu
# that lists the CUDA libraries beside the driver is a menu nobody can use.
DRIVER_PACKAGES = {
    "nvidia": {
        "akmod-nvidia",
        "akmod-nvidia-open",
        "kmod-nvidia",
        "kmod-nvidia-open",
        "kmod-nvidia-latest-dkms",
        "kmod-nvidia-open-dkms",
        "nvidia-driver",
        "nvidia-open",
        "xorg-x11-drv-nvidia",
    },
    "amd": {"mesa-dri-drivers", "mesa-vulkan-drivers", "mesa-libgl", "mesa-vdpau-drivers"},
    "intel": {"mesa-dri-drivers", "mesa-vulkan-drivers", "mesa-libgl", "mesa-vdpau-drivers"},
}


def is_driver_package(vendor: str, name: str) -> bool:
    wanted = DRIVER_PACKAGES.get(vendor.strip().lower())
    return wanted is None or name.lower() in wanted


def _group(vendor: str, packages: list[DriverPackage]) -> list[DriverPackage]:
    """Installed first, then newest to oldest, grouped by package name."""
    names: dict[str, list[DriverPackage]] = {}
    for package in packages:
        if is_driver_package(vendor, package.name):
            names.setdefault(package.name, []).append(package)
    result: list[DriverPackage] = []
    # Names with an installed member come first: that is the variant in use,
    # and the others are the alternatives.
    ordered = sorted(
        names.items(),
        key=lambda item: (not any(package.installed for package in item[1]), item[0]),
    )
    for _name, members in ordered[:12]:
        members.sort(key=lambda package: (package.installed, _version_key(package.version)), reverse=True)
        result.extend(members[:10])
    return result


def search_driver_packages(vendor: str, done, failed) -> None:
    """Search the package manager for the vendor's driver variants.

    `done` is called with `DriverPackage` rows; `failed` with a `DBusError`.
    The search runs on the caller's main loop.
    """
    try:
        Gio, _GLib = _gi()
        connection = dbus.bus(system=True)
        path = dbus.call(
            connection,
            PACKAGEKIT,
            PACKAGEKIT_PATH,
            PACKAGEKIT,
            "CreateTransaction",
            None,
            (),
            "(o)",
        ).unpack()[0]
    except dbus.DBusError as err:
        failed(err)
        return

    packages: list[DriverPackage] = []
    error: str | None = None
    subscription = 0

    def on_signal(_connection, _sender, _path, _interface, signal, parameters, _user):
        nonlocal error
        if signal == "Package":
            info, package_id, summary = parameters.unpack()
            parsed = parse_package_id(package_id)
            if parsed is None:
                return
            name, version, arch, repo = parsed
            packages.append(
                DriverPackage(
                    name=name,
                    version=version,
                    arch=arch,
                    repo=repo,
                    installed=int(info) == INFO_INSTALLED,
                    package_id=package_id,
                    summary=summary,
                )
            )
        elif signal == "ErrorCode":
            _code, details = parameters.unpack()
            error = details
        elif signal == "Finished":
            _PENDING.pop(subscription, None)
            _connection.signal_unsubscribe(subscription)
            if error is not None and not packages:
                failed(dbus.DBusError(error))
            else:
                done(_group(vendor, packages))

    try:
        subscription = connection.signal_subscribe(
            PACKAGEKIT,
            TRANSACTION,
            None,
            path,
            None,
            Gio.DBusSignalFlags.NONE,
            on_signal,
            None,
        )
        _PENDING[subscription] = (connection, path)
        dbus.call(
            connection,
            PACKAGEKIT,
            path,
            TRANSACTION,
            "SearchNames",
            "(tas)",
            (0, package_patterns(vendor)),
            None,
            timeout=10000,
        )
    except dbus.DBusError as err:
        if subscription:
            _PENDING.pop(subscription, None)
            connection.signal_unsubscribe(subscription)
        failed(err)


def install_packages(package_ids, done, failed) -> None:
    """Install (or downgrade to) a set of packages as one transaction."""
    package_ids = list(package_ids)
    if not package_ids:
        done(True)
        return
    try:
        Gio, _GLib = _gi()
        connection = dbus.bus(system=True)
        path = dbus.call(
            connection,
            PACKAGEKIT,
            PACKAGEKIT_PATH,
            PACKAGEKIT,
            "CreateTransaction",
            None,
            (),
            "(o)",
        ).unpack()[0]
    except dbus.DBusError as err:
        failed(err)
        return

    error: str | None = None
    subscription = 0

    def on_signal(_connection, _sender, _path, _interface, signal, parameters, _user):
        nonlocal error
        if signal == "ErrorCode":
            _code, details = parameters.unpack()
            error = details
        elif signal == "Finished":
            code = int(parameters.unpack()[0])
            _PENDING.pop(subscription, None)
            _connection.signal_unsubscribe(subscription)
            if error is not None and code != 0:
                failed(dbus.DBusError(error))
            else:
                done(code == 0)

    try:
        subscription = connection.signal_subscribe(
            PACKAGEKIT,
            TRANSACTION,
            None,
            path,
            None,
            Gio.DBusSignalFlags.NONE,
            on_signal,
            None,
        )
        _PENDING[subscription] = (connection, path)
        dbus.call(
            connection,
            PACKAGEKIT,
            path,
            TRANSACTION,
            "InstallPackages",
            "(tas)",
            (INSTALL_FLAGS, package_ids),
            None,
        )
    except dbus.DBusError as err:
        if subscription:
            _PENDING.pop(subscription, None)
            connection.signal_unsubscribe(subscription)
        failed(err)


def install_package(package_id: str, done, failed) -> None:
    """Install one package. Kept for callers that do not have a set."""
    install_packages([package_id], done, failed)
