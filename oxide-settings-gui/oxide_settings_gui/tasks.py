"""Run the model's synchronous work away from the GTK main loop."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from gi.repository import GLib


def run_async(
    work: Callable[[], Any],
    done: Callable[[Any], None],
    failed: Callable[[BaseException], None],
) -> None:
    """Run ``work`` on a thread and deliver the result on the GTK loop.

    Every service call in ``oxide_settings`` is synchronous. That is right for
    the CLI and wrong for a window, so pages hand their reads and writes here
    and come back through ``idle_add``.
    """

    def deliver(callback: Callable[[Any], None], value: Any) -> bool:
        callback(value)
        return False

    def target() -> None:
        try:
            result = work()
        except BaseException as err:  # noqa: BLE001 - delivered to the window
            GLib.idle_add(deliver, failed, err)
        else:
            GLib.idle_add(deliver, done, result)

    threading.Thread(target=target, daemon=True).start()


def error_text(err: BaseException) -> str:
    message = str(err) or err.__class__.__name__
    if err.__class__.__name__ == "ServiceUnavailable":
        return f"{message}\nThe service is not running or not installed."
    return message
