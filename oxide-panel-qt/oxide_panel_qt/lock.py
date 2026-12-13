"""Starting the lock screen.

The lock screen is a sibling Qt application, like the panel itself: a separate
process, so a crash in one of the panel's menus cannot take the lock down with
it. This module only finds and starts it, and listens for the session's own
lock request (``loginctl lock-session``) so both ways of locking end in the
same place.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_child: subprocess.Popen | None = None
# QTimers watching a lock process: kept alive until they stop.
_watchers: set = set()


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def launcher() -> Path | None:
    """Where the lock screen launcher is, from the most specific answer down.

    1. ``OXIDE_LOCK_QT``, for running one from somewhere else.
    2. The checkout this panel was started from: ``oxide-lock-qt`` is its
       sibling.
    3. The installed location.
    4. ``oxide-lock-qt`` on ``PATH``.
    """
    override = os.environ.get("OXIDE_LOCK_QT")
    if override:
        path = Path(override)
        if _is_executable(path):
            return path
    checkout = Path(__file__).resolve().parents[2]
    candidate = checkout / "oxide-lock-qt" / "oxide-lock-qt"
    if _is_executable(candidate):
        return candidate
    installed = Path("/usr/local/libexec/oxide-desktop/oxide-lock-qt")
    if _is_executable(installed):
        return installed
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(directory) / "oxide-lock-qt"
        if _is_executable(candidate):
            return candidate
    return None


def running() -> bool:
    """Whether a lock screen started here is still up."""
    return _child is not None and _child.poll() is None


def start(on_exit=None, from_black: bool = False) -> bool:
    """Start the lock screen once. False if there is nothing to start.

    `on_exit` runs on the GUI thread with the process's exit code when the lock
    ends - the unlock - so the panel can come back in step with it. `from_black`
    skips the fade to black, for a restart while the compositor is already
    covering the session.
    """
    global _child
    if running():
        return True
    path = launcher()
    if path is None:
        return False
    command = [str(path)]
    if from_black:
        command.append("--from-black")
    try:
        _child = subprocess.Popen(command)
    except OSError:
        return False
    if on_exit is not None:
        _watch_exit(_child, on_exit)
    return True


def _watch_exit(child: subprocess.Popen, callback) -> None:
    from PySide6.QtCore import QTimer

    timer = QTimer()

    def check() -> None:
        code = child.poll()
        if code is None:
            return
        timer.stop()
        _watchers.discard(timer)
        callback(code)

    timer.timeout.connect(check)
    timer.start(200)
    _watchers.add(timer)


def _session_path(bus) -> str | None:
    """The logind object for this session, asked of logind itself."""
    from PySide6.QtDBus import QDBus, QDBusMessage

    session = os.environ.get("XDG_SESSION_ID", "")
    if not session:
        return None
    message = QDBusMessage.createMethodCall(
        "org.freedesktop.login1",
        "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager",
        "GetSession",
    )
    message.setArguments([session])
    reply = bus.call(message, QDBus.CallMode.AutoDetect, 1000)
    if reply.errorName():
        return None
    arguments = reply.arguments()
    return str(arguments[0]) if arguments else None


def watch_logind(callback) -> bool:
    """Call `callback` when the session is asked to lock. False if unwatched.

    ``loginctl lock-session`` does not call into the panel or the compositor:
    logind emits ``Lock`` on the session object and whoever handles locks is
    expected to be listening. This is that listener.
    """
    try:
        from PySide6.QtDBus import QDBusConnection
    except ImportError:  # pragma: no cover - Qt built without DBus
        return False
    bus = QDBusConnection.systemBus()
    if not bus.isConnected():
        return False
    path = _session_path(bus)
    if path is None:
        return False
    return bus.connect(
        "org.freedesktop.login1",
        path,
        "org.freedesktop.login1.Session",
        "Lock",
        callback,
    )
