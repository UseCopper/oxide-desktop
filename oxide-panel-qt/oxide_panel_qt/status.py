"""The bar's live status: its glyphs follow the machine all the time.

The quick menu refreshes everything it shows while it is open, but the bar is
visible every second of the session. Before this, its Wi-Fi, volume and
battery glyphs were set only when the quick menu opened — so changing the
volume with a media key or roaming to another network left stale icons until
someone clicked the status strip.

This module keeps a light watcher running for the life of the panel:

- NetworkManager and UPower D-Bus signals wake a debounced refresh on the
  system bus (the panel already pumps the GLib context).
- ``pactl subscribe`` wakes the same refresh when the sound server changes a
  sink, mute or volume.
- A slow heartbeat catches everything without a signal — sysfs batteries,
  a restarted daemon, a missing helper — and is the only wakeup when the
  daemons have no events to send.

The collector reads only what the bar draws (four Wi-Fi properties, two pactl
commands, one sysfs read), never the full ``_collect_state`` the open menu
uses, and runs off the GUI thread through the panel's async runner.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from . import tasks

REFRESH_INTERVAL_MS = 5000
DEBOUNCE_MS = 140


def _safe(call, default=None):
    try:
        return call()
    except Exception:  # noqa: BLE001 - a missing daemon is a state, not a crash
        return default


def _wifi_icon(enabled: bool, active: str, strength: int) -> str:
    """The glyph for the radio's current state, used on the bar and the tile."""
    if not enabled or not active:
        return "wifi-off.svg"
    if strength >= 67:
        return "wifi.svg"
    if strength >= 34:
        return "wifi-2.svg"
    return "wifi-1.svg"


def _volume_icon(muted: bool, percent: int) -> str:
    """The glyph for the output's level, used on the bar."""
    if muted or percent <= 0:
        return "volume-off.svg"
    if percent < 34:
        return "volume-1.svg"
    if percent < 67:
        return "volume-2.svg"
    return "volume.svg"


def build_bar_status(
    wifi: tuple[bool, bool, str, int],
    output: tuple[bool, bool, int] | None,
    battery_present: bool,
) -> dict:
    """Turn the three cheap reads into the bar's status flags and glyph names."""
    wifi_available, wifi_enabled, active, strength = wifi
    sound_available = output is not None
    muted, volume = (output[1], output[2]) if output is not None else (False, 0)
    return {
        "wifi_available": bool(wifi_available),
        "wifi_enabled": bool(wifi_enabled),
        "wifi_active": active,
        "wifi_strength": int(strength),
        "wifi_icon": _wifi_icon(
            bool(wifi_enabled), active if wifi_enabled else "", int(strength)
        ),
        "sound_available": sound_available,
        "volume_icon": _volume_icon(muted, volume)
        if sound_available
        else "volume.svg",
        "battery_present": bool(battery_present),
    }


def collect_bar_status() -> dict:
    """Every read the bar glyphs need; runs off the GUI thread."""
    from oxide_settings import network, power, sound

    wifi = _safe(network.wifi_status, None)
    if not isinstance(wifi, tuple) or len(wifi) != 4:
        wifi = (False, False, "", 0)
    output = _safe(sound.output_status, None)
    if not isinstance(output, tuple) or len(output) != 3:
        output = None
    battery = _safe(power.battery)
    return build_bar_status(wifi, output, battery is not None)


class _Wake(QObject):
    """Carries a watcher thread's nudge onto the GUI thread."""

    fired = Signal()


class StatusMonitor(QObject):
    """Keep the bar's glyphs in step with the machine."""

    def __init__(
        self,
        panel,
        *,
        interval_ms: int = REFRESH_INTERVAL_MS,
        debounce_ms: int = DEBOUNCE_MS,
        watch_events: bool = True,
        collector=collect_bar_status,
        runner=tasks.run_async,
    ) -> None:
        super().__init__(panel if isinstance(panel, QObject) else None)
        self.panel = panel
        self._collector = collector
        self._runner = runner
        self._watch_events = watch_events
        self._busy = False
        self._pending = False
        self._stopped = False
        self._serial = 0
        self._subscriptions: list[tuple[object, int]] = []
        self._wake = _Wake(self)
        self._wake.fired.connect(self._debounced)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(debounce_ms)
        self._debounce.timeout.connect(self._refresh_now)
        self._heartbeat = QTimer(self)
        self._heartbeat.setInterval(interval_ms)
        self._heartbeat.timeout.connect(self.refresh)

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        self._heartbeat.start()
        if self._watch_events:
            self._install_bus_watchers()
            self._start_sound_watcher()
        # The first frame should show the truth as soon as the worker answers.
        self.refresh()

    def stop(self) -> None:
        self._stopped = True
        self._heartbeat.stop()
        self._debounce.stop()
        for connection, subscription in self._subscriptions:
            try:
                connection.signal_unsubscribe(subscription)
            except Exception:  # noqa: BLE001 - the bus may have gone already
                pass
        self._subscriptions = []
        self._wake.blockSignals(True)

    # --------------------------------------------------------------- refresh

    def _debounced(self) -> None:
        if not self._stopped:
            self._debounce.start()

    def _refresh_now(self) -> None:
        if self._stopped:
            return
        if self._busy:
            # A burst during a read: remember to read once more when it lands.
            self._pending = True
            return
        self._busy = True
        self._serial += 1
        serial = self._serial
        self._runner(
            self._collector,
            done=lambda state: self._got(serial, state),
            failed=lambda _error: self._failed(serial),
        )

    def refresh(self) -> None:
        """The heartbeat and callers ask for a read through the same guard."""
        self._refresh_now()

    def _got(self, serial: int, state) -> None:
        if serial != self._serial:
            return
        self._busy = False
        if state is not None:
            self._apply(state)
        if self._pending and not self._stopped:
            self._pending = False
            self._debounced()

    def _failed(self, serial: int) -> None:
        if serial != self._serial:
            return
        self._busy = False
        if self._pending and not self._stopped:
            self._pending = False
            self._debounced()

    def _apply(self, state: dict) -> None:
        bar = getattr(self.panel, "bar", None)
        if bar is not None:
            apply_status = getattr(bar, "apply_status", None)
            if apply_status is not None:
                apply_status(state)
        # A signal also means something in the quick menu's closed cache may
        # have changed (volume, radio, network): refresh it while hidden.
        quick = getattr(self.panel, "quick", None)
        if quick is not None:
            warm = getattr(quick, "warm_cache", None)
            if warm is not None:
                warm()

    # ------------------------------------------------------------- watchers

    def _wake_on_gui(self) -> None:
        try:
            self._wake.fired.emit()
        except RuntimeError:
            # The monitor was torn down while a watcher was still ending.
            pass

    def _install_bus_watchers(self) -> None:
        """Follow NetworkManager and UPower signals on the system bus."""
        try:
            import gi

            gi.require_version("Gio", "2.0")
            gi.require_version("GLib", "2.0")
            from gi.repository import Gio
        except (ImportError, ValueError):
            return
        try:
            connection = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except Exception:  # noqa: BLE001 - no system bus: heartbeat still runs
            return
        self._bus_connection = connection

        def changed(*_args) -> None:
            self._wake_on_gui()

        for sender in (
            "org.freedesktop.NetworkManager",
            "org.freedesktop.UPower",
        ):
            try:
                subscription = connection.signal_subscribe(
                    sender,
                    None,
                    None,
                    None,
                    None,
                    Gio.DBusSignalFlags.NONE,
                    changed,
                    None,
                )
            except Exception:  # noqa: BLE001 - keep the other watchers alive
                continue
            self._subscriptions.append((connection, subscription))

    def _start_sound_watcher(self) -> None:
        if shutil.which("pactl") is None:
            return

        def watch() -> None:
            while not self._stopped:
                try:
                    process = subprocess.Popen(
                        ["pactl", "subscribe"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                    )
                except OSError:
                    time.sleep(15)
                    continue
                try:
                    assert process.stdout is not None
                    for line in process.stdout:
                        if self._stopped:
                            break
                        if line.strip():
                            self._wake_on_gui()
                except Exception:  # noqa: BLE001 - monitor ended; start another
                    pass
                finally:
                    try:
                        process.terminate()
                    except OSError:
                        pass
                if not self._stopped:
                    time.sleep(2)

        threading.Thread(
            target=watch, name="oxide-panel-sound-watch", daemon=True
        ).start()
