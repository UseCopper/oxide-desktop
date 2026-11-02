"""What the machine is: host, OS, CPU, memory, GPUs and network interfaces.

This module reads files and nothing else, so it is the one piece of the
settings model that works with no session, no bus and no display — which is
also what makes it testable. A settings app that cannot say what the machine
is before the session bus is up is a settings app that cannot help when the
session is the thing that is broken.
"""

from __future__ import annotations

import os
import platform
import shlex
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# PCI vendor ids that identify a GPU. Anything else is reported with its number:
# a guess at a vendor is worse than a number somebody can look up.
GPU_VENDORS = {
    0x10DE: "NVIDIA",
    0x1002: "AMD",
    0x8086: "Intel",
    0x1AF4: "Red Hat (virtio)",
    0x15AD: "VMware",
    0x1B36: "Red Hat (QXL)",
}

# The kernel module that usually drives a card from this vendor.
GPU_MODULES = {
    "NVIDIA": "nvidia",
    "AMD": "amdgpu",
    "Intel": "i915",
}


@dataclass(frozen=True)
class Gpu:
    card: str
    vendor_id: int | None
    device_id: int | None
    vendor: str
    driver: str | None
    module: str | None
    # The name the card actually has, from `lspci`. Empty when pciutils is not
    # installed or the lookup failed, in which case the vendor and ids are the
    # honest fallback.
    name: str = ""

    @property
    def description(self) -> str:
        if self.name:
            return self.name
        if self.vendor_id is None or self.device_id is None:
            return self.vendor
        return f"{self.vendor} {self.vendor_id:04x}:{self.device_id:04x}"

    @property
    def display_name(self) -> str:
        """The name a person recognises, without PCI codenames.

        `lspci` gives some cards as `AD106 [GeForce RTX 4060 Ti]`, and others
        as a plain market name. The bracketed text is the product; the codename
        before it is not something anyone needs in a settings window. The
        vendor is put in front once, spelled the way the brand is.
        """
        name = self.name.strip()
        if not name:
            return self.description

        if "[" in name and "]" in name:
            product = name[name.index("[") + 1 : name.index("]")].strip()
        else:
            product = name
        if not product:
            return self.description

        vendor = {
            "NVIDIA": "Nvidia",
            "AMD": "AMD",
            "Intel": "Intel",
        }.get(self.vendor, self.vendor)
        if not vendor or vendor == "Unknown GPU":
            return product
        if product.lower().startswith(vendor.lower()):
            return product
        # The manufacturer name can be a longer form of the vendor, e.g.
        # "Intel Corporation"; do not add "Intel" in front of it again.
        if product.lower().startswith(self.vendor.lower()):
            return product
        return f"{vendor} {product}"


@dataclass(frozen=True)
class Interface:
    name: str
    state: str
    address: str
    wireless: bool


@dataclass(frozen=True)
class SystemInfo:
    hostname: str
    os_name: str
    os_version: str
    kernel: str
    desktop: str
    session_type: str
    cpu: str
    memory_total_kib: int
    gpus: tuple[Gpu, ...] = field(default_factory=tuple)
    interfaces: tuple[Interface, ...] = field(default_factory=tuple)

    @property
    def memory(self) -> str:
        if self.memory_total_kib <= 0:
            return "unknown"
        gib = self.memory_total_kib / (1024 * 1024)
        return f"{gib:.1f} GiB"


def parse_os_release(text: str) -> dict[str, str]:
    """Parse the shell-like file that `/etc/os-release` is.

    The values are quoted with either quote or none at all, and a distribution
    is free to put an escaped quote in one. Only the escapes that actually
    appear are handled; anything else keeps its backslash rather than losing
    characters.
    """
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw = line.split("=", 1)
        value = raw.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            quote = value[0]
            value = value[1:-1]
            value = value.replace("\\" + quote, quote).replace("\\\\", "\\")
        values[key.strip()] = value
    return values


def os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    try:
        return parse_os_release(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return {}


def cpu_model(cpuinfo: str) -> str:
    for line in cpuinfo.splitlines():
        if line.lower().startswith("model name"):
            return line.split(":", 1)[1].strip()
    # ARM machines have no "model name"; the hardware line is the one they
    # have instead, and it is better than an empty row. It has to be looked for
    # before "processor": on those machines that line comes first and its value
    # is the CPU number ("processor : 0"), not a model.
    for line in cpuinfo.splitlines():
        if line.lower().startswith("hardware"):
            return line.split(":", 1)[1].strip()
    for line in cpuinfo.splitlines():
        if line.lower().startswith("processor"):
            return line.split(":", 1)[1].strip()
    return platform.processor() or "unknown"


def memory_total(meminfo: str) -> int:
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return int(parts[1])
                except ValueError:
                    return 0
    return 0


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip(), 16)
    except (OSError, ValueError):
        return None


def _symlink_name(path: Path) -> str | None:
    try:
        return path.resolve().name
    except OSError:
        return None


def _uevent(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values


def parse_lspci_mm(text: str, vendor: str) -> str | None:
    """The card's market name from one `lspci -mm` line.

    Example: `01:00.0 "VGA compatible controller" "NVIDIA Corporation"
    "AD102 [GeForce RTX 4090]" -r a1`. The fourth field is the product; the
    vendor is already known and is put in front when the product does not
    repeat it.
    """
    for line in text.splitlines():
        try:
            fields = shlex.split(line)
        except ValueError:
            continue
        if len(fields) < 4:
            continue
        product = fields[3]
        manufacturer = fields[2]
        if not product:
            continue
        if vendor and product.lower().startswith(vendor.lower()):
            return product
        if vendor and manufacturer.startswith(vendor):
            return f"{vendor} {product}"
        return f"{manufacturer} {product}" if manufacturer else product
    return None


def pci_name(slot: str | None, vendor: str) -> str | None:
    """Ask `lspci` what a PCI slot is called, if it can be asked."""
    if not slot:
        return None
    try:
        result = subprocess.run(
            ["lspci", "-s", slot, "-mm"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_lspci_mm(result.stdout, vendor) if result.stdout else None


def gpus(root: Path = Path("/sys/class/drm")) -> tuple[Gpu, ...]:
    """Every DRM card, with the driver the kernel has bound to it.

    Only `cardN` is a display adapter; `cardN-CONNECTOR` entries are the ports
    on it and are not cards of their own.
    """
    cards: list[Gpu] = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return ()
    for entry in entries:
        if not entry.is_dir() or not entry.name.startswith("card"):
            continue
        if not entry.name[4:].isdigit():
            continue
        device = entry / "device"
        uevent = _uevent(device / "uevent")
        vendor_id = _read_int(device / "vendor")
        device_id = _read_int(device / "device")
        driver = uevent.get("DRIVER") or _symlink_name(device / "driver")
        module = _symlink_name(device / "driver" / "module") or driver
        vendor = GPU_VENDORS.get(vendor_id or -1, "Unknown GPU")
        cards.append(
            Gpu(
                card=entry.name,
                vendor_id=vendor_id,
                device_id=device_id,
                vendor=vendor,
                driver=driver,
                module=module,
                name=pci_name(uevent.get("PCI_SLOT_NAME"), vendor) or "",
            )
        )
    return tuple(cards)


def interfaces(root: Path = Path("/sys/class/net")) -> tuple[Interface, ...]:
    result: list[Interface] = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return ()
    for entry in entries:
        if not entry.is_dir():
            continue

        def read(name: str) -> str:
            try:
                return (entry / name).read_text(encoding="utf-8").strip()
            except OSError:
                return ""

        wireless = (entry / "wireless").exists() or (entry / "phy80211").exists()
        result.append(
            Interface(
                name=entry.name,
                state=read("operstate") or "unknown",
                address=read("address"),
                wireless=wireless,
            )
        )
    return tuple(result)


def has_wifi(root: Path = Path("/sys/class/net")) -> bool:
    """Whether this machine has a wireless interface.

    Read from sysfs, which is there whether or not NetworkManager is running:
    a settings app has to know which pages to offer before a session bus has
    answered anything.
    """
    try:
        entries = root.iterdir()
    except OSError:
        return False
    return any(
        (entry / "wireless").exists() or (entry / "phy80211").exists()
        for entry in entries
        if entry.is_dir()
    )


def has_bluetooth(root: Path = Path("/sys/class/bluetooth")) -> bool:
    """Whether this machine has a Bluetooth adapter (an `hci` device)."""
    try:
        entries = root.iterdir()
    except OSError:
        return False
    return any(entry.is_dir() and entry.name.startswith("hci") for entry in entries)


def session_type() -> str:
    explicit = os.environ.get("XDG_SESSION_TYPE", "")
    if explicit:
        return explicit
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def desktop() -> str:
    return os.environ.get("XDG_CURRENT_DESKTOP", "") or "unknown"


def system_info() -> SystemInfo:
    release = os_release()
    cpuinfo = ""
    meminfo = ""
    try:
        cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8")
    except OSError:
        pass
    try:
        meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        pass
    return SystemInfo(
        hostname=socket.gethostname(),
        os_name=release.get("PRETTY_NAME") or release.get("NAME") or "Linux",
        os_version=release.get("VERSION_ID", ""),
        kernel=platform.release(),
        desktop=desktop(),
        session_type=session_type(),
        cpu=cpu_model(cpuinfo),
        memory_total_kib=memory_total(meminfo),
        gpus=gpus(),
        interfaces=interfaces(),
    )
