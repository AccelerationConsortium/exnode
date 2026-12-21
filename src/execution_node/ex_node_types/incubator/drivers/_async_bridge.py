"""Run coroutines from the executor thread on a dedicated background loop.

The Scila driver wraps an async SDK (pylabrobot) but is called from the ExNode's
single synchronous executor thread, so it needs an event loop of its own to
submit work to. The bridge lives here, apart from the driver, so a future driver
over another async SDK reuses it instead of writing a second copy.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent import futures
from typing import Any

LOOP_START_TIMEOUT_S = 5.0
LOOP_JOIN_TIMEOUT_S = 5.0


class AsyncLoopBridge:
    """A background event loop plus the thread running it.

    ``label`` names the stack in error messages (e.g. "scila") so a failure
    still says which SDK could not be reached.
    """

    def __init__(self, label: str, thread_name: str) -> None:
        self._label = label
        self._thread_name = thread_name
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        """The running loop, or None when the bridge is not started."""
        return self._loop

    @loop.setter
    def loop(self, value: asyncio.AbstractEventLoop | None) -> None:
        """Substitute the loop directly.

        Normal lifecycle goes through :meth:`start` / :meth:`stop`; this exists
        for the owning driver and its tests to stand a loop in or clear one --
        several driver paths only test ``loop is not None`` to decide whether the
        async half of an operation can run at all.
        """
        self._loop = value

    def start(self) -> None:
        """Start the loop thread. Idempotent."""
        if self._loop is not None:
            return
        ready = threading.Event()

        def _run() -> None:
            loop = asyncio.new_event_loop()
            self._loop = loop
            asyncio.set_event_loop(loop)
            ready.set()
            try:
                loop.run_forever()
            finally:
                loop.close()

        self._thread = threading.Thread(target=_run, name=self._thread_name, daemon=True)
        self._thread.start()
        if not ready.wait(timeout=LOOP_START_TIMEOUT_S):
            raise RuntimeError(f"{self._label} asyncio loop failed to start")

    def stop(self) -> None:
        """Stop the loop and join its thread. Safe to call twice, or on a dead loop.

        References are cleared *before* the loop is told to stop, so a second
        caller arriving mid-shutdown sees "already stopped" rather than acting on
        a loop that is going away. ``is_running`` is checked and RuntimeError
        swallowed because a loop that already stopped raises on ``call_soon_
        threadsafe`` -- a teardown path must not fail because teardown already
        happened.
        """
        loop = self._loop
        thread = self._thread
        self._loop = None
        self._thread = None
        if loop is None:
            return
        try:
            if loop.is_running():
                loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:  # already stopped or closed
            pass
        if thread is not None:
            thread.join(timeout=LOOP_JOIN_TIMEOUT_S)

    def run(self, coro: Any, timeout_s: float) -> Any:
        """Submit ``coro`` to the loop and block for its result.

        On timeout the coroutine is CANCELLED before the error propagates. This
        is not tidiness: an abandoned SiLA command stays parked on the loop
        holding the interface's single-command lock, and every later command then
        fails with "can't send multiple commands at the same time" even though
        this one was already reported as failed.
        """
        loop = self._loop
        if loop is None:
            raise RuntimeError(f"{self._label} asyncio loop not running; call initialize() first")
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return future.result(timeout=timeout_s)
        except futures.TimeoutError:
            future.cancel()
            raise
