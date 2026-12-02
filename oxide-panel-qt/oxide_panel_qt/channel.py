"""The socket to the compositor.

The compositor listens on a Unix socket in the runtime directory and speaks the
framing in :mod:`protocol`. This class owns the socket, the reader and the
writer, and turns bytes into parsed events; everything about what an event
*means* belongs to the surfaces.

Non-blocking throughout. A write that the socket will not take is queued whole
by the writer, and a read that finds nothing costs nothing. The Qt event loop
gets a notifier rather than a polling timer: the panel has no work to do eight
milliseconds at a time.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, Signal

from . import protocol

DEBUG = False

RECONNECT_INTERVAL_MS = 500
READ_CHUNK = 65536


class Channel(QObject):
    connected = Signal()
    disconnected = Signal()
    event = Signal(object)

    def __init__(self, path: str | None) -> None:
        super().__init__()
        self.path = path
        self._socket: socket.socket | None = None
        self._reader = protocol.FrameReader()
        self._writer = protocol.FrameWriter()
        self._read_notifier: QSocketNotifier | None = None
        self._write_notifier: QSocketNotifier | None = None
        self._reconnect = QTimer(self)
        self._reconnect.setSingleShot(True)
        self._reconnect.setInterval(RECONNECT_INTERVAL_MS)
        self._reconnect.timeout.connect(self._connect)
        # Connect once the event loop is running, not here. The socket is
        # usually there already, so connecting from the constructor emits
        # `connected` before the panel has had a chance to connect it: the
        # first connection's `reserve` and `accent` were never sent, and the
        # compositor kept the bar's strip for the windows to tile over.
        QTimer.singleShot(0, self._connect)

    # ------------------------------------------------------------- lifecycle

    def _connect(self) -> None:
        if not self.path:
            return
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.setblocking(False)
            sock.connect(self.path)
        except OSError:
            try:
                sock.close()
            except (OSError, UnboundLocalError):
                pass
            self._schedule_reconnect()
            return
        self._socket = sock
        self._reader.reset()
        self._writer.clear()
        self._read_notifier = QSocketNotifier(sock.fileno(), QSocketNotifier.Type.Read, self)
        self._read_notifier.activated.connect(self._readable)
        self._write_notifier = QSocketNotifier(sock.fileno(), QSocketNotifier.Type.Write, self)
        self._write_notifier.setEnabled(False)
        self._write_notifier.activated.connect(self._writable)
        self.connected.emit()

    def _schedule_reconnect(self) -> None:
        if not self._reconnect.isActive():
            self._reconnect.start()

    def _teardown(self) -> None:
        for notifier in (self._read_notifier, self._write_notifier):
            if notifier is not None:
                notifier.setEnabled(False)
                notifier.deleteLater()
        self._read_notifier = None
        self._write_notifier = None
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        self._writer.clear()
        self.disconnected.emit()
        self._schedule_reconnect()

    # ------------------------------------------------------------------ send

    def is_connected(self) -> bool:
        return self._socket is not None

    def send(self, message: str) -> None:
        if self._socket is None:
            return
        if DEBUG and not message.startswith(("preview\t", "accent\t")):
            from .app import debug

            debug(f"send {message}")
        self._writer.push_text(message)
        self._flush()

    def _flush(self) -> None:
        if self._socket is None:
            return
        while True:
            chunk = self._writer.next_chunk()
            if chunk is None:
                if self._write_notifier is not None:
                    self._write_notifier.setEnabled(False)
                return
            try:
                written = self._socket.send(chunk)
            except BlockingIOError:
                if self._write_notifier is not None:
                    self._write_notifier.setEnabled(True)
                return
            except OSError:
                self._teardown()
                return
            if written <= 0:
                return
            self._writer.advance(written)

    def _writable(self) -> None:
        self._flush()

    # ------------------------------------------------------------------ read

    def _readable(self) -> None:
        if self._socket is None:
            return
        while True:
            try:
                chunk = self._socket.recv(READ_CHUNK)
            except BlockingIOError:
                break
            except InterruptedError:
                continue
            except OSError:
                self._teardown()
                return
            if not chunk:
                self._teardown()
                return
            self._reader.feed(chunk)
        self._drain()

    def _drain(self) -> None:
        while True:
            try:
                frame = self._reader.next_frame()
            except protocol.FrameError:
                # The stream lost its place; nothing after this can be trusted.
                self._teardown()
                return
            if frame is None:
                return
            event = protocol.parse_frame(frame)
            if event is not None:
                self.event.emit(event)


def socket_path() -> str | None:
    """The panel's socket, as the compositor told us when it started us."""
    return os.environ.get("OXIDE_PANEL_SOCKET")


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    return Path(base) if base else Path("/tmp")
