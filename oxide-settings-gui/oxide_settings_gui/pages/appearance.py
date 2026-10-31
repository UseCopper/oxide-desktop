"""Accent and wallpaper, changed in the running session over D-Bus."""

from __future__ import annotations

from dataclasses import replace

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gdk, Gio, Gtk, Pango

from oxide_settings import appearance

from ..util import add, clear, row
from .base import Page

PREVIEW_HEIGHT = 280


class AppearancePage(Page):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Appearance")
        self.set_icon_name("applications-graphics-symbolic")
        self._mode_handler = 0
        self._current: appearance.Appearance | None = None

        self.status_group = Adw.PreferencesGroup()
        self.add(self.status_group)

        accent_group = Adw.PreferencesGroup(
            title="Accent",
            description="The color the panel uses for what is chosen.",
        )
        self.accent_row = Adw.ActionRow(title="Accent color")
        self.accent_button = Gtk.ColorButton()
        self.accent_button.set_title("Choose the accent color")
        self.accent_button.connect("color-set", self._accent_chosen)
        self.accent_row.add_suffix(self.accent_button)
        accent_group.add(self.accent_row)
        self.add(accent_group)

        wallpaper_group = Adw.PreferencesGroup(title="Wallpaper")
        # A preferences page only accepts groups, so the top strip, the picture
        # and the bottom strip live inside one full-width preferences row. The
        # picture is the only thing between the strips: no label is drawn over
        # it, and the strips carry the controls.
        self.wallpaper_row = Adw.PreferencesRow()
        self.wallpaper_row.set_activatable(False)
        self.wallpaper_row.add_css_class("wallpaper-row")

        holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top.add_css_class("wallpaper-strip")
        top.add_css_class("wallpaper-top")
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        titles.set_hexpand(True)
        heading = Gtk.Label(label="Current wallpaper")
        heading.set_xalign(0.0)
        heading.add_css_class("heading")
        self.wallpaper_path = Gtk.Label(label="No wallpaper chosen")
        self.wallpaper_path.set_xalign(0.0)
        self.wallpaper_path.set_ellipsize(Pango.EllipsizeMode.END)
        self.wallpaper_path.set_max_width_chars(52)
        self.wallpaper_path.add_css_class("dim-label")
        titles.append(heading)
        titles.append(self.wallpaper_path)
        top.append(titles)

        self.change_button = Gtk.Button(label="Change")
        self.change_button.add_css_class("flat")
        self.change_button.set_valign(Gtk.Align.CENTER)
        self.change_button.connect("clicked", self._change_clicked)
        top.append(self.change_button)

        self.preview = Gtk.Picture()
        self.preview.set_size_request(-1, PREVIEW_HEIGHT)
        self.preview.set_hexpand(True)
        self.preview.set_can_shrink(True)
        self.preview.set_content_fit(Gtk.ContentFit.COVER)
        self.preview.add_css_class("wallpaper-preview")

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bottom.add_css_class("wallpaper-strip")
        bottom.add_css_class("wallpaper-bottom")
        scaling_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        scaling_text.set_hexpand(True)
        scaling_label = Gtk.Label(label="Scaling")
        scaling_label.set_xalign(0.0)
        scaling_hint = Gtk.Label(label="How the picture is fitted to the screen")
        scaling_hint.set_xalign(0.0)
        scaling_hint.add_css_class("dim-label")
        scaling_text.append(scaling_label)
        scaling_text.append(scaling_hint)
        bottom.append(scaling_text)

        self.scaling = Gtk.DropDown.new_from_strings(
            [label for _mode, label in appearance.MODES]
        )
        self.scaling.set_valign(Gtk.Align.CENTER)
        self.scaling.set_tooltip_text("How the wallpaper is fitted to the screen")
        self._mode_handler = self.scaling.connect("notify::selected", self._scaling_chosen)
        bottom.append(self.scaling)

        holder.append(top)
        holder.append(self.preview)
        holder.append(bottom)
        self.wallpaper_row.set_child(holder)
        wallpaper_group.add(self.wallpaper_row)
        self.add(wallpaper_group)

        self.reload()

    def reload(self) -> None:
        # Gtk.Settings belongs to the main thread, and the D-Bus read behind it
        # is local; the two quick reads are done where they are safe.
        try:
            current = appearance.current()
        except Exception as err:
            self._failed(err)
            return
        self._loaded(current)

    def _loaded(self, current: appearance.Appearance) -> None:
        self._current = current
        self.clear_error()
        clear(self.status_group)
        if not current.live:
            add(
                self.status_group,
                row(
                    "Oxide Desktop is not running",
                    "Changes need the session; start oxide-desktop to change its appearance.",
                    "dialog-warning-symbolic",
                ),
            )

        self.accent_row.set_subtitle(f"{current.accent} · from the {current.accent_source}")
        rgba = Gdk.RGBA()
        if rgba.parse(current.accent):
            self.accent_button.set_rgba(rgba)
        self.accent_button.set_sensitive(current.live)

        self.wallpaper_path.set_text(current.wallpaper or "No wallpaper chosen")
        self.wallpaper_path.set_tooltip_text(current.wallpaper or "No wallpaper chosen")
        if current.wallpaper:
            self.preview.set_filename(current.wallpaper)
        else:
            self.preview.set_paintable(None)
        self.preview.set_content_fit(self._fit(current.mode))
        self.change_button.set_sensitive(current.live)

        selected = next(
            (index for index, (mode, _label) in enumerate(appearance.MODES) if mode == current.mode),
            0,
        )
        self.scaling.handler_block(self._mode_handler)
        self.scaling.set_selected(selected)
        self.scaling.handler_unblock(self._mode_handler)
        self.scaling.set_sensitive(current.live and current.wallpaper is not None)

    def _failed(self, err: BaseException) -> None:
        self.show_error(err)
        self.accent_button.set_sensitive(False)
        self.change_button.set_sensitive(False)
        self.scaling.set_sensitive(False)

    @staticmethod
    def _fit(mode: str) -> Gtk.ContentFit:
        # The preview says what the setting means. The compositor does the real
        # thing with the whole picture.
        return {
            "fill": Gtk.ContentFit.COVER,
            "fit": Gtk.ContentFit.CONTAIN,
            "stretch": Gtk.ContentFit.FILL,
            "center": Gtk.ContentFit.SCALE_DOWN,
        }.get(mode, Gtk.ContentFit.COVER)

    def _accent_chosen(self, button: Gtk.ColorButton) -> None:
        rgba = button.get_rgba()
        value = "#{:02x}{:02x}{:02x}".format(
            round(max(0.0, min(1.0, rgba.red)) * 255),
            round(max(0.0, min(1.0, rgba.green)) * 255),
            round(max(0.0, min(1.0, rgba.blue)) * 255),
        )
        self.toast(f"Change accent to {value}…")
        self.load(
            lambda: appearance.set_accent(value),
            lambda saved: self._accent_changed(saved),
            self.failed_action,
        )

    def _accent_changed(self, saved: str) -> None:
        if self._current is not None:
            self._current = replace(
                self._current, accent=saved, accent_source="oxide"
            )
        self.accent_row.set_subtitle(f"{saved} · from oxide")
        self.toast(f"Accent changed to {saved}")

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
        except Exception:
            return
        path = file.get_path()
        if not path:
            return
        mode = self._current.mode if self._current else "fill"
        name = path.rsplit("/", 1)[-1]
        self.toast(f"Change wallpaper to {name} ({appearance.mode_name(mode)})…")
        self.load(
            lambda: appearance.set_wallpaper(path, mode),
            lambda saved: self._wallpaper_changed(saved, mode),
            self.failed_action,
        )

    def _wallpaper_changed(self, path: str, mode: str) -> None:
        if self._current is not None:
            self._current = replace(self._current, wallpaper=path, mode=mode)
        self.wallpaper_path.set_text(path)
        self.wallpaper_path.set_tooltip_text(path)
        self.preview.set_filename(path)
        self.preview.set_content_fit(self._fit(mode))
        self.scaling.set_sensitive(True)
        self.toast(f"Wallpaper changed ({appearance.mode_name(mode)})")

    def _scaling_chosen(self, row: Gtk.DropDown, _pspec) -> None:
        current = self._current
        if current is None or current.wallpaper is None:
            return
        index = row.get_selected()
        if index >= len(appearance.MODES):
            return
        mode, label = appearance.MODES[index]
        if mode == current.mode:
            return
        self.toast(f"Change wallpaper scaling to {label}…")
        self.load(
            lambda: appearance.set_wallpaper(current.wallpaper, mode),
            lambda _saved: self._scaling_changed(mode, label),
            self.failed_action,
        )

    def _scaling_changed(self, mode: str, label: str) -> None:
        if self._current is not None:
            self._current = replace(self._current, mode=mode)
        self.preview.set_content_fit(self._fit(mode))
        self.toast(f"Wallpaper scaling changed to {label}")
