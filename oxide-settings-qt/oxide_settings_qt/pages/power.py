from __future__ import annotations

from PySide6.QtWidgets import QButtonGroup

from oxide_settings import power

from .. import widgets
from ..tasks import run_async
from .base import Page

# The idle timers the page offers, in minutes: `0` is "never".
IDLE_CHOICES = (0, 1, 3, 5, 10, 15, 30, 60, 120)


def idle_label(minutes: int) -> str:
    if minutes <= 0:
        return "Never"
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = minutes // 60
    rest = minutes % 60
    if rest == 0:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    return f"{hours} h {rest:02d} min"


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
        self.screen_group = widgets.Group("Screen Blank")
        self.add(self.screen_group)
        self.suspend_group = widgets.Group("Automatic Suspend")
        self.add(self.suspend_group)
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
            self._render_idle()
            self._render_profiles(profiles, active)
        finally:
            self._loading = False

    def _render_idle(self) -> None:
        values = power.settings()
        self.screen_group.clear()
        blank = widgets.DropdownRow(
            "Blank screen",
            "The screen goes dark after this much time without input.",
        )
        blank.set_items(
            [(idle_label(minutes), minutes) for minutes in IDLE_CHOICES]
        )
        blank.set_current_data(values["screensaver-minutes"])
        blank.connect_changed(lambda minutes: self._idle_changed("screensaver-minutes", minutes))
        self.screen_group.add(blank)

        self.suspend_group.clear()
        suspend = widgets.DropdownRow(
            "Automatic suspend",
            "The machine suspends after this much time without input.",
        )
        suspend.set_items(
            [(idle_label(minutes), minutes) for minutes in IDLE_CHOICES]
        )
        suspend.set_current_data(values["suspend-minutes"])
        suspend.connect_changed(
            lambda minutes: self._idle_changed("suspend-minutes", minutes)
        )
        self.suspend_group.add(suspend)

    def _idle_changed(self, key: str, minutes: object) -> None:
        if not isinstance(minutes, int):
            return
        run_async(
            lambda: power.set_value(key, minutes),
            lambda _result: None,
            self.show_error,
        )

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
            radio = widgets.Radio()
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
