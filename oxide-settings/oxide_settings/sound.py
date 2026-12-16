"""Audio devices, through PipeWire's or PulseAudio's `pactl`.

The session's sound server already knows what the devices are and which one is
the default. This module only asks it and passes the answers on; it does not
keep a second copy of the state, because a copy is a thing that goes stale the
moment a headset is plugged in.

`pactl` speaks JSON for the list commands, which is why this is a few lines of
parsing rather than a screen of `grep`. The setting commands take a device
name and one value.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

# `pactl` calls the two directions sink and source. The settings app calls them
# output and input, and so does the rest of this module.
OUTPUT = "sink"
INPUT = "source"

# A device's volume is reported per channel. A settings row has one number, so
# the channels are averaged; a stereo pair at 100/50 reads 75.
FULL_SCALE = 65536


@dataclass(frozen=True)
class Device:
    name: str
    description: str
    is_default: bool
    muted: bool
    volume: int
    icon_name: str = ""
    bus: str = ""


@dataclass(frozen=True)
class Snapshot:
    outputs: list[Device]
    inputs: list[Device]
    default_output: str | None
    default_input: str | None


def _run(*args: str) -> str:
    try:
        result = subprocess.run(
            ["pactl", *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as err:
        raise RuntimeError("The sound server's control tool is not installed.") from err
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(message or "The sound server did not answer.")
    return result.stdout


def _volume_percent(volume: dict) -> int:
    values = [
        channel.get("value", 0)
        for channel in volume.values()
        if isinstance(channel, dict)
    ]
    if not values:
        return 0
    return round(sum(values) / len(values) * 100 / FULL_SCALE)


def _parse_devices(entries: list, default: str | None) -> list[Device]:
    devices: list[Device] = []
    for entry in entries:
        properties = entry.get("properties") or {}
        name = entry.get("name") or properties.get("node.name") or ""
        if not name:
            continue
        # A monitor is the recording side of an output, not a device a person
        # can choose. Listing it would double every speaker with a silent twin.
        if properties.get("device.class") == "monitor" or name.endswith(".monitor"):
            continue
        devices.append(
            Device(
                name=name,
                description=entry.get("description")
                or properties.get("device.description")
                or name,
                is_default=name == default,
                muted=bool(entry.get("mute", False)),
                volume=_volume_percent(entry.get("volume") or {}),
                icon_name=properties.get("device.icon_name", ""),
                bus=properties.get("device.bus", ""),
            )
        )
    return devices


def _devices(kind: str, default: str | None) -> list[Device]:
    raw = _run("--format=json", "list", f"{kind}s")
    try:
        entries = json.loads(raw)
    except json.JSONDecodeError as err:
        raise RuntimeError("The sound server returned something unreadable.") from err
    return _parse_devices(entries, default)


def output_status() -> tuple[bool, bool, int] | None:
    """The default output's (available, muted, volume), or None if no server.

    Just the two things the bar's volume glyph follows, without reading the
    input side or the device descriptions the quick menu lists. A running
    server with no outputs is still present: ``(True, False, 0)``.
    """
    try:
        default = _run("get-default-sink").strip() or None
        raw = _run("--format=json", "list", "sinks")
        entries = json.loads(raw)
    except (RuntimeError, json.JSONDecodeError):
        return None
    devices = _parse_devices(entries, default)
    chosen = next((device for device in devices if device.is_default), None)
    if chosen is None:
        return True, False, 0
    return True, chosen.muted, chosen.volume


def _default(kind: str) -> str | None:
    try:
        return _run(f"get-default-{kind}").strip() or None
    except RuntimeError:
        return None


def snapshot() -> Snapshot:
    default_output = _default(OUTPUT)
    default_input = _default(INPUT)
    return Snapshot(
        outputs=_devices(OUTPUT, default_output),
        inputs=_devices(INPUT, default_input),
        default_output=default_output,
        default_input=default_input,
    )


def set_volume(kind: str, name: str, percent: int) -> None:
    percent = max(0, min(150, int(percent)))
    _run(f"set-{kind}-volume", name, f"{percent}%")


def set_mute(kind: str, name: str, muted: bool) -> None:
    _run(f"set-{kind}-mute", name, "1" if muted else "0")


def set_output_muted(muted: bool) -> bool:
    """Mute or unmute the default output; False when there is no default."""
    default = _default(OUTPUT)
    if default is None:
        return False
    set_mute(OUTPUT, default, muted)
    return True


def set_input_muted(muted: bool) -> bool:
    """Mute or unmute the default microphone; False when there is no default."""
    default = _default(INPUT)
    if default is None:
        return False
    set_mute(INPUT, default, muted)
    return True


def set_default(kind: str, name: str) -> None:
    _run(f"set-default-{kind}", name)


def available() -> bool:
    """Whether a sound server is running to talk to."""
    import shutil

    if shutil.which("pactl") is None:
        return False
    try:
        _run("info")
    except RuntimeError:
        return False
    return True
