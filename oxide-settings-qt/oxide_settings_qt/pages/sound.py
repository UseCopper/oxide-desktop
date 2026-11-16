from __future__ import annotations

from oxide_settings import sound

from .. import widgets
from ..tasks import run_async
from .base import Page


def _device_icon(device: sound.Device, kind: str) -> str:
    text = f"{device.description} {device.name}".lower()
    if kind == "source":
        return "microphone"
    if any(word in text for word in ("hdmi", "displayport", "tv")):
        return "monitor"
    if any(word in text for word in ("headphone", "headset")):
        return "headphones"
    if any(word in text for word in ("laptop", "built-in", "internal")):
        return "laptop"
    if any(word in text for word in ("wireless", "bluetooth")):
        return "wifi"
    if any(word in text for word in ("microphone", "mic")):
        return "microphone"
    return device.icon_name or "speaker"


def _default_device(devices: list[sound.Device], name: str | None) -> sound.Device | None:
    if name:
        for device in devices:
            if device.name == name:
                return device
    for device in devices:
        if device.is_default:
            return device
    return devices[0] if devices else None


class SoundPage(Page):
    @classmethod
    def available(cls) -> bool:
        return sound.available()

    def __init__(self) -> None:
        super().__init__(
            "Sound",
            "sound",
            keywords=("sound", "audio", "volume", "output", "input", "speakers", "microphone"),
        )
        self.output_group = widgets.Group("Output")
        self.add(self.output_group)
        self.input_group = widgets.Group("Input")
        self.add(self.input_group)

    def on_shown(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.load(sound.snapshot, self._loaded, self.show_error)

    def _loaded(self, snapshot: sound.Snapshot) -> None:
        self._render_output(snapshot)
        self._render_input(snapshot)

    def _render_output(self, snapshot: sound.Snapshot) -> None:
        self.output_group.clear()
        if not snapshot.outputs:
            self.output_group.add(widgets.EmptyState("No output devices", "sound"))
            return
        device = _default_device(snapshot.outputs, snapshot.default_output)
        assert device is not None
        row = widgets.DropdownRow("Output Device", "", _device_icon(device, "sink"))
        row.set_items(
            [(item.description or item.name, item.name) for item in snapshot.outputs]
        )
        row.set_current_data(device.name)
        row.connect_changed(lambda name: self._set_default("sink", name))
        self.output_group.add(row)

        volume = widgets.SliderRow(
            "Output Volume",
            "Over 100% boosts the signal, like the desktops that came before.",
            "sound",
            0,
            100,
            1,
            lambda value: f"{round(value)}%",
        )
        volume.set_value(device.volume)
        volume.connect_changed(
            lambda value: self._set_volume("sink", device.name, value)
        )
        self.output_group.add(volume)

        mute = widgets.SwitchRow("Mute")
        mute.set_active(device.muted)
        mute.connect_toggled(
            lambda _row, active: self._set_mute("sink", device.name, active)
        )
        self.output_group.add(mute)

    def _render_input(self, snapshot: sound.Snapshot) -> None:
        self.input_group.clear()
        if not snapshot.inputs:
            self.input_group.add(widgets.EmptyState("No input devices", "microphone"))
            return
        device = _default_device(snapshot.inputs, snapshot.default_input)
        assert device is not None
        row = widgets.DropdownRow("Input Device", "", _device_icon(device, "source"))
        row.set_items(
            [(item.description or item.name, item.name) for item in snapshot.inputs]
        )
        row.set_current_data(device.name)
        row.connect_changed(lambda name: self._set_default("source", name))
        self.input_group.add(row)

        volume = widgets.SliderRow(
            "Input Volume",
            "",
            "microphone",
            0,
            100,
            1,
            lambda value: f"{round(value)}%",
        )
        volume.set_value(device.volume)
        volume.connect_changed(
            lambda value: self._set_volume("source", device.name, value)
        )
        self.input_group.add(volume)

        mute = widgets.SwitchRow("Mute")
        mute.set_active(device.muted)
        mute.connect_toggled(
            lambda _row, active: self._set_mute("source", device.name, active)
        )
        self.input_group.add(mute)

    def _set_default(self, kind: str, name: object) -> None:
        if not isinstance(name, str):
            return
        run_async(
            lambda: sound.set_default(kind, name),
            lambda _result: self.reload(),
            self.show_error,
        )

    def _set_volume(self, kind: str, name: str, value: float) -> None:
        run_async(
            lambda: sound.set_volume(kind, name, round(value)),
            lambda _result: None,
            self.show_error,
        )

    def _set_mute(self, kind: str, name: str, muted: bool) -> None:
        run_async(
            lambda: sound.set_mute(kind, name, muted),
            lambda _result: None,
            self.show_error,
        )
