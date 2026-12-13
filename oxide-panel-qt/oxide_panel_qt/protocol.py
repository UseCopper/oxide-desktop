"""The wire between the compositor and its panel.

Every message, in both directions, is one length-prefixed frame:

    <decimal byte count> '\\n' <exactly that many bytes>

Text frames are one tab-separated line, with no trailing newline — the length
ends it. Image frames are a header line, a newline, then exactly
``width * height * 4`` raw RGBA bytes. A field never contains a tab, newline or
carriage return.

The length prefix is what makes a partial preview harmless: raw pixels contain
``0x0a``, so a format that ended text at a newline could never carry them
safely. Here the next frame starts at a byte count, not at a guess.

This is the Python half of ``src/panel_proto.rs``; the constants and the limits
are the same, because two halves that disagree about how much is too much are
two halves that will disagree about where a frame ends.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_FRAME_BYTES = 8 << 20
MAX_IMAGE_DIM = 512
MAX_LIST_WINDOWS = 1024
MAX_TEXT_FIELDS = MAX_LIST_WINDOWS * 5 + 2
MAX_FIELD_BYTES = 1024


class FrameError(Exception):
    """The stream itself is untrustworthy; the connection must be dropped."""


def sanitize(value: str) -> str:
    """A field that cannot break the frame, whatever the client sent."""
    return value.replace("\t", " ").replace("\n", " ").replace("\r", " ")


def truncate(value: str) -> str:
    """Shorten to the field limit in bytes without splitting a character."""
    encoded = value.encode("utf-8", "replace")
    if len(encoded) <= MAX_FIELD_BYTES:
        return value
    return encoded[:MAX_FIELD_BYTES].decode("utf-8", "ignore")


def encode_text(message: str) -> bytes:
    payload = message.encode("utf-8")
    return f"{len(payload)}\n".encode("ascii") + payload


def image_len(width: int, height: int) -> int | None:
    """The size of an image body, or None when the dimensions are not allowed.

    Refused rather than clamped: a panel showing a squashed picture is a bug
    that looks like a picture.
    """
    if width <= 0 or height <= 0:
        return None
    if width > MAX_IMAGE_DIM or height > MAX_IMAGE_DIM:
        return None
    length = width * height * 4
    if length > MAX_FRAME_BYTES:
        return None
    return length


def encode_image(identifier: int, width: int, height: int, pixels: bytes) -> bytes | None:
    length = image_len(width, height)
    if length is None or len(pixels) != length:
        return None
    header = f"img\t{identifier}\t{width}\t{height}\n".encode("ascii")
    body = header + pixels
    return f"{len(body)}\n".encode("ascii") + body


@dataclass(frozen=True)
class FrameImage:
    id: int
    width: int
    height: int
    pixels: bytes


@dataclass(frozen=True)
class SnapshotWindow:
    id: int
    focused: bool
    minimized: bool
    app_id: str
    title: str


@dataclass(frozen=True)
class TrayItem:
    id: str
    icon: str
    title: str


@dataclass(frozen=True)
class SwitchCard:
    id: int
    width: int
    height: int


@dataclass(frozen=True)
class SwitchEvent:
    x: int
    y: int
    width: int
    height: int
    selected: int
    cards: tuple[SwitchCard, ...]


@dataclass(frozen=True)
class Event:
    """One compositor message, already parsed.

    ``kind`` is one of: snapshot, image, menu, switch, switch_end, accent,
    closing, refusing, leaving, staying, tray.
    """

    kind: str
    windows: tuple[SnapshotWindow, ...] = ()
    image: FrameImage | None = None
    switch: SwitchEvent | None = None
    accent: tuple[float, float, float] | None = None
    ids: tuple[int, ...] = ()
    trays: tuple[TrayItem, ...] = ()


def parse_text(frame: bytes) -> list[str] | None:
    """Split a text frame, or None when it is not text this version knows.

    A malformed message is not a desynchronised stream: the frame boundary was
    still correct, so the next frame is readable. It is simply ignored.
    """
    if frame.endswith(b"\n"):
        frame = frame[:-1]
    try:
        text = frame.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "\n" in text or "\r" in text:
        return None
    fields = text.split("\t")
    if len(fields) > MAX_TEXT_FIELDS:
        return None
    return fields


class FrameReader:
    """Turns bytes from the socket into frames."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._wanted: int | None = None

    def reset(self) -> None:
        self._buffer.clear()
        self._wanted = None

    def feed(self, chunk: bytes) -> None:
        self._buffer.extend(chunk)

    def next_frame(self) -> bytes | None:
        """One frame, None when more bytes are needed, or raise FrameError."""
        if self._wanted is None:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                # 20 digits of length, plus the newline: a peer that has sent
                # more than that without one is not speaking this protocol.
                if len(self._buffer) > 20:
                    raise FrameError("no frame length")
                return None
            digits = bytes(self._buffer[:newline])
            if not digits or not digits.isdigit():
                raise FrameError("bad frame length")
            length = int(digits)
            if length > MAX_FRAME_BYTES:
                raise FrameError("frame too large")
            del self._buffer[: newline + 1]
            self._wanted = length
        if len(self._buffer) < self._wanted:
            return None
        frame = bytes(self._buffer[: self._wanted])
        del self._buffer[: self._wanted]
        self._wanted = None
        return frame


class FrameWriter:
    """Whole frames in, in order, whatever the socket accepts at a time.

    The socket is non-blocking. A partial write must not interleave two frames,
    so everything is queued whole and the written prefix is remembered.
    """

    def __init__(self) -> None:
        self._frames: list[list] = []  # [bytes, offset]
        self._queued = 0

    def clear(self) -> None:
        self._frames.clear()
        self._queued = 0

    def queued(self) -> int:
        return self._queued

    def push_text(self, message: str) -> None:
        self._push(encode_text(message))

    def _push(self, frame: bytes) -> None:
        self._frames.append([frame, 0])
        self._queued += len(frame)

    def next_chunk(self) -> bytes | None:
        if not self._frames:
            return None
        frame, offset = self._frames[0]
        return frame[offset:]

    def advance(self, written: int) -> None:
        if not self._frames:
            return
        frame, offset = self._frames[0]
        offset += written
        self._queued -= written
        if offset >= len(frame):
            self._frames.pop(0)
        else:
            self._frames[0][1] = offset


def parse_image(frame: bytes) -> FrameImage | None:
    newline = frame.find(b"\n")
    if newline < 0:
        return None
    fields = parse_text(frame[:newline])
    if fields is None or len(fields) != 4 or fields[0] != "img":
        return None
    try:
        identifier = int(fields[1])
        width = int(fields[2])
        height = int(fields[3])
    except ValueError:
        return None
    length = image_len(width, height)
    pixels = frame[newline + 1 :]
    if length is None or len(pixels) != length:
        return None
    return FrameImage(identifier, width, height, pixels)


def _numbers(fields: list[str], start: int) -> list[int] | None:
    try:
        return [int(field) for field in fields[start:]]
    except ValueError:
        return None


def parse_frame(frame: bytes) -> Event | None:
    """One compositor message, or None for anything not understood."""
    if frame.startswith(b"img\t"):
        image = parse_image(frame)
        return Event("image", image=image) if image is not None else None

    fields = parse_text(frame)
    if fields is None or not fields:
        return None

    match fields[0]:
        case "list":
            return _parse_snapshot(fields)
        case "menu":
            return Event("menu")
        case "switch":
            return _parse_switch(fields)
        case "switch_end":
            return Event("switch_end")
        case "accent":
            if len(fields) < 4:
                return None
            try:
                components = tuple(float(field) for field in fields[1:4])
            except ValueError:
                return None
            if any(not -0.0001 <= c <= 1.0001 for c in components):
                return None
            return Event("accent", accent=components)  # type: ignore[arg-type]
        case "closing":
            ids = _numbers(fields, 1)
            return Event("closing", ids=tuple(ids or ()))
        case "refusing":
            ids = _numbers(fields, 1)
            return Event("refusing", ids=tuple(ids or ()))
        case "leaving" if len(fields) == 1:
            return Event("leaving")
        case "staying" if len(fields) == 1:
            return Event("staying")
        case "tray":
            return _parse_tray(fields)
        case _:
            return None


def _parse_tray(fields: list[str]) -> Event | None:
    if len(fields) < 2:
        return None
    try:
        count = int(fields[1])
    except ValueError:
        return None
    if count < 0 or len(fields) != 2 + count * 3:
        return None
    trays: list[TrayItem] = []
    for index in range(count):
        base = 2 + index * 3
        identifier, icon, title = fields[base : base + 3]
        if not identifier:
            return None
        trays.append(TrayItem(identifier, icon, title))
    return Event("tray", trays=tuple(trays))


def _parse_snapshot(fields: list[str]) -> Event | None:
    if len(fields) < 2:
        return None
    try:
        count = int(fields[1])
    except ValueError:
        return None
    if count < 0 or count > MAX_LIST_WINDOWS:
        return None
    # Exactly five fields per window, and no half windows: a truncated list
    # would silently drop or invent rows.
    if len(fields) != 2 + count * 5:
        return None
    windows: list[SnapshotWindow] = []
    for index in range(count):
        base = 2 + index * 5
        try:
            identifier = int(fields[base])
        except ValueError:
            return None
        windows.append(
            SnapshotWindow(
                id=identifier,
                focused=fields[base + 1] == "1",
                minimized=fields[base + 2] == "1",
                app_id=fields[base + 3],
                title=fields[base + 4],
            )
        )
    return Event("snapshot", windows=tuple(windows))


def _parse_switch(fields: list[str]) -> Event | None:
    if len(fields) < 6:
        return None
    try:
        x, y, width, height, selected = (int(field) for field in fields[1:6])
    except ValueError:
        return None
    rest = _numbers(fields, 6)
    if rest is None or len(rest) % 3 != 0:
        return None
    cards = tuple(
        SwitchCard(rest[index], rest[index + 1], rest[index + 2])
        for index in range(0, len(rest), 3)
    )
    return Event(
        "switch",
        switch=SwitchEvent(x, y, width, height, selected, cards),
    )


# The Rust core, once it is built, is the real framing: one implementation
# shared with the compositor instead of two kept in step by hand. The Python
# above stays as the fallback for a checkout without the extension.
try:
    from oxide_panel_core import (  # type: ignore[import-not-found]
        FrameError,
        FrameReader,
        FrameWriter,
        encode_text,
        parse_text,
        sanitize,
        truncate,
    )
except ImportError:
    pass
