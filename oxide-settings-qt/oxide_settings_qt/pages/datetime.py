from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCalendarWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTimeEdit,
    QVBoxLayout,
)

from oxide_settings import clock, oxide

from .. import widgets
from ..tasks import error_text, run_async
from .base import Page


class DateTimePage(Page):
    @classmethod
    def available(cls) -> bool:
        return clock.available()

    def __init__(self) -> None:
        super().__init__(
            "Date & Time",
            "date-time",
            keywords=("date", "time", "timezone", "clock", "calendar", "ntp"),
        )
        self._status: clock.Status | None = None
        self._time_label: QLabel | None = None
        self.group = widgets.Group("")
        self.add(self.group)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)

    def on_shown(self) -> None:
        self.reload()
        self.timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.timer.stop()
        super().hideEvent(event)

    def reload(self) -> None:
        self.load(clock.status, self._loaded, self.show_error)

    @staticmethod
    def _time_text(now: datetime) -> str:
        use_24h, seconds = oxide.clock_format()
        if use_24h:
            return now.strftime("%H:%M:%S" if seconds else "%H:%M")
        value = now.strftime("%I:%M:%S" if seconds else "%I:%M")
        if value.startswith("0"):
            value = value[1:]
        return f"{value} {now.strftime('%p')}"

    def _tick(self) -> None:
        if self._time_label is not None:
            self._time_label.setText(self._time_text(datetime.now().astimezone()))

    def _clock_row(self) -> QFrame:
        plate = QFrame()
        layout = QVBoxLayout(plate)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(2)
        self._time_label = QLabel(self._time_text(datetime.now().astimezone()))
        self._time_label.setStyleSheet("font-size: 22pt; font-weight: 600;")
        layout.addWidget(self._time_label)
        return plate

    def _loaded(self, status: clock.Status) -> None:
        self._status = status
        self._time_label = None
        self.group.clear()
        self.group.add(self._clock_row())

        use_24h, seconds = oxide.clock_format()
        hour = widgets.SwitchRow(
            "24-hour clock",
            "Show the time on a 24-hour clock.",
            "date-time",
        )
        hour.set_active(use_24h)
        hour.connect_toggled(self._hour_toggled)
        self.group.add(hour)
        seconds_row = widgets.SwitchRow(
            "Show seconds",
            "Include seconds in the clock.",
            "date-time",
        )
        seconds_row.set_active(seconds)
        seconds_row.connect_toggled(self._seconds_toggled)
        self.group.add(seconds_row)

        ntp = widgets.SwitchRow(
            "Set Automatically",
            "Synchronise the clock with the network.",
            "date-time",
        )
        ntp.set_active(status.ntp)
        ntp.setEnabled(status.can_ntp)
        ntp.connect_toggled(self._ntp_toggled)
        self.group.add(ntp)

        if not status.ntp:
            now = datetime.now().astimezone()
            manual = widgets.Row(
                "Date & Time",
                now.strftime("%A, %B %-d, %Y · %H:%M:%S"),
                "date-time",
            )
            button = QPushButton("Set…")
            button.setProperty("flat", True)
            button.clicked.connect(self._set_time)
            manual.add_suffix(button)
            manual.set_action(button)
            self.group.add(manual)

        zone = widgets.Row("Time Zone", status.timezone or "Unknown", "date-time")
        change = QPushButton("Change…")
        change.setProperty("flat", True)
        change.clicked.connect(self._change_zone)
        zone.add_suffix(change)
        zone.set_action(change)
        self.group.add(zone)

    def _hour_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        _use_24h, seconds = oxide.clock_format()
        oxide.set_clock_format(enabled, seconds)
        self._tick()

    def _seconds_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        use_24h, _seconds = oxide.clock_format()
        oxide.set_clock_format(use_24h, enabled)
        self._tick()

    def _ntp_toggled(self, _row: widgets.SwitchRow, enabled: bool) -> None:
        run_async(
            lambda: clock.set_ntp(enabled),
            lambda _result: self.reload(),
            self.show_error,
        )

    def _set_time(self) -> None:
        now = datetime.now().astimezone()
        dialog = widgets.Dialog(
            "Set Date & Time",
            "Automatic time is off, so the clock can be set by hand.",
            self.window(),
        )
        dialog.setMinimumSize(420, 540)

        calendar = QCalendarWidget()
        calendar.setVerticalHeaderFormat(
            QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader
        )
        calendar.setSelectedDate(now.date())
        dialog.add(calendar)

        row = QHBoxLayout()
        label = QLabel("Time")
        label.setObjectName("FieldLabel")
        time_edit = QTimeEdit()
        time_edit.setDisplayFormat("HH:mm:ss")
        time_edit.setTime(now.time())
        row.addWidget(label)
        row.addWidget(time_edit, 1)
        dialog.content.addLayout(row)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("set", "Set", "suggested")
        dialog.set_default_response("set")

        def answered(response: str) -> None:
            if response != "set":
                return
            when = datetime.combine(
                calendar.selectedDate().toPython(),
                time_edit.time().toPython(),
            )
            run_async(
                lambda: clock.set_time(when),
                lambda _result: self.reload(),
                self.show_error,
            )

        dialog.response.connect(answered)
        dialog.present()

    def _change_zone(self) -> None:
        dialog = widgets.Dialog(
            "Time Zone",
            "Choose the city whose time the clock should follow.",
            self.window(),
        )
        dialog.setMinimumSize(520, 520)
        search = QLineEdit()
        search.setPlaceholderText("Search time zones")
        dialog.add(search)
        listing = QListWidget()
        listing.setMinimumHeight(300)
        dialog.add(listing)
        zones: list[str] = []
        loading = QListWidgetItem("Loading time zones…")
        loading.setFlags(Qt.ItemFlag.NoItemFlags)
        listing.addItem(loading)
        search.setEnabled(False)

        def fill(query: str = "") -> None:
            listing.clear()
            needle = query.strip().lower()
            for zone in zones:
                if needle and needle not in zone.lower():
                    continue
                item = QListWidgetItem(zone.replace("_", " "))
                item.setData(Qt.UserRole, zone)
                listing.addItem(item)
            if not listing.count():
                empty = QListWidgetItem("No matching time zones")
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                listing.addItem(empty)

        def loaded(found: list[str]) -> None:
            zones.extend(found)
            search.setEnabled(True)
            fill(search.text())

        def failed(err: BaseException) -> None:
            listing.clear()
            item = QListWidgetItem(error_text(err))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            listing.addItem(item)

        run_async(clock.timezones, loaded, failed)
        search.textChanged.connect(fill)

        def activated(item: QListWidgetItem) -> None:
            zone = item.data(Qt.UserRole)
            if not zone:
                return
            dialog.accept()
            run_async(
                lambda: clock.set_timezone(zone),
                lambda _result: self.reload(),
                self.show_error,
            )

        listing.itemActivated.connect(activated)
        listing.itemDoubleClicked.connect(activated)
        dialog.add_response("cancel", "Cancel")
        dialog.present()
