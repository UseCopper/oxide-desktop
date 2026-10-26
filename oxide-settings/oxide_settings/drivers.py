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
