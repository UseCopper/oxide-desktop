"""Power: the battery, the power mode, and the session's power-saving rules."""

from __future__ import annotations

import gi

gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gio, Gtk

from oxide_settings import power

from .. import widgets
from ..tasks import error_text, run_async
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
    if hours:
        return f"{hours} h {minutes:02d} min"
    return f"{minutes} min"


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
            "info",
        )
        self.add(self.notice)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(self._snapshot, self._loaded, self._failed)

    @staticmethod
    def _snapshot() -> tuple[power.Battery | None, list[power.Profile], str | None]:
        profiles, active = power.profiles()
        return power.battery(), profiles, active

    def _loaded(
        self, result: tuple[power.Battery | None, list[power.Profile], str | None]
    ) -> None:
        self.clear_error()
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
        self.battery_group.set_visible(battery is not None)
        if battery is None:
            return
        details = [f"{battery.percent}%", battery.state_text]
        remaining = _time_text(battery.seconds_remaining)
        if remaining:
            details.append(remaining)
        self.battery_group.add(
            widgets.Row("Battery", " · ".join(details), "power")
        )

    def _render_profiles(
        self, profiles: list[power.Profile], active: str | None
    ) -> None:
        self.profile_group.clear()
        self.profile_group.set_visible(bool(profiles))
        if not profiles:
            return

        first: Gtk.CheckButton | None = None
        for profile in profiles:
            row = widgets.Row(profile.label, profile.description, activatable=True)
            check = Gtk.CheckButton()
            check.add_css_class("radio")
            check.set_valign(Gtk.Align.CENTER)
            check.set_active(profile.name == active)
            if first is None:
                first = check
            else:
                check.set_group(first)
            check.connect(
                "toggled",
                lambda button, name=profile.name: self._profile_toggled(button, name),
            )
            row.check = check
            row.add_prefix(check)
            row.set_action(lambda check=check: check.set_active(True))
            self.profile_group.add(row)

    def _render_general(self) -> None:
        self.general_group.clear()
        if self.power is None:
            self.general_group.set_visible(False)
            return
        self.general_group.set_visible(True)

        row = widgets.Row(
            "Power Button Behavior",
            "What pressing the power button does.",
            "power",
        )
        dropdown = Gtk.DropDown.new_from_strings([label for label, _ in POWER_BUTTONS])
        dropdown.set_valign(Gtk.Align.CENTER)
        current = self.power.get_string("power-button-action")
        selected = next(
            (index for index, (_, value) in enumerate(POWER_BUTTONS) if value == current),
            0,
        )
        dropdown.set_selected(selected)
        dropdown.connect(
            "notify::selected",
            lambda drop: self._set_string(
                "power-button-action", POWER_BUTTONS[drop.get_selected()][1]
            ),
        )
        row.add_suffix(dropdown)
        row.set_action(lambda: dropdown.activate())
        self.general_group.add(row)

    def _render_saving(self) -> None:
        self.saving_group.clear()
        if self.session is None and self.power is None:
            self.saving_group.set_visible(False)
            self.notice.set_visible(False)
            return
        self.saving_group.set_visible(True)
        self.notice.set_visible(True)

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
                "Delay",
                idle or 300,
                lambda seconds: self.session.set_uint("idle-delay", seconds),
                enabled=idle > 0,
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
                "Delay",
                timeout or 900,
                lambda seconds: self.power.set_int("sleep-inactive-ac-timeout", seconds),
                enabled=kind == "suspend",
            )
            self.saving_group.add(self.suspend_delay)

    def _delay_row(self, title: str, seconds: int, apply, *, enabled: bool) -> widgets.Row:
        row = widgets.Row(title, "", "date-time")
        dropdown = Gtk.DropDown.new_from_strings([label for label, _ in DELAYS])
        dropdown.set_valign(Gtk.Align.CENTER)
        selected = min(
            range(len(DELAYS)),
            key=lambda index: abs(DELAYS[index][1] - seconds),
        )
        dropdown.set_selected(selected)
        dropdown.set_sensitive(enabled)
        dropdown.connect(
            "notify::selected",
            lambda drop, apply=apply: apply(DELAYS[drop.get_selected()][1]),
        )
        row.add_suffix(dropdown)
        return row

    # -------------------------------------------------------------- actions

    def _profile_toggled(self, button: Gtk.CheckButton, name: str) -> None:
        if self._loading or not button.get_active():
            return
        run_async(
            lambda: power.set_profile(name),
            lambda _result: self.reload(),
            self._failed,
        )

    def _blank_toggled(self, _row: widgets.SwitchRow, active: bool) -> None:
        if self.session is None:
            return
        if active:
            self.session.set_uint("idle-delay", 300)
        else:
            self.session.set_uint("idle-delay", 0)
        self.reload()

    def _suspend_toggled(self, _row: widgets.SwitchRow, active: bool) -> None:
        if self.power is None:
            return
        self.power.set_string(
            "sleep-inactive-ac-type", "suspend" if active else "nothing"
        )
        self.reload()

    def _set_string(self, key: str, value: str) -> None:
        if self.power is not None:
            self.power.set_string(key, value)

    def _failed(self, err: BaseException) -> None:
        self.show_error(err)
