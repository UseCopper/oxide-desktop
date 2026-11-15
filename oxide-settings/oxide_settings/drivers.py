"""What is driving the display adapters, and what a driver page can say about it.

Read-only on purpose. A real driver change is PackageKit's
(`org.freedesktop.PackageKit`), and firmware is fwupd's; calling a
distribution's package manager directly would be a different, worse interface
that only works on one distribution. The state shown here — which card, which
kernel module, which version, in-tree or not — is the part that has to be
right before offering to change anything.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path

from . import dbus, system

PACKAGEKIT = "org.freedesktop.PackageKit"

POLKIT = "org.freedesktop.PolicyKit1"
POLKIT_PATH = "/org/freedesktop/PolicyKit1/Authority"
POLKIT_INTERFACE = "org.freedesktop.PolicyKit1.Authority"
INSTALL_ACTION = "org.freedesktop.packagekit.package-install"
POLKIT_ALLOW_USER_INTERACTION = 1

# Authentication is a window the user has to read and answer. The privileged
# call runs on a worker so this process's main loop is free to show it.
AUTH_TIMEOUT = 60_000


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


# The update command itself belongs to the session shell. The settings app
# only asks the compositor to start it and watches the status; the panel shows
# the password popup and runs the privileged command beside it.

OXIDE = "org.oxide.Desktop"
OXIDE_PATH = "/org/oxide/Desktop"
OXIDE_INTERFACE = "org.oxide.Desktop"


def start_update(package_ids: list[str]) -> None:
    """Ask the panel to install the given PackageKit package IDs.

    The IDs are the available-update IDs from `GetUpdates`; the panel hands
    them to PackageKit, which installs exactly those versions.
    """
    reply = dbus.call(
        dbus.bus(system=False),
        OXIDE,
        OXIDE_PATH,
        OXIDE_INTERFACE,
        "StartUpdate",
        "(as)",
        (list(package_ids),),
        "(b)",
    )
    if not reply.unpack()[0]:
        raise RuntimeError("Oxide Desktop is already installing an update.")


def update_status() -> tuple[int, str, bool, bool]:
    reply = dbus.call(
        dbus.bus(system=False),
        OXIDE,
        OXIDE_PATH,
        OXIDE_INTERFACE,
        "GetUpdateStatus",
        None,
        (),
        "(usbb)",
    )
    percent, status, finished, ok = reply.unpack()
    return int(percent), str(status), bool(finished), bool(ok)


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

# No transaction flags. The bit positions of PkTransactionFlagEnum differ
# between PackageKit releases, so a fixed mask can mean "simulate" on one and
# "only trusted" on another. Zero installs normally.
INSTALL_FLAGS = 0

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
class UpdatePackage:
    """One package PackageKit says has a newer version available."""

    name: str
    version: str
    arch: str
    repo: str
    package_id: str
    summary: str
    info: int


# The sections general driver updates are filed under, in page order.
DRIVER_SECTIONS = (
    "Wi-Fi",
    "Bluetooth",
    "Firmware",
    "Chipset",
    "Input",
    "Other Drivers",
)


@dataclass(frozen=True)
class UpdateGroups:
    """The page's update sections.

    Every GPU gets a section of its own, whether or not it has an update.
    General drivers are grouped by the hardware they serve; everything else
    is a package update.
    """

    gpus: tuple[tuple[system.Gpu, tuple[UpdatePackage, ...]], ...]
    drivers: tuple[tuple[str, tuple[UpdatePackage, ...]], ...]
    packages: tuple[UpdatePackage, ...]

    @property
    def all_ids(self) -> tuple[str, ...]:
        seen: set[str] = set()
        result: list[str] = []
        for _gpu, items in self.gpus:
            for package in items:
                if package.package_id not in seen:
                    seen.add(package.package_id)
                    result.append(package.package_id)
        for _section, items in self.drivers:
            for package in items:
                if package.package_id not in seen:
                    seen.add(package.package_id)
                    result.append(package.package_id)
        for package in self.packages:
            if package.package_id not in seen:
                seen.add(package.package_id)
                result.append(package.package_id)
        return tuple(result)

    @property
    def count(self) -> int:
        return len(self.all_ids)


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


def is_gpu_update(vendor: str, name: str) -> bool:
    """Whether a package belongs to this GPU vendor's driver stack."""
    lower = name.strip().lower()
    vendor = vendor.strip().lower()
    if vendor == "nvidia":
        return lower.startswith(
            (
                "nvidia",
                "akmod-nvidia",
                "kmod-nvidia",
                "xorg-x11-drv-nvidia",
                "libnvidia",
            )
        )
    if vendor in ("amd", "intel"):
        if lower.startswith("mesa"):
            return True
        if lower.startswith(("vulkan-radeon", "vulkan-intel", "libvulkan-radeon")):
            return True
        if vendor == "amd":
            return lower.startswith(("xorg-x11-drv-amdgpu", "xf86-video-amdgpu"))
        return lower.startswith(("xorg-x11-drv-intel", "xf86-video-intel"))
    return False


def driver_category(package: UpdatePackage) -> str | None:
    """Which hardware section a general driver update belongs in.

    `None` means it is not a driver update and belongs with the packages.
    """
    text = f"{package.name} {package.summary}".lower()
    if any(
        word in text
        for word in ("bluez", "bluetooth", "btusb", "btintel", "btrtl", "btbcm")
    ):
        return "Bluetooth"
    if any(
        word in text
        for word in (
            "wifi",
            "wi-fi",
            "wireless",
            "iwlwifi",
            "iwl",
            "ath5k",
            "ath9k",
            "ath10k",
            "ath11k",
            "ath12k",
            "rtw",
            "rtl8",
            "realtek",
            "broadcom",
            "brcm",
        )
    ):
        return "Wi-Fi"
    if any(word in text for word in ("firmware", "ucode", "microcode")):
        return "Firmware"
    if any(
        word in text
        for word in ("chipset", "pci", "i2c", "platform", "mobo", "motherboard")
    ):
        return "Chipset"
    if any(
        word in text
        for word in ("libinput", "xorg-x11-drv", "xf86-input", "synaptics")
    ):
        return "Input"
    if "driver" in text:
        return "Other Drivers"
    return None


def group_updates(
    gpus: list[system.Gpu], packages: list[UpdatePackage]
) -> UpdateGroups:
    """Split PackageKit's update list into the page's sections.

    A package is assigned to a GPU section by vendor. The same package can be
    listed under two cards of the same vendor (Mesa for two AMD cards, for
    instance), but `all_ids` still installs it once.
    """
    unique: dict[str, UpdatePackage] = {}
    for package in packages:
        unique[package.package_id] = package
    remaining = list(unique.values())

    gpu_sections: list[tuple[system.Gpu, tuple[UpdatePackage, ...]]] = []
    gpu_ids: set[str] = set()
    for gpu in gpus:
        matched = [p for p in remaining if is_gpu_update(gpu.vendor, p.name)]
        matched.sort(key=lambda p: (p.name, _version_key(p.version)))
        gpu_ids.update(p.package_id for p in matched)
        gpu_sections.append((gpu, tuple(matched)))

    remaining = [p for p in remaining if p.package_id not in gpu_ids]

    by_section: dict[str, list[UpdatePackage]] = {}
    package_updates: list[UpdatePackage] = []
    for package in remaining:
        section = driver_category(package)
        if section is None:
            package_updates.append(package)
        else:
            by_section.setdefault(section, []).append(package)

    driver_sections = tuple(
        (section, tuple(sorted(by_section[section], key=lambda p: (p.name, p.version))))
        for section in DRIVER_SECTIONS
        if section in by_section
    )
    package_updates.sort(key=lambda p: (p.name, p.version))
    return UpdateGroups(
        gpus=tuple(gpu_sections),
        drivers=driver_sections,
        packages=tuple(package_updates),
    )


def available_updates(done, failed) -> None:
    """Collect every available update from PackageKit in one transaction.

    `done` receives `UpdatePackage` rows, `failed` a `DBusError`. Like the
    search helper, the transaction reports its results on the caller's main
    loop.
    """
    try:
        Gio, GLib = _gi()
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

    packages: list[UpdatePackage] = []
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
                UpdatePackage(
                    name=name,
                    version=version,
                    arch=arch,
                    repo=repo,
                    package_id=package_id,
                    summary=summary,
                    info=int(info),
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
                done(packages)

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
    except Exception as err:  # noqa: BLE001 - reported to the page
        failed(err)
        return

    def started(_connection, result, _user_data=None):
        try:
            _connection.call_finish(result)
        except GLib.Error as err:
            _PENDING.pop(subscription, None)
            connection.signal_unsubscribe(subscription)
            failed(dbus.DBusError(err.message))

    # The call is asynchronous, like the signals: completing it on the main
    # loop would freeze the window while PackageKit resolved the updates.
    connection.call(
        PACKAGEKIT,
        path,
        TRANSACTION,
        "GetUpdates",
        GLib.Variant("(t)", (0,)),
        None,
        Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
        10000,
        None,
        started,
        None,
    )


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


def _exit_message(code: int) -> str:
    return {
        2: "The package manager reported a failure.",
        3: "The update was cancelled.",
        4: "A signing key is required.",
        5: "A license must be accepted.",
        6: "The transaction was killed.",
        7: "A media change is required.",
        8: "Untrusted packages are not allowed.",
        11: "There was nothing to do.",
        12: "The packages are already installed.",
        13: "The update was not authorized.",
    }.get(code, f"The transaction exited with code {code}.")


def _process_start_time(pid: int) -> int | None:
    try:
        data = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    try:
        fields = data[data.rindex(")") + 2 :].split()
        return int(fields[19])
    except (ValueError, IndexError):
        return None


def authorize_install() -> None:
    """Ask polkit for interactive authorization to install packages.

    This is the call that draws the authentication dialog. It runs away from
    the UI thread because the dialog belongs to this same process and has to
    stay responsive while the authority waits for an answer.
    """
    try:
        _Gio, GLib = _gi()
        connection = dbus.bus(system=True)
    except dbus.DBusError:
        return

    pid = os.getpid()
    subject = (
        "unix-process",
        {
            "pid": GLib.Variant("u", pid),
            "start-time": GLib.Variant("t", _process_start_time(pid) or 0),
        },
    )
    try:
        reply = dbus.call(
            connection,
            POLKIT,
            POLKIT_PATH,
            POLKIT_INTERFACE,
            "CheckAuthorization",
            "((sa{sv})sa{ss}us)",
            (
                subject,
                INSTALL_ACTION,
                {},
                POLKIT_ALLOW_USER_INTERACTION,
                "",
            ),
            "((bba{ss}))",
            timeout=AUTH_TIMEOUT,
        )
    except dbus.ServiceUnavailable:
        return
    except dbus.DBusError:
        # Unknown action or an authority that cannot answer: PackageKit still
        # makes its own check when the transaction starts.
        return
    authorized, _challenge, _details = reply.unpack()[0]
    if not authorized:
        raise dbus.DBusError("Authentication was cancelled or denied.")


def install_packages(package_ids, done, failed, progress=None) -> None:
    """Install (or downgrade to) a set of packages as one transaction."""
    package_ids = list(package_ids)
    if not package_ids:
        done(True)
        return
    try:
        Gio, GLib = _gi()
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
    percentages: dict[str, int] = {}
    subscription = 0

    def on_signal(_connection, _sender, _path, _interface, signal, parameters, _user):
        nonlocal error
        if signal == "ErrorCode":
            _code, details = parameters.unpack()
            error = details
        elif signal == "ItemProgress" and progress is not None:
            package_id, _status, percentage = parameters.unpack()
            percentages[package_id] = int(percentage)
            overall = sum(percentages.values()) / max(1, len(package_ids))
            progress(int(overall))
        elif signal == "Finished":
            code = int(parameters.unpack()[0])
            _PENDING.pop(subscription, None)
            _connection.signal_unsubscribe(subscription)
            if progress is not None:
                progress(100)
            if code == 1 and error is None:
                done(True)
            elif error is not None:
                failed(dbus.DBusError(error))
            else:
                failed(dbus.DBusError(_exit_message(code)))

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
    except Exception as err:  # noqa: BLE001 - reported to the page
        failed(err)
        return

    def call_install() -> None:
        # This is the privileged call. PackageKit asks polkit for permission
        # while the method is in flight; running it here leaves the main loop
        # free to show the authentication dialog, exactly as the user pages do.
        # Use a connection of its own: a synchronous call on the main
        # connection can hold its lock while polkit waits, freezing the UI.
        try:
            worker_connection = dbus.bus(system=True)
            dbus.call(
                worker_connection,
                PACKAGEKIT,
                path,
                TRANSACTION,
                "InstallPackages",
                "(tas)",
                (INSTALL_FLAGS, package_ids),
                None,
                timeout=AUTH_TIMEOUT,
            )
        except dbus.DBusError as err:

            def report() -> bool:
                _PENDING.pop(subscription, None)
                connection.signal_unsubscribe(subscription)
                failed(err)
                return False

            GLib.idle_add(report)

    threading.Thread(target=call_install, daemon=True).start()


def install_package(package_id: str, done, failed) -> None:
    """Install one package. Kept for callers that do not have a set."""
    install_packages([package_id], done, failed)
