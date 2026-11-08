from __future__ import annotations

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio

from PySide6.QtWidgets import QButtonGroup, QRadioButton

from oxide_settings import power

from .. import widgets
from ..tasks import run_async
from .base import Page

POWER = "org.gnome.settings-daemon.plugins.power"
SESSION = "org.gnome.desktop.session"

DELAYS = [
    ("1 minute", 60),
    ("2 minutes", 120),
    ("5 minutes", 300),
    ("10 minutes", 600),
    ("15 minutes", 900),
    ("30 minutes", 1800),
]
POWER_BUTTONS = [
    ("Suspend", "suspend"),
    ("Power Off", "poweroff"),
    ("Nothing", "nothing"),
]


def _settings(schema: str) -> Gio.Settings | None:
    try:
        return Gio.Settings.new(schema)
    except Exception:  # noqa: BLE001 - a desktop without the schema
        return None


def _time_text(seconds: int | None) -> str:
    if seconds is None or seconds <= 0:
        return ""
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


class PowerPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Power",
            "power",
            keywords=("power", "battery", "suspend", "sleep", "performance"),
        )
        self.power = _settings(POWER)
        self.session = _settings(SESSION)
        self._loading = False

        self.battery_group = widgets.Group("Battery")
        self.add(self.battery_group)
        self.profile_group = widgets.Group("Power Mode")
        self.add(self.profile_group)
        self.general_group = widgets.Group("General")
        self.add(self.general_group)
        self.saving_group = widgets.Group("Power Saving")
        self.add(self.saving_group)
        self.notice = widgets.Notice(
            "Automatic suspend",
            "Disabling automatic suspend will result in higher power consumption. "
            "It is recommended to keep it enabled.",
            "info",
        )
        self.add(self.notice)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(self._snapshot, self._loaded, self.show_error)

    @staticmethod
    def _snapshot():
        profiles, active = power.profiles()
        return power.battery(), profiles, active

    def _loaded(self, result) -> None:
        battery, profiles, active = result
        self._loading = True
        try:
            self._render_battery(battery)
            self._render_profiles(profiles, active)
            self._render_general()
            self._render_saving()
        finally:
            self._loading = False

    def _render_battery(self, battery: power.Battery | None) -> None:
        self.battery_group.clear()
        self.battery_group.setVisible(battery is not None)
        if battery is None:
            return
        details = [f"{battery.percent}%", battery.state_text]
        remaining = _time_text(battery.seconds_remaining)
        if remaining:
            details.append(remaining)
        self.battery_group.add(widgets.Row("Battery", " · ".join(details), "power"))

    def _render_profiles(self, profiles, active) -> None:
        self.profile_group.clear()
        self.profile_group.setVisible(bool(profiles))
        if not profiles:
            return
        group = QButtonGroup(self.profile_group)
        group.setExclusive(True)
        for profile in profiles:
            row = widgets.Row(profile.label, profile.description)
            radio = QRadioButton()
            radio.setChecked(profile.name == active)
            group.addButton(radio)
            radio.toggled.connect(
                lambda checked, name=profile.name: self._profile_toggled(checked, name)
            )
            row.add_prefix(radio)
            row.set_action(lambda radio=radio: radio.setChecked(True))
            self.profile_group.add(row)

    def _render_general(self) -> None:
        self.general_group.clear()
        self.general_group.setVisible(self.power is not None)
        if self.power is None:
            return
        row = widgets.DropdownRow(
            "Power Button Behavior",
            "What pressing the power button does.",
            "power",
        )
        row.set_items(POWER_BUTTONS)
        current = self.power.get_string("power-button-action")
        row.set_current_data(current)
        row.connect_changed(
            lambda value: self._set_string("power-button-action", value)
        )
        self.general_group.add(row)

    def _render_saving(self) -> None:
        self.saving_group.clear()
        if self.session is None and self.power is None:
            self.saving_group.setVisible(False)
            self.notice.setVisible(False)
            return
        self.saving_group.setVisible(True)
        self.notice.setVisible(True)

        if self.session is not None:
            blank = widgets.SwitchRow(
                "Automatic Screen Blank",
                "Turn the screen off after a period of inactivity.",
                "display",
            )
            idle = int(self.session.get_uint("idle-delay"))
            blank.set_active(idle > 0)
            blank.connect_toggled(self._blank_toggled)
            self.saving_group.add(blank)
            self.blank_delay = self._delay_row(
                idle or 300,
                lambda seconds: self.session.set_uint("idle-delay", seconds),
                idle > 0,
            )
            self.saving_group.add(self.blank_delay)

        if self.power is not None:
            suspend = widgets.SwitchRow(
                "Automatic Suspend",
                "Suspend after a period of inactivity.",
                "power",
            )
            kind = self.power.get_string("sleep-inactive-ac-type")
            suspend.set_active(kind == "suspend")
            suspend.connect_toggled(self._suspend_toggled)
            self.saving_group.add(suspend)
            timeout = int(self.power.get_int("sleep-inactive-ac-timeout"))
            self.suspend_delay = self._delay_row(
                timeout or 900,
                lambda seconds: self.power.set_int(
                    "sleep-inactive-ac-timeout", seconds
                ),
                kind == "suspend",
            )
            self.saving_group.add(self.suspend_delay)

    def _delay_row(self, seconds: int, apply, enabled: bool) -> widgets.DropdownRow:
        row = widgets.DropdownRow("Delay")
        row.set_items(DELAYS)
        closest = min(DELAYS, key=lambda item: abs(item[1] - seconds))
        row.set_current_data(closest[1])
        row.setEnabled(enabled)
        row.connect_changed(lambda value: apply(int(value)))
        return row

    def _profile_toggled(self, checked: bool, name: str) -> None:
        if self._loading or not checked:
            return
        run_async(
            lambda: power.set_profile(name),
            lambda _result: self.reload(),
            self.show_error,
        )

    def _blank_toggled(self, _row: widgets.SwitchRow, active: bool) -> None:
        if self.session is None:
            return
        self.session.set_uint("idle-delay", 300 if active else 0)
        self.reload()

    def _suspend_toggled(self, _row: widgets.SwitchRow, active: bool) -> None:
        if self.power is None:
            return
        self.power.set_string(
            "sleep-inactive-ac-type", "suspend" if active else "nothing"
        )
        self.reload()

    def _set_string(self, key: str, value: object) -> None:
        if self.power is not None and isinstance(value, str):
            self.power.set_string(key, value)
