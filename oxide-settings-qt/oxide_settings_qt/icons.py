"""Material icon lookup for the Qt settings window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon

_BUNDLED = Path(__file__).with_name("material-icons")

ALIASES: dict[str, tuple[str, str]] = {
    "appearance": ("palette", "applications-graphics-symbolic"),
    "wifi": ("wifi", "network-wireless-symbolic"),
    "ethernet": ("lan", "network-wired-symbolic"),
    "network": ("lan", "network-wired-symbolic"),
    "bluetooth": ("bluetooth", "bluetooth-active-symbolic"),
    "display": ("monitor", "video-display-symbolic"),
    "sound": ("volume_up", "audio-volume-high-symbolic"),
    "microphone": ("mic", "audio-input-microphone-symbolic"),
    "headphones": ("headphones", "audio-headphones-symbolic"),
    "speaker": ("speaker", "audio-speakers-symbolic"),
    "laptop": ("laptop", "computer-symbolic"),
    "mouse": ("mouse", "input-mouse-symbolic"),
    "keyboard": ("keyboard", "input-keyboard-symbolic"),
    "users": ("group", "system-users-symbolic"),
    "power": ("bolt", "system-shutdown-symbolic"),
    "updates": ("update", "software-update-available-symbolic"),
    "date-time": ("schedule", "preferences-system-time-symbolic"),
    "printers": ("print", "printer-symbolic"),
    "drivers": ("developer_board", "video-display-symbolic"),
    "about": ("info", "help-about-symbolic"),
    "add": ("add", "list-add-symbolic"),
    "copy": ("content_copy", "edit-copy-symbolic"),
    "check": ("check_circle", "emblem-ok-symbolic"),
    "warning": ("warning", "dialog-warning-symbolic"),
    "error": ("error", "dialog-error-symbolic"),
    "info": ("info", "dialog-information-symbolic"),
    "computer": ("computer", "computer-symbolic"),
    "memory": ("memory", "memory-symbolic"),
    "cpu": ("developer_board", "cpu-symbolic"),
    "gpu": ("developer_board", "video-display-symbolic"),
    "kernel": ("terminal", "application-x-executable-symbolic"),
    "session": ("desktop_windows", "preferences-desktop-symbolic"),
    "avatar": ("account_circle", "avatar-default-symbolic"),
    "settings": ("settings", "preferences-system-symbolic"),
    # BlueZ reports these as device icons; map the common ones to Material.
    "audio-headphones": ("headset", "audio-headphones-symbolic"),
    "audio-headset": ("headset", "audio-headset-symbolic"),
    "audio-card": ("speaker", "audio-speakers-symbolic"),
    "audio-input-microphone": ("mic", "audio-input-microphone-symbolic"),
    "input-mouse": ("mouse", "input-mouse-symbolic"),
    "input-keyboard": ("keyboard", "input-keyboard-symbolic"),
    "phone": ("smartphone", "phone-symbolic"),
}


def _bundled_path(name: str | None) -> Path | None:
    alias = ALIASES.get(name or "")
    material = alias[0] if alias is not None else (name or "")
    if not material:
        return None
    for candidate in (
        f"{material}-symbolic.svg",
        f"{material.replace('_', '-')}-symbolic.svg",
    ):
        path = _BUNDLED / candidate
        if path.is_file():
            return path
    return None


def icon(name: str | None, size: int = 16) -> QIcon:
    path = _bundled_path(name)
    if path is None:
        # Device-reported icon names are not guaranteed to be in the bundled
        # set; a visible speaker beats a blank row.
        path = _bundled_path("speaker") or _bundled_path("info")
    return QIcon(str(path)) if path is not None else QIcon()
