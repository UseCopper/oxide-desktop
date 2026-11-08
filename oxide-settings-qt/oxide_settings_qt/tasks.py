"""Run the model's synchronous work away from the Qt main loop."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer


class _Pump(QObject):
    def __init__(self) -> None:
        super().__init__()
        self._queue: queue.Queue[tuple[Callable[[Any], None], Any]] = queue.Queue()
        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def put(self, callback: Callable[[Any], None], value: Any) -> None:
        self._queue.put((callback, value))

    def _poll(self) -> None:
        while True:
            try:
                callback, value = self._queue.get_nowait()
            except queue.Empty:
                return
            callback(value)


_pump: _Pump | None = None


def run_async(
    work: Callable[[], Any],
    done: Callable[[Any], None],
    failed: Callable[[BaseException], None],
) -> None:
    global _pump
    if _pump is None:
        _pump = _Pump()

    def target() -> None:
        try:
            result = work()
        except BaseException as err:  # noqa: BLE001 - delivered to the window
            _pump.put(failed, err)  # type: ignore[union-attr]
        else:
            _pump.put(done, result)  # type: ignore[union-attr]

    threading.Thread(target=target, daemon=True).start()


def error_text(err: BaseException) -> str:
    message = str(err) or err.__class__.__name__
    if err.__class__.__name__ == "ServiceUnavailable":
        return f"{message}\nThe service is not running or not installed."
    return message
