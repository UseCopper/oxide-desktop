"""Accent, panel position and wallpaper, changed in the running session."""

from __future__ import annotations

from dataclasses import replace

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, GLib, Gtk

from oxide_settings import appearance, oxide

from .. import icons, widgets
from ..tasks import error_text
from .base import Page

PANEL_POSITIONS = ("top", "bottom")


class AppearancePage(Page):
    def __init__(self) -> None:
        super().__init__(
            "Appearance",
            "appearance",
            keywords=(
                "appearance",
                "theme",
                "accent",
                "color",
                "colour",
                "wallpaper",
                "background",
                "desktop",
                "panel",
            ),
        )
        self._current: appearance.Appearance | None = None
        self._scaling_rows: list[Gtk.ListBoxRow] = []
        self._loading_scaling = False
        self._resize_source = 0
        self._panel_position = self._read_panel_position()

        self.status_group = widgets.Group()
        self.add(self.status_group)

        accent_group = widgets.Group()
        self.accent_row = widgets.Row("Accent Color")
        self.color_button = Gtk.ColorButton()
        self.color_button.set_title("Choose the accent color")
        self.color_button.add_css_class("color-button")
        self.color_button.connect("color-set", self._accent_chosen)
        self.accent_row.add_suffix(self.color_button)
        self.accent_row.set_action(lambda: self.color_button.activate())
        accent_group.add(self.accent_row)
        self.add(accent_group)

        panel_group = widgets.Group()
        self.panel_row = widgets.Row("Panel Position")
        self.panel_position = Gtk.DropDown.new_from_strings(
            [name.title() for name in PANEL_POSITIONS]
        )
        self.panel_position.set_valign(Gtk.Align.CENTER)
        self.panel_position.set_selected(
            0 if self._panel_position == "top" else 1
        )
        self.panel_position.connect("notify::selected", self._panel_chosen)
        self.panel_row.add_suffix(self.panel_position)
        self.panel_row.set_action(lambda: self.panel_position.activate())
        panel_group.add(self.panel_row)
        self.add(panel_group)

        wallpaper_panel = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        wallpaper_panel.add_css_class("wallpaper-panel")

        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        controls.add_css_class("wallpaper-controls")
        controls.set_size_request(190, -1)

        title = Gtk.Label(label="Wallpaper")
        title.set_xalign(0.0)
        title.add_css_class("wallpaper-title")
        controls.append(title)

        subtitle = Gtk.Label(label="Scaling Mode")
        subtitle.set_xalign(0.0)
        subtitle.add_css_class("wallpaper-subtitle")
        controls.append(subtitle)

        self.scaling_list = Gtk.ListBox()
        self.scaling_list.add_css_class("scaling-list")
        self.scaling_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.scaling_list.set_show_separators(False)
        for mode, label in appearance.MODES:
            row = Gtk.ListBoxRow()
            row.add_css_class("scaling-row")
            row.set_focusable(False)
            content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            content.add_css_class("scaling-content")
            text = Gtk.Label(label=label)
            text.set_xalign(0.0)
            text.set_hexpand(True)
            text.add_css_class("scaling-label")
            check = icons.image("check", 14)
            check.set_visible(False)
            check.add_css_class("scaling-check")
            content.append(text)
            content.append(check)
            row.set_child(content)
            row.mode = mode
            row.check = check
            self.scaling_list.append(row)
            self._scaling_rows.append(row)
        self.scaling_list.connect("row-selected", self._scaling_selected)
        controls.append(self.scaling_list)

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        controls.append(spacer)

        self.change_button = Gtk.Button(label="Choose Image")
        self.change_button.add_css_class("wallpaper-button")
        self.change_button.connect("clicked", self._change_clicked)
        controls.append(self.change_button)
        wallpaper_panel.append(controls)

        divider = Gtk.Box()
        divider.add_css_class("wallpaper-divider")
        divider.set_size_request(1, -1)
        wallpaper_panel.append(divider)

        preview_box = Gtk.Box()
        preview_box.add_css_class("wallpaper-preview-box")
        preview_box.set_hexpand(True)
        self.preview = Gtk.Picture()
        self.preview.set_can_shrink(True)
        self.preview.set_content_fit(Gtk.ContentFit.COVER)
        self.preview.add_css_class("wallpaper-preview")
        preview_box.append(self.preview)
        wallpaper_panel.append(preview_box)
        self.add(wallpaper_panel)
        self.connect("notify::width", self._page_resized)

    def _page_resized(self, _widget: Gtk.Widget, _pspec) -> None:
        if self._resize_source:
            GLib.source_remove(self._resize_source)
        self._resize_source = GLib.timeout_add(80, self._update_preview_size)

    def _update_preview_size(self) -> bool:
        self._resize_source = 0
        page_width = self.get_width()
        if page_width <= 0:
            available = 480
        else:
            available = page_width - 2 * widgets.PAGE_MARGIN - 190 - 1 - 20
        width = max(200, min(480, available))
        height = max(1, round(width / self._monitor_ratio()))
        self.preview.set_size_request(width, height)
        return False

    def _monitor_ratio(self) -> float:
        display = Gdk.Display.get_default()
        if display is not None:
            monitor = None
            root = self.get_root()
            surface = root.get_surface() if root is not None else None
            if surface is not None:
                monitor = display.get_monitor_at_surface(surface)
            if monitor is None:
                monitors = display.get_monitors()
                if monitors.get_n_items() > 0:
                    monitor = monitors.get_item(0)
            if monitor is not None:
                geometry = monitor.get_geometry()
                if geometry.width > 0 and geometry.height > 0:
                    return geometry.width / geometry.height
        return 16 / 9

    # ------------------------------------------------------------- loading

    def reload(self) -> None:
        try:
            current = appearance.current()
        except Exception as err:  # noqa: BLE001 - shown in the page
            self._failed(err)
            return
        self._loaded(current)

    def _loaded(self, current: appearance.Appearance) -> None:
        self._current = current
        self.clear_error()
        self._update_preview_size()
        self.status_group.clear()
        if current.live:
            self.status_group.set_title("")
        else:
            self.status_group.set_title("Status")
            notice = widgets.Notice(
                "Oxide Desktop is not running",
                "Start oxide-desktop to change its appearance.",
                "warning",
                "warning",
            )
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            row.add_css_class("notice-row")
            row.set_child(notice)
            self.status_group.add_row(row)

        self.set_accent(current.accent, current.accent_source)
        if current.wallpaper:
            self.preview.set_filename(current.wallpaper)
        else:
            self.preview.set_paintable(None)
        self.preview.set_content_fit(self._fit(current.mode))
        self.preview.queue_resize()
        self._select_mode(current.mode)
        self._set_sensitive(current)

    def _set_sensitive(self, current: appearance.Appearance) -> None:
        self.color_button.set_sensitive(current.live)
        self.change_button.set_sensitive(current.live)
        self.scaling_list.set_sensitive(
            current.live and current.wallpaper is not None
        )

    def _failed(self, err: BaseException) -> None:
        self.show_error(err)
        self.color_button.set_sensitive(False)
        self.change_button.set_sensitive(False)
        self.scaling_list.set_sensitive(False)

    # ---------------------------------------------------------- panel position

    @staticmethod
    def _read_panel_position() -> str:
        try:
            value = oxide.read_settings().get("panel-position", "top")
        except Exception:  # noqa: BLE001 - a bad file is the default
            return "top"
        value = value.strip().lower()
        return value if value in PANEL_POSITIONS else "top"

    def _panel_chosen(self, row: Gtk.DropDown, _pspec) -> None:
        index = row.get_selected()
        value = PANEL_POSITIONS[index] if index < len(PANEL_POSITIONS) else "top"
        if value == self._panel_position:
            return
        self._panel_position = value
        try:
            oxide.write_setting("panel-position", value)
        except Exception as err:  # noqa: BLE001 - shown to the person
            self.toast(error_text(err))
            return

    # -------------------------------------------------------------- accent

    def set_accent(self, value: str, source: str = "oxide") -> None:
        if self._current is not None:
            self._current = replace(
                self._current, accent=value, accent_source=source
            )
        rgba = Gdk.RGBA()
        if rgba.parse(value):
            self.color_button.set_rgba(rgba)
        self.color_button.set_tooltip_text(value)

    def _accent_chosen(self, button: Gtk.ColorButton) -> None:
        rgba = button.get_rgba()

        def channel(component: float) -> int:
            return round(max(0.0, min(1.0, component)) * 255)

        value = "#{:02x}{:02x}{:02x}".format(
            channel(rgba.red), channel(rgba.green), channel(rgba.blue)
        )
        self._save_accent(value)

    def _save_accent(self, value: str) -> None:
        self.load(
            lambda: appearance.set_accent(value),
            self._accent_saved,
            self._accent_failed,
        )

    def _accent_saved(self, saved: str) -> None:
        self.set_accent(saved, "oxide")

    def _accent_failed(self, err: BaseException) -> None:
        self.toast(error_text(err))
        self.reload()

    # ------------------------------------------------------------ wallpaper

    def _change_clicked(self, _button: Gtk.Button) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose a wallpaper")
        images = Gtk.FileFilter()
        images.set_name("Images")
        for mime in ("image/png", "image/jpeg", "image/webp"):
            images.add_mime_type(mime)
        for pattern in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
            images.add_pattern(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(images)
        dialog.set_filters(filters)
        dialog.set_default_filter(images)
        dialog.open(self.get_root(), None, self._file_chosen)

    def _file_chosen(self, dialog: Gtk.FileDialog, result, _user_data=None) -> None:
        try:
            file = dialog.open_finish(result)
        except Exception:  # noqa: BLE001 - the chooser was dismissed
            return
        path = file.get_path()
        if not path:
            return
        mode = self._current.mode if self._current else "fill"
        self._save_wallpaper(path, mode)

    def _save_wallpaper(self, path: str, mode: str) -> None:
        self.load(
            lambda: appearance.set_wallpaper(path, mode),
            lambda _saved: self._wallpaper_saved(path, mode),
            self._wallpaper_failed,
        )

    def _wallpaper_saved(self, path: str, mode: str) -> None:
        if self._current is not None:
            self._current = replace(self._current, wallpaper=path, mode=mode)
        self.preview.set_filename(path)
        self.preview.set_content_fit(self._fit(mode))
        self.preview.queue_resize()
        self.scaling_list.set_sensitive(True)
        self._select_mode(mode)

    def _wallpaper_failed(self, err: BaseException) -> None:
        self.toast(error_text(err))
        self.reload()

    # -------------------------------------------------------------- scaling

    def _select_mode(self, mode: str) -> None:
        self._loading_scaling = True
        try:
            for row in self._scaling_rows:
                selected = row.mode == mode
                row.check.set_visible(selected)
                if selected:
                    self.scaling_list.select_row(row)
        finally:
            self._loading_scaling = False

    def _scaling_selected(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if self._loading_scaling or row is None:
            return
        mode = row.mode
        for candidate in self._scaling_rows:
            candidate.check.set_visible(candidate is row)
        current = self._current
        if current is None or current.wallpaper is None or mode == current.mode:
            return
        label = appearance.mode_name(mode)
        self.load(
            lambda: appearance.set_wallpaper(current.wallpaper, mode),
            lambda _saved: self._scaling_saved(mode, label),
            self._scaling_failed,
        )

    def _scaling_saved(self, mode: str, _label: str) -> None:
        if self._current is not None:
            self._current = replace(self._current, mode=mode)
        self.preview.set_content_fit(self._fit(mode))
        self.preview.queue_resize()
        self._select_mode(mode)

    def _scaling_failed(self, err: BaseException) -> None:
        self.toast(error_text(err))
        self.reload()

    @staticmethod
    def _fit(mode: str) -> Gtk.ContentFit:
        return {
            "fill": Gtk.ContentFit.COVER,
            "fit": Gtk.ContentFit.CONTAIN,
            "stretch": Gtk.ContentFit.FILL,
            "center": Gtk.ContentFit.SCALE_DOWN,
        }.get(mode, Gtk.ContentFit.COVER)
