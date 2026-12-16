"""The Qt panel.

One window draws the whole desktop furniture: the bar at the edge of the
output, the menus and questions that hang from it, the notification cards and
the password prompt. That is not how layer-shell clients do it, and it is not
how the old GTK panel did it. It is how this panel works: it is an ordinary
toplevel that the compositor treats as a panel — pinned to its output, kept at
the front, never focused by a click — and the window's input region is what
decides which pixels are the panel's and which belong to the windows behind it.
Qt's widget mask is that input region on Wayland, so each surface's extent is
what gets masked while it is up.

Keyboard focus is the one thing a plain toplevel cannot take by itself, so the
panel asks the compositor for it (`grab`) exactly while a surface that types is
open, and gives it back afterwards.
"""

from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

DEBUG = bool(os.environ.get("OXIDE_PANEL_DEBUG"))


def debug(message: str) -> None:
    if DEBUG:
        print(f"oxide-panel: {message}", file=sys.stderr, flush=True)

from PySide6.QtCore import QFileSystemWatcher, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QCursor, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from . import config, notifications, polkit, sound, theme
from . import lock
from .animation import Driver
from .bar import Bar, Square
from . import channel as channel_module
from .channel import Channel, socket_path
from .context import ContextMenu
from .launcher import Launcher
from .menu import PreviewMenu
from .quick import Calendar, QuickSettings
from .session import SessionDialog
from .status import StatusMonitor
from .surfaces import ShieldedSurface
from .switcher import Switcher

# A preview should feel like it follows the pointer, not like a tooltip.
HOVER_OPEN_MS = 80
HOVER_GRACE_MS = 220
HOVER_DEFER_LIMIT = 3


class PanelWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("PanelWindow")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.accent = theme.Accent.parse(config.accent_hex())
        self.panel_position = config.panel_position()
        self.layout_conf = config.Layout.load()
        self.windows: list = []
        self._grab_holders: set[str] = set()
        self._grab_active = False
        self._closing_timer = QTimer(self)
        self._closing_timer.setSingleShot(True)
        self._closing_timer.setInterval(HOVER_GRACE_MS)
        self._closing_timer.timeout.connect(self._close_preview_after_grace)
        self._open_timer = QTimer(self)
        self._open_timer.setSingleShot(True)
        self._open_timer.setInterval(HOVER_OPEN_MS)
        self._open_timer.timeout.connect(self._open_preview_after_dwell)
        self._dwell_square: Square | None = None
        self._hover_defers = 0
        self._dragging = False
        # A right click that has to wait for the preview menu to arrive and
        # leave before its context menu can open.
        self._context_after_preview = False
        # The lock is a latch here too: while it is active the bar stays out,
        # even between a crashed lock process and its restart.
        self._lock_active = False
        self._lock_retries = 0

        debug("panel starting")
        self.driver = Driver(self)
        self.channel = Channel(socket_path())
        self._build()
        self.channel.connected.connect(self._connected)
        self.channel.disconnected.connect(self._disconnected)
        self.channel.event.connect(self._dispatch)
        # The session's own lock request (loginctl) and the Lock button both
        # end in the same Qt lock screen.
        lock.watch_logind(self._lock_requested)

        screen = QApplication.primaryScreen()
        if screen is not None:
            screen.geometryChanged.connect(self._screen_changed)
        self._resize_to_screen()
        self.bar.play_intro()
        self.show()
        # Menus pay their first-open cost at idle, never inside a click.
        self._prewarm_queue: list = []
        QTimer.singleShot(800, self._prewarm_surfaces)
        debug(f"window {self.geometry()} bar {self.bar.geometry()} screen {QApplication.primaryScreen().geometry()}")

    # ------------------------------------------------------------------ build

    def _build(self) -> None:
        self.bar = Bar(self, self.driver, self)
        self.preview = PreviewMenu(self, self.driver)
        self.context = ContextMenu(self, self.driver, self)
        self.launcher = Launcher(self, self.driver, self)
        self.session = SessionDialog(self, self.driver, self)
        self.quick = QuickSettings(self, self.driver, self)
        self.calendar = Calendar(self, self.driver, self)
        self.switcher = Switcher(self, self.driver, self)
        self._surfaces: list[ShieldedSurface] = [
            self.context,
            self.launcher,
            self.session,
            self.quick,
            self.calendar,
            self.switcher,
            self.bar.tray.overflow,
        ]

    def _resize_to_screen(self) -> None:
        screen = QApplication.primaryScreen()
        geometry = screen.geometry() if screen is not None else QRect(0, 0, 1280, 720)
        self.setFixedSize(geometry.size())
        bar_height = 40
        if self.panel_position == "bottom":
            bar_y = geometry.height() - bar_height
        else:
            bar_y = 0
        self.bar.setGeometry(0, bar_y, geometry.width(), bar_height)
        for surface in self._surfaces:
            surface.setGeometry(0, 0, geometry.width(), geometry.height())
        # Anything already open moves with the output instead of being left at
        # the coordinates the old size gave it. The live window preview and
        # the switcher are anchored to windows that are moving with it, so they
        # are simply put away.
        self.preview.close(immediate=True)
        self.switcher.hide_switch()
        for surface in self._surfaces:
            surface.reposition()
        # The compositor forgot the strip with the old size; it needs the new
        # one, and the dock map moved with the bar.
        if self.channel.is_connected():
            self.channel.send(f"reserve	{bar_height}")
        self.bar.reset_dock_positions()
        self.update_mask()

    def _screen_changed(self, _geometry) -> None:
        self._resize_to_screen()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        debug(f"window press at {event.position().toPoint()}")
        super().mousePressEvent(event)

    def window_size(self) -> QSize:
        return self.size()

    def _prewarm_surfaces(self) -> None:
        """Warm every menu once, cheapest first, a step at a time.

        Each step is its own timer tick so no single surface's cost can stall
        the bar; the launcher is last because its scan is the big one. The
        switcher is skipped: its full-output canvas is rarely shown and the
        heaviest to render for nothing.
        """
        if not self.isVisible():
            return
        self._prewarm_queue = [
            self.context,
            self.calendar,
            self.session,
            self.bar.tray.overflow,
            self.quick,
            self.launcher,
        ]
        self._prewarm_next()

    def _prewarm_next(self) -> None:
        if not self._prewarm_queue:
            return
        surface = self._prewarm_queue.pop(0)
        try:
            surface.prewarm()
        except RuntimeError:  # a deleted widget is not worth a crash over
            pass
        if self._prewarm_queue:
            QTimer.singleShot(40, self._prewarm_next)

    def add_surface(self, surface: ShieldedSurface) -> None:
        """Register a surface that arrives after the window was built."""
        if surface in self._surfaces:
            return
        self._surfaces.append(surface)
        surface.setGeometry(0, 0, self.width(), self.height())
        surface.hide()
        self.update_mask()

    def bar_rect(self) -> QRect:
        return self.bar.geometry()

    def square_for(self, key: str | None) -> Square | None:
        if key is None:
            return None
        return self.bar.square_for(key)

    # ------------------------------------------------------------------ mask

    def update_mask(self) -> None:
        """Tell the compositor which pixels of this window are the panel's.

        The bar is always there. A menu adds its own rectangle. A surface that
        dims the screen takes the whole output, because a click outside its
        plate is how it is dismissed. Everything else passes through to the
        windows underneath, which is what lets a panel be a single window and
        still not be a wall in front of the desktop.
        """
        region = QRegion(self.bar.geometry())
        if self.preview.is_open():
            region = region.united(QRegion(self.preview.geometry()))
        stack = getattr(self, "notification_stack", None)
        if stack is not None and stack.isVisible():
            region = region.united(QRegion(stack.geometry()))
        for surface in self._surfaces + ([self.auth] if getattr(self, "auth", None) else []):
            if surface.isVisible():
                region = QRegion(0, 0, self.width(), self.height())
                break
        debug(
            f"mask {region.boundingRect().getRect()} visible="
            f"{[type(s).__name__ for s in self._surfaces if s.isVisible()]}"
        )
        self.setMask(region)
        self._update_grab()

    def _update_grab(self) -> None:
        wants = any(
            surface.isVisible() and surface.wants_keyboard()
            for surface in self._surfaces
        )
        if wants and not self._grab_active:
            # Only mark it held when the compositor could have heard us. If
            # the socket is gone the flag stays down so the reconnect
            # re-sends instead of assuming the dropped grab arrived.
            if self.channel.is_connected():
                self._grab_active = True
                self.channel.send("grab\t1")
        elif not wants and self._grab_active:
            self._grab_active = False
            self.channel.send("grab\t0")

    def grab_keyboard(self, on: bool) -> None:
        self._update_grab()

    # -------------------------------------------------------------- gestures

    def menus_are_open(self) -> bool:
        return (
            self.preview.is_open()
            or self.context.is_open()
            or self.launcher.is_open()
            or self.session.is_open()
            or self.quick.is_open()
            or self.calendar.is_open()
        )

    def tooltips_suppressed(self, suppressed: bool) -> None:
        if not hasattr(self, "bar"):
            return
        for square in self.bar._squares.values():  # noqa: SLF001 - one panel
            square.update_tooltip()

    def square_entered(self, square: Square) -> None:
        debug(f"entered {square.key} windows={len(square.windows)}")
        self._hover_defers = 0
        self._closing_timer.stop()
        if (
            self._dragging
            or self.context.is_open()
            or self.context.is_closing()
            or self._context_after_preview
        ):
            return
        if square is self.bar._launcher:  # noqa: SLF001
            return
        # An app with nothing open has no previews to offer. Leaving another
        # app's previews up while the pointer rests on an unrelated icon is
        # what the old panel closed here.
        if not square.windows and self.preview.is_open():
            self.preview.close()
            return
        self._dwell_square = square
        self._open_timer.start()

    def square_left(self, square: Square) -> None:
        if self._dwell_square is square:
            self._open_timer.stop()
            self._dwell_square = None
        # Leaving a square for another square, the bar's own background, or the
        # menu is not leaving the panel. Only the last one closes the previews.
        if self.preview.is_open() and not self.pointer_over_panel():
            self._closing_timer.start()

    def pointer_over_panel(self) -> bool:
        """Whether the pointer is on the bar or an open preview menu."""
        position = self.mapFromGlobal(QCursor.pos())
        if self.bar.geometry().contains(position):
            return True
        return self.preview.is_open() and self.preview.geometry().contains(position)

    def pointer_entered_panel(self) -> None:
        self._closing_timer.stop()

    def pointer_left_panel(self) -> None:
        # A top-level leave means the pointer is off the whole panel — bar,
        # menu, previews and gap included. There is nothing left to keep them
        # up for.
        self._closing_timer.stop()
        if self.preview.is_open():
            self._closing_timer.start()

    # The bar and the preview menu are widgets; this is the window around them.
    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.pointer_entered_panel()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.pointer_left_panel()
        super().leaveEvent(event)

    def square_pressed(self, square: Square) -> None:
        self._closing_timer.stop()

    def square_clicked(self, square: Square) -> None:
        debug(f"clicked {square.key}")
        if square is self.bar._launcher:  # noqa: SLF001
            self.launcher.toggle()
            return
        if self.context.is_open():
            self.close_context()
            return
        # Clicking the square whose previews are already up leaves them up: the
        # square you just hovered is the natural way to choose a window from
        # them, and the old panel did not treat that click as a dismissal.
        if self.preview.is_open() and self.preview.key == square.key:
            return
        windows = list(square.windows)
        if not windows:
            self.channel.send(f"launch\t{square.key}")
        elif len(windows) == 1:
            self.channel.send(f"focus\t{windows[0].id}")
        else:
            self.open_preview(square)

    def square_context(self, square: Square, at: QPoint) -> None:
        if not self.channel.is_connected():
            return
        if self.launcher.is_open():
            self.launcher.close_launcher()
        local = self.mapFromGlobal(at)
        if self.context.is_open() and self.context._square is square:  # noqa: SLF001
            self.close_context()
            return
        if self._context_after_preview:
            return
        # The two menus never overlap. If the previews are open (or still
        # arriving), let the arrival finish, close the previews, and only then
        # show the context menu.
        if self.preview.is_opening() and self.preview.isVisible():
            self._context_after_preview = True
            self.preview.after_open(
                lambda: self._close_preview_then_context(square, local)
            )
            return
        if self.preview.is_open():
            self._context_after_preview = True
            self._close_preview_then_context(square, local)
            return
        # Still waiting for its first preview: there is no arrival on screen to
        # wait for, so drop it and open the context menu now.
        self.preview.cancel_pending()
        self._open_context_now(square, local)

    def _close_preview_then_context(self, square: Square, local: QPoint) -> None:
        def closed() -> None:
            self._context_after_preview = False
            self._open_context_now(square, local)

        self.preview.close(on_done=closed)

    def _open_context_now(self, square: Square, local: QPoint) -> None:
        # Last line of defence: nothing may put the previews over this menu.
        self.preview.cancel_pending()
        if self.preview.is_open() or self.preview.is_opening():
            return
        if self.context.is_open() or self.context.is_closing():
            self.context.open_after(square, local)
            return
        self.context.open_for(square, local)

    def _open_preview_after_dwell(self) -> None:
        debug("dwell fired")
        square = self._dwell_square
        self._dwell_square = None
        if square is None or self.preview.is_open() and self.preview.key == square.key:
            return
        if not square.windows:
            return
        self.open_preview(square)

    def open_preview(self, square: Square) -> None:
        debug(f"open_preview {square.key}")
        if (
            self.context.is_open()
            or self.context.is_closing()
            or self._context_after_preview
        ):
            return
        self.preview.open_for(square, list(square.windows))

    def preview_entered(self) -> None:
        self._hover_defers = 0
        self._closing_timer.stop()

    def preview_left(self) -> None:
        self._closing_timer.start()

    def preview_clicked(self) -> None:
        self.preview.close(immediate=True)

    def preview_dismissed(self) -> None:
        self.preview.close()

    def _close_preview_after_grace(self) -> None:
        # A surface resized under a stationary pointer is handed a leave, and
        # the next resize hands it another. While the menu is still moving, a
        # close is put off rather than acted on; a few times only, or a motion
        # kick with no tick behind it would keep the menu up forever.
        if self.preview.is_open() and self.preview.morphing() and self._hover_defers < HOVER_DEFER_LIMIT:
            self._hover_defers += 1
            self._closing_timer.start()
            return
        self._hover_defers = 0
        if self.preview.is_open():
            self.preview.close()

    def close_context(self) -> None:
        if self.context.is_open():
            self.context.close_surface()

    def context_open(self) -> bool:
        return self.context.is_open()

    def drag_started(self, _square: Square) -> None:
        self._dragging = True
        self._open_timer.stop()
        self._closing_timer.stop()
        if self.preview.is_open():
            self.preview.close(immediate=True)
        if self.context.is_open():
            self.context.close_now()

    def drag_ended(self, _square: Square) -> None:
        self._dragging = False

    def _lock_requested(self) -> None:
        """The session asked to lock (loginctl, or a lock handler)."""
        self.begin_lock()

    def begin_lock(self) -> None:
        """Start the lock screen and slide the bar out with it.

        The bar comes back when the lock process ends, which is the unlock.
        """
        if self._lock_active or lock.running():
            return
        self._lock_active = True
        self._lock_retries = 0
        self.bar.play_outro()
        if not lock.start(on_exit=self._lock_finished):
            self._lock_active = False
            self.bar.cancel_outro()

    def _lock_finished(self, code: int) -> None:
        """The lock process ended: unlocked, or gone and still locked."""
        if code == 0:
            self._lock_active = False
            self._lock_retries = 0
            # The compositor keeps its own black screen up until it hears
            # this, so the desktop never flashes between the two.
            self.channel.send("unlock")
            self.bar.play_intro()
            return
        # It died. The compositor covers the session with its own screen; put
        # the lock back on top of it, a few times, then leave it locked.
        if self._lock_retries >= 3:
            return
        self._lock_retries += 1
        QTimer.singleShot(1000, self._restart_lock)

    def _restart_lock(self) -> None:
        if not self._lock_active:
            return
        lock.start(on_exit=self._lock_finished, from_black=True)

    def open_quick_settings(self) -> None:
        if self.quick.is_open():
            self.quick.close_surface()
            return
        self.preview.close(immediate=True)
        self.context.close_now()
        if self.launcher.is_open():
            self.launcher.close_launcher()
        if self.calendar.is_open():
            self.calendar.close_surface()
        self.quick.open_at()
        self.tooltips_suppressed(True)

    def open_calendar(self) -> None:
        if self.calendar.is_open():
            self.calendar.close_surface()
            return
        self.preview.close(immediate=True)
        self.context.close_now()
        if self.launcher.is_open():
            self.launcher.close_launcher()
        if self.quick.is_open():
            self.quick.close_surface()
        self.calendar.open_at()
        self.tooltips_suppressed(True)

    def ask_session(self, what: str, launcher) -> None:
        # The quick menu answers inline on its own page; this is the fallback
        # for a request that did not come from it.
        if self.preview.is_open():
            self.preview.close(immediate=True)
        self.session.ask(what, launcher)

    # The quick menu's session page has already asked the question; this
    # starts the closing-apps answer. `launcher` stays for older callers.
    def confirm_session(self, what: str, launcher) -> None:
        if self.preview.is_open():
            self.preview.close(immediate=True)
        if launcher is not None:
            launcher.close_launcher()
        self.session.begin_closing(what)

    # ------------------------------------------------------------- compositor

    def _connected(self) -> None:
        self.channel.send(
            f"accent\t{self.accent.red / 255:.6f}\t{self.accent.green / 255:.6f}\t{self.accent.blue / 255:.6f}"
        )
        # The bar is the strip the desktop's windows must not use.
        self.channel.send(f"reserve\t{self.bar.height()}")
        # The dock map lives in the compositor, so it went with the socket:
        # let the next tick send it again even if nothing moved.
        self.bar.reset_dock_positions()
        # The compositor forgot everything while we were gone, including any
        # keyboard grab; re-assert whatever the open surfaces want.
        self._update_grab()

    def _disconnected(self) -> None:
        self.windows = []
        self.bar.sync([])
        self.preview.close(immediate=True)
        self.context.close_now()
        self.switcher.hide_switch()
        # Last: teardown paths above can re-assert the want through
        # update_mask, but the compositor side died with the socket, so the
        # flag must end down. _connected() re-sends the desired state.
        self._grab_active = False

    def _dispatch(self, event) -> None:
        kind = event.kind
        if kind == "snapshot":
            self._snapshot(event.windows)
        elif kind == "image":
            image = event.image
            if image is None:
                return
            from . import images as image_kit

            qimage = image_kit.rgba_image(image.width, image.height, image.pixels)
            debug(
                f"image {image.id} {image.width}x{image.height} "
                f"switcher={any(card.id == image.id for card in self.switcher.cards)}"
            )
            if self.switcher.is_shown() and any(
                card.id == image.id for card in self.switcher.cards
            ):
                self.switcher.set_image(image.id, qimage)
            elif self.preview.is_open():
                self.preview.set_image(image.id, qimage)
        elif kind == "menu":
            self.launcher.toggle()
        elif kind == "switch":
            if self.preview.is_open():
                self.preview.close(immediate=True)
            self.switcher.show_switch(event)
            self.switcher.set_titles(self.windows)
        elif kind == "switch_end":
            self.switcher.hide_switch()
        elif kind == "accent":
            self.set_accent(theme.Accent(*(round(c * 255) for c in event.accent)))
        elif kind == "closing":
            self.session.closing(event.ids)
        elif kind == "refusing":
            self.session.refusing(event.ids)
        elif kind == "leaving":
            # Both logout and shutdown: the desktop is leaving, so take the
            # question off screen while its reverse-intro animation plays.
            self.bar.play_outro()
            self.quick.close_for_session_end()
            self.session.close_for_session_end()
        elif kind == "staying":
            self.bar.cancel_outro()
            # The confirm click grayed the quick menu's answers; the shutdown
            # did not happen, so they must be usable again.
            self.quick.session_stayed()
        elif kind == "tray":
            self.bar.set_tray_items(list(event.trays))

    def _snapshot(self, windows) -> None:
        self.windows = list(windows)
        self.bar.sync(self.windows)
        keys = {window.app_id or f"#{window.id}" for window in self.windows}
        # Pinned apps are on the bar with or without windows, so a right-click
        # menu opened on one stays while it has nothing open.
        bar_keys = set(keys)
        bar_keys.update(self.layout_conf.pinned_without_windows(list(keys)))
        if self.preview.is_open():
            if self.preview.key in keys:
                square = self.square_for(self.preview.key)
                if square is not None:
                    self.preview.update_windows(square.windows, square)
            else:
                # The app has left the bar: fade its cells away rather than
                # making the menu vanish between frames. The menu closes itself
                # when the last cell has gone.
                self.preview.update_windows([])
        if self.context.is_open() and self.context._square is not None:  # noqa: SLF001
            if self.context._square.key not in bar_keys:  # noqa: SLF001
                self.context.close_now()
        if self.switcher.is_shown():
            self.switcher.set_titles(self.windows)
        self.update_mask()

    def set_accent(self, accent: theme.Accent) -> None:
        self.accent = accent
        QApplication.instance().setStyleSheet(theme.stylesheet(accent))
        _sync_system_theme(accent)
        self.bar.update()
        self.preview.update()
        self.switcher.canvas.update()


class PanelApplication(QApplication):
    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        channel_module.DEBUG = DEBUG
        self.setApplicationName("Oxide Panel")
        self.setOrganizationName("Oxide")
        # What the compositor sees as the window's app_id. This exact string is
        # what makes the window a panel rather than another window.
        self.setDesktopFileName("org.oxide.Panel")
        accent = theme.Accent.parse(config.accent_hex())
        self.setStyleSheet(theme.stylesheet(accent))
        _sync_system_theme(accent)
        self.window = PanelWindow()
        # The bar's Wi-Fi/volume/battery glyphs follow the machine all the
        # time, not only while the quick menu is open.
        self.live_status = StatusMonitor(self.window)
        self.live_status.start()
        self.aboutToQuit.connect(self.live_status.stop)
        self._watch_position()
        self._glib_timer = QTimer(self)
        self._glib_timer.setInterval(10)
        self._glib_timer.timeout.connect(self._pump_glib)
        self._glib_timer.start()
        # The session services: notifications, the polkit prompt and sounds.
        notifications.install(self.window)
        polkit.install(self.window)
        sound.start()

    def _watch_position(self) -> None:
        """Quit when the bar moves to the other edge; the compositor respawns.

        Every surface's geometry is anchored to the edge, so moving live ones
        would leave the menus measuring against the old one. A restart rebuilds
        all of it on the new edge, which is also what the GTK panel did.
        """
        directory = config.settings_path().parent
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        self._position = self.window.panel_position
        self._settings_watch = QFileSystemWatcher([str(directory)], self)
        self._settings_watch.directoryChanged.connect(self._settings_changed)

    def _settings_changed(self, directory: str) -> None:
        if config.panel_position() != self._position:
            debug("the panel moved to the other edge; restarting")
            self.quit()
            return
        if directory not in self._settings_watch.directories():
            self._settings_watch.addPath(directory)

    def _pump_glib(self) -> None:
        try:
            from gi.repository import GLib
        except Exception:  # noqa: BLE001 - no PyGObject, no GLib services
            return
        context = GLib.MainContext.default()
        for _ in range(8):
            if not context.pending():
                break
            context.iteration(False)


def _sync_system_theme(accent: theme.Accent) -> None:
    """Keep the Qt `-stylesheet` file and GTK's gtk.css in step with the session.

    Best effort: the panel must still start if the theme package is missing.
    """
    try:
        from oxide_theme_qt.system import write_theme
    except ImportError:
        try:
            checkout = Path(__file__).resolve().parents[2] / "oxide-theme-qt"
            if checkout.is_dir() and str(checkout) not in sys.path:
                sys.path.insert(0, str(checkout))
            from oxide_theme_qt.system import write_theme
        except Exception:  # noqa: BLE001 - no theme package in this tree
            return
    try:
        from oxide_settings import oxide as _oxide

        match_gtk, match_qt = _oxide.system_theme_targets()
    except Exception:  # noqa: BLE001 - defaults if the settings model is absent
        match_gtk, match_qt = True, True
    try:
        write_theme(
            f"#{accent.red:02x}{accent.green:02x}{accent.blue:02x}",
            gtk=match_gtk,
            qt=match_qt,
        )
    except Exception:  # noqa: BLE001 - a read-only config is not fatal
        pass


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = PanelApplication(sys.argv)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
