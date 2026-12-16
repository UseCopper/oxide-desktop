"""The battery and the power mode.

A desktop has no battery and says so; a laptop has one and this reads it from
sysfs, which is the same source every other power app uses. The power mode is
`power-profiles-daemon`, whose three profiles are the ones the session and the
firmware understand.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import dbus

POWER_PROFILES = "net.hadess.PowerProfiles"
POWER_PROFILES_PATH = "/net/hadess/PowerProfiles"
POWER_PROFILES_INTERFACE = "net.hadess.PowerProfiles"

PROFILE_LABELS = {
    "power-saver": "Power Saver",
    "balanced": "Balanced",
    "performance": "Performance",
}

PROFILE_DESCRIPTIONS = {
    "power-saver": "Reduce performance to save power.",
    "balanced": "Balance performance and power use.",
    "performance": "Prefer performance over power use.",
}

BATTERY_ROOT = Path("/sys/class/power_supply")


@dataclass(frozen=True)
class Battery:
    percent: int
    state: str
    seconds_remaining: int | None

    @property
    def state_text(self) -> str:
        return {
            "Charging": "Charging",
            "Discharging": "Discharging",
            "Full": "Fully charged",
            "Not charging": "Not charging",
            "Unknown": "Unknown",
        }.get(self.state, self.state)


@dataclass(frozen=True)
class Profile:
    name: str
    label: str
    description: str


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _int(path: Path) -> int | None:
    value = _read(path)
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def battery() -> Battery | None:
    if not BATTERY_ROOT.is_dir():
        return None
    for device in sorted(BATTERY_ROOT.iterdir()):
        if _read(device / "type") != "Battery":
            continue
        percent = _int(device / "capacity")
        if percent is None:
            continue
        state = _read(device / "status") or "Unknown"

        # Prefer energy (µWh) and fall back to charge (µAh), each with its
        # matching rate. A battery exposes one pair or the other.
        remaining: int | None = None
        for now_name, full_name, rate_name in (
            ("energy_now", "energy_full", "power_now"),
            ("charge_now", "charge_full", "current_now"),
        ):
            now = _int(device / now_name)
            full = _int(device / full_name)
            rate = _int(device / rate_name)
            if now is None or full is None or rate is None or rate <= 0:
                continue
            if state == "Discharging":
                remaining = round(now / rate * 3600)
            elif state == "Charging" and full > now:
                remaining = round((full - now) / rate * 3600)
            break

        return Battery(percent=percent, state=state, seconds_remaining=remaining)
    return None


def profiles() -> tuple[list[Profile], str | None]:
    """The profiles the daemon offers, and the active one."""
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except (ImportError, ValueError):
        return [], None

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        reply = bus.call_sync(
            POWER_PROFILES,
            POWER_PROFILES_PATH,
            "org.freedesktop.DBus.Properties",
            "GetAll",
            GLib.Variant("(s)", (POWER_PROFILES_INTERFACE,)),
            GLib.VariantType("(a{sv})"),
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            -1,
            None,
        )
        values = reply.unpack()[0]
    except Exception:  # noqa: BLE001 - no daemon is a normal desktop
        return [], None

    active = values.get("ActiveProfile")
    entries = values.get("Profiles") or []
    found: list[Profile] = []
    for entry in entries:
        name = entry.get("Profile")
        if not name:
            continue
        found.append(
            Profile(
                name=name,
                label=PROFILE_LABELS.get(name, name.replace("-", " ").title()),
                description=PROFILE_DESCRIPTIONS.get(name, ""),
            )
        )
    return found, active


SCREENSAVER_NAME = "org.freedesktop.ScreenSaver"
SCREENSAVER_PATH = "/ScreenSaver"


def inhibit_idle(reason: str = "Stay awake") -> int | None:
    """Ask the session's screensaver to keep the screen and session awake.

    The returned cookie belongs to the caller's bus name; keep it until
    ``release_idle``. The compositor owns the interface, and without a session
    the call fails cleanly with ``None``.
    """
    try:
        reply = dbus.call(
            dbus.bus(system=False),
            SCREENSAVER_NAME,
            SCREENSAVER_PATH,
            SCREENSAVER_NAME,
            "Inhibit",
            "(ss)",
            ("Oxide Desktop", reason),
            "(u)",
            timeout=2000,
        )
        return int(reply.unpack()[0])
    except (dbus.DBusError, ValueError, TypeError):
        return None


def release_idle(cookie: int) -> None:
    """Release an idle inhibitor obtained with ``inhibit_idle``."""
    try:
        dbus.call(
            dbus.bus(system=False),
            SCREENSAVER_NAME,
            SCREENSAVER_PATH,
            SCREENSAVER_NAME,
            "UnInhibit",
            "(u)",
            (int(cookie),),
            None,
            timeout=2000,
        )
    except (dbus.DBusError, ValueError, TypeError):
        pass


def set_profile(name: str) -> None:
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except (ImportError, ValueError) as err:
        raise RuntimeError("Power profiles are not available.") from err

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        bus.call_sync(
            POWER_PROFILES,
            POWER_PROFILES_PATH,
            "org.freedesktop.DBus.Properties",
            "Set",
            GLib.Variant(
                "(ssv)",
                (
                    POWER_PROFILES_INTERFACE,
                    "ActiveProfile",
                    GLib.Variant("s", name),
                ),
            ),
            None,
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            -1,
            None,
        )
    except Exception as err:  # noqa: BLE001 - the daemon's error is the message
        raise RuntimeError(str(err)) from err

# The session's own idle settings. When a compositor is running it is the file's
# writer, so a change goes through it; without one the file is this app's to
# write, and the next session starts from it.

OXIDE = "org.oxide.Desktop"
OXIDE_PATH = "/org/oxide/Desktop"
OXIDE_INTERFACE = "org.oxide.Desktop"

KEYS = ("screensaver-minutes", "suspend-minutes")


def settings() -> dict[str, int]:
    """The idle timers as minutes, `0` meaning never."""
    from . import oxide

    values = oxide.read_settings()
    defaults = {"screensaver-minutes": 5, "suspend-minutes": 0}
    result = {}
    for key in KEYS:
        try:
            result[key] = max(0, min(24 * 60, int(values.get(key, defaults[key]))))
        except (TypeError, ValueError):
            result[key] = defaults[key]
    return result


def set_value(key: str, minutes: int) -> None:
    """Ask the session for a new idle timer, or write the file without one."""
    from . import dbus, oxide

    minutes = max(0, min(24 * 60, int(minutes)))
    value = str(minutes)
    try:
        connection = dbus.bus(system=False)
    except dbus.DBusError:
        oxide.write_setting(key, value)
        return
    if not dbus.has_owner(connection, OXIDE):
        oxide.write_setting(key, value)
        return
    try:
        dbus.call(
            connection,
            OXIDE,
            OXIDE_PATH,
            OXIDE_INTERFACE,
            "ChangePowerSetting",
            "(ss)",
            (key, value),
            "(b)",
        )
    except dbus.DBusError:
        # No session to carry it: the file is the next session's copy.
        oxide.write_setting(key, value)
