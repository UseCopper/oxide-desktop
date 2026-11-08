from __future__ import annotations

from PySide6.QtWidgets import QButtonGroup, QRadioButton

from oxide_settings import power

from .. import widgets
from ..tasks import run_async
from .base import Page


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
            keywords=("power", "battery", "performance"),
        )
        self._loading = False

        self.battery_group = widgets.Group("Battery")
        self.add(self.battery_group)
        self.profile_group = widgets.Group("Power Mode")
        self.add(self.profile_group)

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

    def _profile_toggled(self, checked: bool, name: str) -> None:
        if self._loading or not checked:
            return
        run_async(
            lambda: power.set_profile(name),
            lambda _result: self.reload(),
            self.show_error,
        )
