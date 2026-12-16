"""The greetd JSON IPC client.

greetd owns the hard half of a login screen — PAM, logind, the VT, respawning
the greeter — and talks to us over a Unix socket named by ``$GREETD_SOCK``.
Every message is a four-byte little-endian length followed by that many bytes
of JSON, one request and one response at a time.

This module is only the wire: requests in, response dictionaries out. Error
responses from greetd are protocol-level answers (a wrong password is an
``error`` with ``error_type: auth_error``), not exceptions; the caller shows
them. A broken or missing socket is a ``GreetdError``.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import threading

# A response larger than this is not a login prompt; refuse it rather than let
# a broken service ask us to allocate without bound.
MAX_MESSAGE_BYTES = 1024 * 1024


class GreetdError(Exception):
    """The greetd connection failed or carried something unreadable."""


def encode_message(message: dict) -> bytes:
    """Frame one JSON object the way greetd expects it."""
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return struct.pack("<I", len(body)) + body


def _read_exact(sock: socket.socket, count: int) -> bytes:
    chunks: list[bytes] = []
    remaining = count
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise GreetdError("the login service closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_message(sock: socket.socket) -> dict:
    """Read and decode one length-prefixed JSON object."""
    header = _read_exact(sock, 4)
    (size,) = struct.unpack("<I", header)
    if size == 0:
        raise GreetdError("the login service sent an empty message")
    if size > MAX_MESSAGE_BYTES:
        raise GreetdError(f"the login service sent an oversized message ({size} bytes)")
    body = _read_exact(sock, size)
    try:
        value = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GreetdError(f"the login service sent invalid JSON: {error}") from error
    if not isinstance(value, dict):
        raise GreetdError("the login service sent something that is not an object")
    return value


class GreetdClient:
    """One connection to greetd, opened lazily and reused between requests."""

    def __init__(
        self,
        path: str | None = None,
        *,
        sock: socket.socket | None = None,
    ) -> None:
        self.path = path if path is not None else os.environ.get("GREETD_SOCK", "")
        self._sock = sock
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _connect_locked(self) -> socket.socket:
        if self._sock is not None:
            return self._sock
        if not self.path:
            raise GreetdError("GREETD_SOCK is not set; this is not a greetd session")
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.connect(self.path)
        except OSError as error:
            connection.close()
            raise GreetdError(f"could not reach the login service: {error}") from error
        self._sock = connection
        return connection

    def request(self, message: dict) -> dict:
        """Send one request and wait for its response."""
        with self._lock:
            connection = self._connect_locked()
            try:
                connection.sendall(encode_message(message))
                response = read_message(connection)
            except GreetdError:
                self._close_locked()
                raise
            except OSError as error:
                self._close_locked()
                raise GreetdError(f"the login service connection failed: {error}") from error
            return response

    # ----------------------------------------------------------- requests

    def create_session(self, username: str) -> dict:
        return self.request({"type": "create_session", "username": username})

    def post_auth_message_response(self, response: str | None) -> dict:
        return self.request(
            {"type": "post_auth_message_response", "response": response}
        )

    def start_session(self, command: list[str], environment: list[str]) -> dict:
        return self.request(
            {"type": "start_session", "cmd": list(command), "env": list(environment)}
        )

    def cancel_session(self) -> dict:
        return self.request({"type": "cancel_session"})
