"""Run the panel's synchronous model work away from the Qt main loop.

Every settings daemon speaks in blocking calls: a pactl snapshot is ~85ms,
a volume write ~20ms. Awaiting any of that on the GUI thread drops frames,
so reads go through run_async (answers marshalled back on the GUI thread)
and writes go through a shared CoalescingWriter (latest value wins, applied
serially on one daemon thread, so a drag can never stack up writes or apply
them out of order).
"""

from __future__ import annotations

import queue
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any, Hashable

from PySide6.QtCore import QObject, QTimer


class _Pump(QObject):
    """Ferries worker results back to the thread that owns the widgets."""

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


def _get_pump() -> _Pump:
    global _pump
    if _pump is None:
        _pump = _Pump()
    return _pump


def run_async(
    work: Callable[[], Any],
    done: Callable[[Any], None] | None = None,
    failed: Callable[[BaseException], None] | None = None,
) -> None:
    """Run `work` off the GUI thread; report back on it."""

    def target() -> None:
        try:
            result = work()
        except BaseException as err:  # noqa: BLE001 - delivered to the panel
            if failed is not None:
                _get_pump().put(failed, err)
        else:
            if done is not None:
                _get_pump().put(done, result)

    threading.Thread(target=target, daemon=True).start()


class CoalescingWriter:
    """Serial background writes where only the latest value per key matters.

    Sliders produce dozens of values a second; the daemon only ever needs the
    newest one, in order. Submissions replace the queued value for their key
    (unless told otherwise) and a single daemon thread applies them one at a
    time, so writes can neither pile up nor land out of order. Completion
    callbacks run back on the GUI thread.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending: dict[Hashable, tuple[Callable[[], None], Callable[[Any], None] | None, Callable[[BaseException], None] | None]] = {}
        self._running = False
        # Created here, on the GUI thread, so the delivery timer always lives
        # where the event loop does no matter which thread submits first.
        self._pump = _get_pump()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="oxide-panel-writes"
        )
        self._thread.start()

    def submit(
        self,
        key: Hashable,
        work: Callable[[], None],
        *,
        coalesce: bool = True,
        done: Callable[[Any], None] | None = None,
        failed: Callable[[BaseException], None] | None = None,
    ) -> None:
        with self._lock:
            if coalesce or key not in self._pending:
                self._pending[key] = (work, done, failed)
            else:
                # A same-key write is already queued behind one in flight;
                # queue this one after it instead of replacing it.
                self._pending[(key, id(work))] = (work, done, failed)
            self._cond.notify()

    def drain(self, timeout: float = 5.0) -> None:
        """Block until every submitted write has finished (tests only)."""
        end = time.monotonic() + timeout
        with self._lock:
            while self._pending or self._running:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("background writes did not finish")
                self._cond.wait(remaining)

    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._pending:
                    self._cond.wait()
                batch = self._pending
                self._pending = {}
                self._running = True
            try:
                for work, done, failed in batch.values():
                    try:
                        work()
                    except Exception as err:  # noqa: BLE001 - reported below
                        if failed is not None:
                            try:
                                self._pump.put(failed, err)
                            except RuntimeError:
                                # No event loop (interpreter teardown): drop it;
                                # the next read shows the truth anyway.
                                traceback.print_exc()
                    else:
                        if done is not None:
                            try:
                                self._pump.put(done, None)
                            except RuntimeError:
                                pass
            finally:
                with self._lock:
                    self._running = False
                    self._cond.notify_all()
