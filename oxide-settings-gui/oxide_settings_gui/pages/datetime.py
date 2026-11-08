"""Date and time: the clock, automatic time, the time zone, and setting it by hand."""

from __future__ import annotations

from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk

from oxide_settings import clock

from .. import widgets
from ..tasks import error_text, run_async
from .base import Page


class DateTimePage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Date & Time",
            "date-time",
            keywords=("date", "time", "timezone", "clock", "calendar", "ntp"),
        )
        self._tick_source = 0
        self._status: clock.Status | None = None
        self._time_label: Gtk.Label | None = None
        self._date_label: Gtk.Label | None = None

        self.group = widgets.Group()
        self.add(self.group)

        self.ntp = widgets.SwitchRow(
            "Set Automatically",
            "Synchronise the clock with the network.",
            "date-time",
        )
        self.ntp.connect_toggled(self._ntp_toggled)

    # ------------------------------------------------------------ lifecycle

    def on_shown(self) -> None:
        self.reload()
        if not self._tick_source:
            self._tick_source = GLib.timeout_add_seconds(1, self._tick)

    def on_hidden(self) -> None:
        if self._tick_source:
            GLib.source_remove(self._tick_source)
            self._tick_source = 0

    def reload(self) -> None:
        self.load(clock.status, self._loaded, self._failed)

    # --------------------------------------------------------------- render

    def _tick(self) -> bool:
        now = datetime.now().astimezone()
        if self._time_label is not None:
            self._time_label.set_text(now.strftime("%H:%M:%S"))
        if self._date_label is not None:
            self._date_label.set_text(now.strftime("%A, %B %-d, %Y"))
        return True

    def _clock_row(self) -> Gtk.ListBoxRow:
        now = datetime.now().astimezone()
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("clock-plate")
        self._time_label = Gtk.Label(label=now.strftime("%H:%M:%S"))
        self._time_label.set_xalign(0.0)
        self._time_label.add_css_class("clock-time")
        self._date_label = Gtk.Label(label=now.strftime("%A, %B %-d, %Y"))
        self._date_label.set_xalign(0.0)
        self._date_label.add_css_class("clock-date")
        box.append(self._time_label)
        box.append(self._date_label)
        row.set_child(box)
        return row

    def _loaded(self, status: clock.Status) -> None:
        self.clear_error()
        self._status = status
        self.group.clear()
        self.group.add_row(self._clock_row())

        self.ntp.set_active(status.ntp)
        self.ntp.set_sensitive(status.can_ntp)
        self.group.add(self.ntp)

        if not status.ntp:
            self.group.add(self._manual_row())

        self.group.add(self._zone_row(status))

    def _manual_row(self) -> widgets.Row:
        now = datetime.now().astimezone()
        row = widgets.Row(
            "Date & Time",
            now.strftime("%A, %B %-d, %Y · %H:%M:%S"),
            "date-time",
        )
        button = Gtk.Button(label="Set…")
        button.add_css_class("flat")
        button.connect("clicked", self._set_time)
        row.add_suffix(button)
        row.set_action(button)
        return row

    def _zone_row(self, status: clock.Status) -> widgets.Row:
        row = widgets.Row(
            "Time Zone",
            status.timezone or "Unknown",
            "date-time",
        )
        change = Gtk.Button(label="Change…")
        change.add_css_class("flat")
        change.connect("clicked", self._change_zone)
        row.add_suffix(change)
        row.set_action(change)
        return row

    # -------------------------------------------------------------- actions

    def _ntp_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        run_async(
            lambda: clock.set_ntp(enabled),
            lambda _result: self.reload(),
            self._failed,
        )

    def _set_time(self, _button: Gtk.Button) -> None:
        now = datetime.now().astimezone()
        dialog = widgets.Dialog(
            "Set Date & Time",
            "Automatic time is off, so the clock can be set by hand.",
            self.get_root(),
        )
        dialog.set_default_size(420, 540)

        calendar = Gtk.Calendar()
        calendar.select_day(
            GLib.DateTime.new_local(now.year, now.month, now.day, 0, 0, 0)
        )
        dialog.add(calendar)

        fields = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hour = Gtk.SpinButton.new_with_range(0, 23, 1)
        hour.set_value(now.hour)
        minute = Gtk.SpinButton.new_with_range(0, 59, 1)
        minute.set_value(now.minute)
        second = Gtk.SpinButton.new_with_range(0, 59, 1)
        second.set_value(now.second)
        for label, spin in (("Hour", hour), ("Minute", minute), ("Second", second)):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.set_hexpand(True)
            caption = Gtk.Label(label=label)
            caption.set_xalign(0.0)
            caption.add_css_class("field-label")
            spin.set_hexpand(True)
            box.append(caption)
            box.append(spin)
            fields.append(box)
        dialog.add(fields)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("set", "Set", "suggested")
        dialog.set_default_response("set")

        def answered(_dialog, response: str) -> None:
            if response != "set":
                return
            day = calendar.get_date()
            when = datetime(
                day.get_year(),
                day.get_month(),
                day.get_day_of_month(),
                int(hour.get_value()),
                int(minute.get_value()),
                int(second.get_value()),
            )
            run_async(
                lambda: clock.set_time(when),
                lambda _result: self.reload(),
                self._failed,
            )

        dialog.connect("response", answered)
        dialog.present()

    def _change_zone(self, _button: Gtk.Button) -> None:
        dialog = widgets.Dialog(
            "Time Zone",
            "Choose the city whose time the clock should follow.",
            self.get_root(),
        )
        dialog.set_default_size(560, 520)
        search = Gtk.SearchEntry()
        search.set_placeholder_text("Search time zones")
        dialog.add(search)

        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        listbox.add_css_class("zone-list")
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(280)
        scroll.set_child(listbox)
        dialog.add(scroll)

        zones = clock.timezones()

        def fill(query: str = "") -> None:
            while (child := listbox.get_first_child()) is not None:
                listbox.remove(child)
            needle = query.strip().lower()
            for zone in zones:
                if needle and needle not in zone.lower():
                    continue
                row = Gtk.ListBoxRow()
                label = Gtk.Label(label=zone.replace("_", " "))
                label.set_xalign(0.0)
                label.set_margin_top(8)
                label.set_margin_bottom(8)
                label.set_margin_start(10)
                label.set_margin_end(10)
                row.set_child(label)
                row.zone = zone
                listbox.append(row)

        fill()
        search.connect("search-changed", lambda entry: fill(entry.get_text()))

        def activated(_list, row) -> None:
            zone = getattr(row, "zone", None)
            if zone:
                dialog.close()
                run_async(
                    lambda: clock.set_timezone(zone),
                    lambda _result: self.reload(),
                    self._failed,
                )

        listbox.connect("row-activated", activated)
        dialog.add_response("close", "Cancel")
        dialog.present()

    def _failed(self, err: BaseException) -> None:
        self.show_error(err)
