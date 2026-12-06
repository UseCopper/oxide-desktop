"""The session's small sounds.

Not a sound theme and not a media player: six cues, one of which — the
notification chime — is deliberately slow, because a stack of notifications
arriving together must not become a stack of chimes. The player is whatever the
session has on PATH; the WAVs are the ones the old panel carried, written to
the runtime directory once so the player can open a file.

The battery and USB cues are the two things that happen without anybody asking:
UPower is polled every half minute, and a USB device appearing or leaving is
watched through udev. Both run off the UI thread.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent.parent / "assets" / "sounds"

# The names are the files in `assets/sounds`, spelling and case included. The
# port lower-cased them, and every cue then silently failed to find its WAV.
SOUNDS: dict[str, tuple[str, int]] = {
    "Bell": ("Bell.wav", 250),
    "Notify": ("Notify.wav", 2200),
    "BatteryLow": ("BatteryLow.wav", 0),
    "BatteryCritical": ("BatteryCritical.wav", 0),
    "HardwareInsert": ("HardwareInsert.wav", 600),
    "HardwareRemove": ("HardwareRemove.wav", 600),
}

_lock = threading.Lock()
_last: dict[str, float] = {}
_started = False
_player: list[str] | None = None


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_watch_battery, name="oxide-sound-power", daemon=True).start()
    threading.Thread(target=_watch_hardware, name="oxide-sound-hardware", daemon=True).start()


def play(name: str) -> None:
    entry = SOUNDS.get(name)
    if entry is None:
        return
    file_name, gap_ms = entry
    now = time.monotonic()
    with _lock:
        previous = _last.get(name, 0.0)
        if gap_ms and (now - previous) * 1000.0 < gap_ms:
            return
        _last[name] = now
    path = _stage(file_name)
    if path is None:
        return
    command = _player_command()
    if command is None:
        return
    try:
        child = subprocess.Popen(
            [*command, str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return
    threading.Thread(target=child.wait, daemon=True).start()


def _player_command() -> list[str] | None:
    global _player
    if _player is not None:
        return _player
    for candidate in ("pw-play", "paplay", "aplay"):
        found = shutil.which(candidate)
        if found:
            _player = [found, "-q"] if candidate == "aplay" else [found]
            return _player
    return None


def _stage(file_name: str) -> Path | None:
    """Put the cue where the player can open it, once."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    directory = (
        Path(base) / "oxide-sounds" if base else Path("/tmp") / f"oxide-sounds-{os.getpid()}"
    )
    target = directory / file_name
    if target.is_file():
        return target
    source = ASSETS / file_name
    if not source.is_file():
        return None
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_bytes(source.read_bytes())
        temporary.chmod(0o600)
        temporary.replace(target)
    except OSError:
        return None
    return target


# --------------------------------------------------------------------- battery


def _watch_battery() -> None:
    level = 0
    while True:
        time.sleep(30)
        try:
            found = _battery_level()
        except Exception:  # noqa: BLE001 - a missing UPower is not fatal
            found = None
        # No battery, or UPower went away for a moment: keep watching rather
        # than giving the cues up for the rest of the session.
        if found is None:
            continue
        if found > level:
            play("BatteryCritical" if found >= 2 else "BatteryLow")
        level = found


def _battery_level() -> int | None:
    """0 normal, 1 low, 2 critical — and only while discharging."""
    try:
        from gi.repository import Gio, GLib
    except Exception:  # noqa: BLE001 - no PyGObject, no UPower
        return None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        reply = bus.call_sync(
            "org.freedesktop.UPower",
            "/org/freedesktop/UPower/devices/DisplayDevice",
            "org.freedesktop.DBus.Properties",
            "GetAll",
            GLib.Variant("(s)", ("org.freedesktop.UPower.Device",)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        values = reply.unpack()[0]
    except Exception:  # noqa: BLE001 - a machine without UPower
        return None
    if not values:
        return None
    if not values.get("IsPresent", True):
        return None
    state = values.get("State", 0)
    if state not in (2, 3, 6):
        return None
    percentage = float(values.get("Percentage", 100.0))
    warning = int(values.get("WarningLevel", 0))
    if warning >= 4 or percentage <= 5.0:
        return 2
    if warning >= 3 or percentage <= 20.0:
        return 1
    return 0


# ------------------------------------------------------------------- hardware


def _watch_hardware() -> None:
    while True:
        try:
            process = subprocess.Popen(
                [
                    "udevadm",
                    "monitor",
                    "--subsystem-match=usb",
                    "--property",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except OSError:
            # No udevadm on this machine: wait like the battery watch does
            # rather than letting the thread die.
            time.sleep(30)
            continue
        try:
            action = ""
            devtype = ""
            assert process.stdout is not None
            for line in process.stdout:
                line = line.strip()
                if not line:
                    if devtype == "usb_device" and action in ("add", "remove"):
                        play("HardwareInsert" if action == "add" else "HardwareRemove")
                    action = ""
                    devtype = ""
                    continue
                key, _, value = line.partition("=")
                if key == "ACTION":
                    action = value
                elif key == "DEVTYPE":
                    devtype = value
        except Exception:  # noqa: BLE001 - the monitor ended; start another
            pass
        finally:
            try:
                process.terminate()
            except OSError:
                pass
        time.sleep(5)
