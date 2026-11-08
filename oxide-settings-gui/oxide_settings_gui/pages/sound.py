"""Sound: the output and input devices, their volume, and mute."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk

from oxide_settings import sound

from .. import icons, widgets
from ..tasks import error_text, run_async
from .base import Page

VOLUME_DEBOUNCE = 120


def _device_icon(device: sound.Device, kind: str) -> str:
    if kind == sound.INPUT:
        return "microphone"
    text = f"{device.name} {device.description}".lower()
    icon = (device.icon_name or "").lower()

    if "headphone" in text or "headset" in text or icon == "audio-headphones":
        return "headphones"
    if (
        "hdmi" in text
        or "displayport" in text
        or "television" in text
        or text.startswith("tv")
        or " tv" in text
    ):
        return "display"
    if "built-in" in text or "internal" in text or "laptop" in text:
        return "laptop"
    if any(word in text for word in ("raop", "network", "wireless", "bluetooth")):
        return "wifi"
    # A USB audio card with no other hint is usually a headset or a DAC with
    # headphones on it; PulseAudio reports the same generic icon for both.
    if (
        device.bus == "usb"
        and icon in ("audio-card-analog", "audio-card")
        and "speaker" not in text
    ):
        return "headphones"
    return "speaker"


class SoundPage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Sound",
            "sound",
            keywords=("sound", "audio", "volume", "speaker", "microphone", "mute"),
        )
        self._volume_sources: dict[str, int] = {}
        self._pending_volume: dict[str, tuple[str, int]] = {}

        self.output_group = widgets.Group("Output")
        self.add(self.output_group)

        self.input_group = widgets.Group("Input")
        self.add(self.input_group)

    # ------------------------------------------------------------ lifecycle

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(sound.snapshot, self._loaded, self._failed)

    # --------------------------------------------------------------- render

    def _loaded(self, snapshot: sound.Snapshot) -> None:
        self.clear_error()
        self._render_output(snapshot)
        self._render_input(snapshot)

    def _render_output(self, snapshot: sound.Snapshot) -> None:
        self.output_group.clear()
        if not snapshot.outputs:
            self.output_group.add_row(self._empty("No output devices", "volume_up"))
            return

        current = next(
            (device for device in snapshot.outputs if device.is_default),
            snapshot.outputs[0],
        )
        self.output_group.add_row(self._device_row("Output Device", snapshot.outputs, current, sound.OUTPUT))

        volume = widgets.SliderRow(
            "Output Volume",
            "",
            "volume_up",
            maximum=100,
            value=current.volume,
        )
        volume.connect_changed(
            lambda value, name=current.name: self._volume_changed(
                sound.OUTPUT, name, value
            )
        )
        self.output_group.add(volume)

        mute = widgets.SwitchRow("Mute", "", "volume_off")
        mute.set_active(current.muted)
        mute.connect_toggled(
            lambda _row, muted, name=current.name: self._mute_changed(
                sound.OUTPUT, name, muted
            )
        )
        self.output_group.add(mute)

    def _render_input(self, snapshot: sound.Snapshot) -> None:
        self.input_group.clear()
        if not snapshot.inputs:
            self.input_group.add_row(self._empty("No input devices", "microphone"))
            return

        current = next(
            (device for device in snapshot.inputs if device.is_default),
            snapshot.inputs[0],
        )
        self.input_group.add_row(self._device_row("Input Device", snapshot.inputs, current, sound.INPUT))

        volume = widgets.SliderRow(
            "Input Volume",
            "",
            "microphone",
            maximum=100,
            value=current.volume,
        )
        volume.connect_changed(
            lambda value, name=current.name: self._volume_changed(
                sound.INPUT, name, value
            )
        )
        self.input_group.add(volume)

        mute = widgets.SwitchRow("Mute", "", "volume_off")
        mute.set_active(current.muted)
        mute.connect_toggled(
            lambda _row, muted, name=current.name: self._mute_changed(
                sound.INPUT, name, muted
            )
        )
        self.input_group.add(mute)

    def _device_row(
        self,
        title: str,
        devices: list[sound.Device],
        current: sound.Device,
        kind: str,
    ) -> widgets.Row:
        icon = "microphone" if kind == sound.INPUT else "sound"
        row = widgets.Row(title, current.description, icon)

        model = Gtk.StringList.new(
            [device.description for device in devices]
        )
        dropdown = Gtk.DropDown(model=model)
        dropdown.set_valign(Gtk.Align.CENTER)
        dropdown.set_selected(devices.index(current))

        # The device's mark travels with it into the dropdown: headphones,
        # a speaker, or the microphone for an input.
        selected_factory = Gtk.SignalListItemFactory()
        selected_factory.connect("setup", self._setup_device_item)
        selected_factory.connect(
            "bind",
            lambda _factory, item, kind=kind: self._bind_device_item(
                item, devices, kind
            ),
        )
        dropdown.set_factory(selected_factory)

        list_factory = Gtk.SignalListItemFactory()
        list_factory.connect("setup", self._setup_device_item)
        list_factory.connect(
            "bind",
            lambda _factory, item, kind=kind: self._bind_device_item(
                item, devices, kind
            ),
        )
        dropdown.set_list_factory(list_factory)

        def chosen(drop, _pspec, kind=kind) -> None:
            index = drop.get_selected()
            if 0 <= index < len(devices):
                self._default_changed(kind, devices[index].name)

        dropdown.connect("notify::selected", chosen)
        row.add_suffix(dropdown)
        row.set_action(lambda: dropdown.activate())
        return row

    @staticmethod
    def _setup_device_item(_factory: Gtk.SignalListItemFactory, item) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.append(Gtk.Image())
        label = Gtk.Label()
        label.set_xalign(0.0)
        box.append(label)
        item.set_child(box)

    @staticmethod
    def _bind_device_item(item, devices: list[sound.Device], kind: str) -> None:
        box = item.get_child()
        if box is None:
            return
        image = box.get_first_child()
        label = image.get_next_sibling() if image is not None else None
        position = item.get_position()
        if not (0 <= position < len(devices)):
            return
        device = devices[position]
        if image is not None:
            icons.apply(image, _device_icon(device, kind), 16)
        if label is not None:
            label.set_text(device.description)

    @staticmethod
    def _empty(title: str, icon: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.add_css_class("notice-row")
        row.set_child(widgets.EmptyState(title, icon))
        return row

    # -------------------------------------------------------------- actions

    def _default_changed(self, kind: str, name: str) -> None:
        run_async(
            lambda: sound.set_default(kind, name),
            lambda _result: self.reload(),
            self._failed,
        )

    def _mute_changed(self, kind: str, name: str, muted: bool) -> None:
        run_async(
            lambda: sound.set_mute(kind, name, muted),
            lambda _result: None,
            self._failed,
        )

    def _volume_changed(self, kind: str, name: str, value: float) -> None:
        percent = round(value)
        self._pending_volume[kind] = (name, percent)
        if kind in self._volume_sources:
            GLib.source_remove(self._volume_sources[kind])
        self._volume_sources[kind] = GLib.timeout_add(
            VOLUME_DEBOUNCE, self._apply_volume, kind
        )

    def _apply_volume(self, kind: str) -> bool:
        self._volume_sources.pop(kind, None)
        pending = self._pending_volume.pop(kind, None)
        if pending is not None:
            name, percent = pending
            run_async(
                lambda: sound.set_volume(kind, name, percent),
                lambda _result: None,
                self._failed,
            )
        return False

    def _failed(self, err: BaseException) -> None:
        self.show_error(err)
