"""
Single-Thread Executor for ExNode Operations
> ExNodeFactory Core

This module provides the MANDATORY single-thread execution pattern.
ALL hardware access MUST go through the executor.

Why this is mandatory:
- USB, serial, and vendor SDKs are commonly non-reentrant
- Deterministic execution is required for safety
- Concurrent device access leads to undefined hardware states
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

_log = logging.getLogger(__name__)

# How long stop() waits for the loop thread to finish its current task before
# giving up on a clean shutdown. Module-level so tests can shorten it.
_STOP_JOIN_TIMEOUT_S = 5.0

# Stuck-task watchdog (H-CORE-WATCHDOG).
#
# A task that never returns wedges the one executor thread, and every task queued
# behind it starves. `call()` raises TimeoutError to ITS caller and sets
# `cancelled`, but that only skips tasks that have not STARTED -- a running task
# cannot be reached. Python has no way to kill a thread, so this watchdog does
# not pretend to preempt anything. What it removes is the SILENCE: each caller
# used to see only its own timeout, and nothing anywhere said the executor was
# wedged. The information existed solely as a pattern across unrelated failures.
#
# It touches no hardware, by design. ARCHITECTURE.md section 17 forbids hardware
# access outside the executor thread, and the only sanctioned bypass is E_STOP
# (PRIORITY_AND_SAFETY.md). Breaking a stuck task's blocked I/O would mean
# closing a device handle from this thread, which is recovery rather than
# emergency stop and is therefore not covered -- it needs a documented decision,
# not an assumption. So this reports and does not act.
#: How often the watchdog re-checks the running task.
_WATCHDOG_INTERVAL_S = 5.0
#: Grace on top of the caller's own timeout before a task is called stuck. The
#: caller already stated what "too long" means for its operation via
#: `call(timeout_s=...)`; this only allows for scheduling slop, so no separate
#: per-operation threshold has to be invented or kept in sync.
_WATCHDOG_GRACE_S = 30.0
#: Ceiling for tasks submitted without a timeout (`submit()`), which state no
#: expectation of their own.
_WATCHDOG_DEFAULT_CEILING_S = 300.0


@dataclass
class _Task:
    """Internal task representation for the executor queue."""

    fn: Callable[[], Any]
    done: threading.Event
    result: Any = None
    error: BaseException | None = None
    # Set by call() when it gives up waiting (timeout). The loop skips a task
    # flagged this way if it hasn't started yet, so a timed-out command doesn't
    # run later as a stale "ghost" command.
    cancelled: bool = False
    # What the caller considered "too long" (call() only; None for submit()).
    # Recorded so the watchdog can judge a task against its own expectation
    # rather than one global number that fits no operation well.
    timeout_s: float | None = None


class Executor:
    """
    Queue-based executor for running hardware operations on a single thread.

    Usage:
        # From any thread (API handlers, etc.)
        result = executor.call(lambda: driver.do_something(), timeout_s=30)

        # The lambda runs on the executor thread, not the calling thread
    """

    def __init__(self) -> None:
        self._queue: queue.Queue[_Task] = queue.Queue()
        self._running = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Watchdog view of what the loop is doing. Guarded because the watchdog
        # and status callers read it from other threads.
        self._state_lock = threading.Lock()
        self._current: _Task | None = None
        self._current_started_at: float | None = None
        self._reported_stuck: _Task | None = None
        self._watchdog_thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        """Check if the executor is running."""
        return self._running.is_set()

    def is_executor_thread(self) -> bool:
        """
        Return True if the current thread is the executor thread.
        Used by @unit_operation to enforce atomicity (no await, no thread spawning).
        """
        return self._thread is not None and threading.current_thread() is self._thread

    def start(self) -> None:
        """Start the executor on a new daemon thread."""
        if self._running.is_set():
            _log.warning("Executor already running")
            return

        # A previous stop() may have timed out while the loop was mid-task. Starting
        # here would clear _stop (removing that loop's exit condition) and leave two
        # threads pulling one queue against one device, which breaks the single-executor
        # invariant in docs/ARCHITECTURE.md. Refuse instead.
        if self._thread is not None and self._thread.is_alive():
            _log.warning("Executor thread still alive from a previous run; not starting another")
            return

        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="exnode-executor")
        self._thread.start()
        # Guarded like the loop thread above: a watchdog from a previous run can
        # still be inside its interval wait when start() is called again, and
        # spawning a second one would double every wedged-executor message. Same
        # shape as the second-executor-thread bug fixed in L5.
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_loop, daemon=True, name="exnode-executor-watchdog"
            )
            self._watchdog_thread.start()
        _log.info("Executor started")

    def stop(self) -> None:
        """
        Stop the executor gracefully.

        Queues one no-op "wake" task so a loop blocked in ``queue.get`` returns at
        once instead of waiting out its 1s poll; the loop then re-checks ``_stop``
        and exits. That wake task, plus any work still queued behind it, is drained
        here once the loop has exited.
        """
        _log.info("Stopping executor...")
        self._stop.set()

        # Wake a loop blocked in queue.get() so shutdown is prompt.
        self._queue.put(_Task(fn=lambda: None, done=threading.Event()))

        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=_STOP_JOIN_TIMEOUT_S)
            if self._thread.is_alive():
                # Still inside an uninterruptible task. Deliberately leave _running
                # set: reporting "stopped" while the thread is alive is what lets a
                # later start() spawn a SECOND executor thread on the same device.
                # The loop clears _running itself when it finally exits.
                _log.error(
                    "Executor thread still running a task after %.1fs; leaving it to finish "
                    "(is_running stays True until it exits)",
                    _STOP_JOIN_TIMEOUT_S,
                )
                return

        # _run_loop clears this on exit; needed here for stop()-before-start() and
        # for loop-less executors (MainThreadExecutor).
        self._running.clear()
        self._fail_queued_on_stop()
        _log.info("Executor stopped")

    def _fail_queued_on_stop(self) -> None:
        """
        Fail anything left queued at shutdown.

        Without this a caller blocked in ``call()`` waits out its full ``timeout_s``
        (up to several minutes for a unit operation) for work that will never run.
        Distinct from ``MainThreadExecutor.drain_queue``, which *executes* tasks.
        """
        while True:
            try:
                task = self._queue.get_nowait()
            except queue.Empty:
                return
            if not task.done.is_set():
                task.error = RuntimeError("Executor stopped before this task ran")
                task.done.set()

    def health(self) -> dict[str, Any]:
        """What the executor thread is doing, computed from memory only.

        Never touches a device: ARCHITECTURE.md section 17 forbids instantiating
        drivers in status queries, and a health check that can itself block on
        hardware is worthless precisely when the hardware is what has hung.

        ``stuck`` means the running task has outlived the timeout its caller
        stated, plus a grace margin. Every task queued behind it is starving, and
        nothing else in the system reports that: each caller sees only its own
        TimeoutError.
        """
        with self._state_lock:
            task = self._current
            started = self._current_started_at
            reported = self._reported_stuck is not None
        if task is None or started is None:
            return {
                "running": False,
                "stuck": False,
                "running_for_s": None,
                "overdue_by_s": None,
                "queued": self._queue.qsize(),
            }
        elapsed = time.monotonic() - started
        limit = self._stuck_after(task)
        return {
            "running": True,
            "stuck": elapsed > limit,
            "running_for_s": round(elapsed, 1),
            "overdue_by_s": round(elapsed - limit, 1) if elapsed > limit else None,
            "queued": self._queue.qsize(),
            "reported": reported,
        }

    @staticmethod
    def _stuck_after(task: _Task) -> float:
        """How long this particular task may run before it counts as stuck."""
        if task.timeout_s is None:
            return _WATCHDOG_DEFAULT_CEILING_S
        return task.timeout_s + _WATCHDOG_GRACE_S

    def _watchdog_loop(self) -> None:
        """Say once, loudly, when the executor is wedged.

        Reporting only. It cannot free the thread -- Python has no way to kill
        one -- and it must not try to unblock the task by closing a device
        handle, which would be hardware access off the executor thread
        (ARCHITECTURE.md section 17, whose only sanctioned exception is E_STOP).

        Once per episode, not once per tick: an operator who needs this message
        is reading a log that is also filling with the timeouts it explains, and
        repeating it every five seconds would bury them.
        """
        while not self._stop.wait(_WATCHDOG_INTERVAL_S):
            with self._state_lock:
                task = self._current
                started = self._current_started_at
                already = self._reported_stuck
            if task is None or started is None or task is already:
                continue
            elapsed = time.monotonic() - started
            limit = self._stuck_after(task)
            if elapsed <= limit:
                continue
            with self._state_lock:
                if self._current is not task:
                    continue  # finished while we were deciding
                self._reported_stuck = task
            _log.critical(
                "EXECUTOR WEDGED: a task has run %.1fs, past its %.1fs limit. The "
                "executor thread cannot be interrupted, so every one of the %d "
                "queued tasks behind it will time out until this task returns. "
                "Recover by restarting the ExNode process.",
                elapsed,
                limit,
                self._queue.qsize(),
            )

    def submit(self, fn: Callable[[], Any]) -> _Task:
        """Submit a task to the executor queue (non-blocking)."""
        task = _Task(fn=fn, done=threading.Event())
        self._queue.put(task)
        return task

    def call(self, fn: Callable[[], Any], timeout_s: float = 30.0) -> Any:
        """
        Submit a task and wait for its result (blocking).

        Args:
            fn: Callable to execute on executor thread
            timeout_s: Maximum time to wait for result

        Returns:
            Result of the callable

        Raises:
            TimeoutError: If task doesn't complete in time
            Exception: Any exception raised by the callable
        """
        # If caller is already on the executor thread, run directly (reentrancy).
        # Delegates to is_executor_thread() so subclasses that define the executor
        # thread differently stay correct.
        if self.is_executor_thread():
            return fn()

        task = self.submit(fn)
        task.timeout_s = float(timeout_s)

        if not task.done.wait(timeout=float(timeout_s)):
            # Give up waiting, and flag the task so the loop skips it if it is
            # still queued — otherwise it would run later, after the caller was
            # already told it timed out (a stale "ghost" command). A task already
            # running cannot be interrupted; it will still complete.
            task.cancelled = True
            raise TimeoutError(f"Executor call timed out after {timeout_s}s")

        if task.error:
            raise task.error

        return task.result

    def _run_loop(self) -> None:
        """Main executor loop."""
        self._running.set()
        _log.debug("Executor loop started")

        while not self._stop.is_set():
            try:
                task = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue

            if task.cancelled:
                # The caller already timed out and gave up on this task; skip it
                # so a stale command is not executed after the reported timeout.
                _log.warning("Executor: skipped a queued task whose caller had timed out")
                task.done.set()
                continue

            with self._state_lock:
                self._current = task
                self._current_started_at = time.monotonic()
            try:
                task.result = task.fn()
            except BaseException as e:
                task.error = e
                _log.error(f"Executor task error: {e}")
            finally:
                with self._state_lock:
                    if self._reported_stuck is task:
                        _log.warning(
                            "Executor recovered: the stuck task finished after %.1fs",
                            time.monotonic() - (self._current_started_at or time.monotonic()),
                        )
                        self._reported_stuck = None
                    self._current = None
                    self._current_started_at = None
                task.done.set()

        self._running.clear()
        _log.debug("Executor loop exited")


class MainThreadExecutor(Executor):
    """
    Executor that MUST run on the process main thread.

    Use this for:
    - ActiveX/COM components (Windows)
    - Qt/QAxContainer (Windows)
    - Any SDK that requires the main thread

    Some vendor stacks do not merely need a single thread, they need THE main
    thread: a COM control can hang on a call that works perfectly well from
    the thread that owns the process. An ExNode whose driver has that
    constraint installs this executor with ``set_executor`` before serving
    traffic, and gives the main thread to :meth:`run_forever` while HTTP runs
    on a background one (see docs/ARCHITECTURE.md). Which devices have the
    constraint, and why, belongs with those drivers rather than here.

    Two ways to drive it, and they are alternatives:
      * :meth:`run_forever` -- this class owns the main thread and blocks. Use
        it when nothing else needs that thread.
      * :meth:`drain_queue` -- call repeatedly from an event loop that already
        owns the main thread (Qt, say), which runs whatever has queued up.
    """

    def is_executor_thread(self) -> bool:
        """Return True if the current thread is the main (executor) thread."""
        return threading.current_thread().name == "MainThread"

    def start(self) -> None:
        """Start the watchdog only -- NOT a background executor thread.

        Overridden because ``api.lifespan`` calls ``start()`` on whatever
        executor is set, and the inherited version spawns ``exnode-executor``.
        On this class that would put hardware I/O back on a secondary thread,
        silently undoing the one thing it exists for, while every check still
        reported healthy. The main thread must call :meth:`run_forever`.

        The watchdog IS started, so a main-thread task wedged in a vendor call
        is still reported -- which for a COM control is exactly the failure
        this mode is meant to survive.
        """
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_loop, daemon=True, name="exnode-executor-watchdog"
            )
            self._watchdog_thread.start()
        _log.info(
            "MainThreadExecutor: no background thread started; the main thread runs the loop "
            "(run_forever). Hardware I/O stays on the main thread."
        )

    def run_forever(self) -> None:
        """Run the executor loop ON THIS THREAD until :meth:`stop` is called.

        Reuses the shared loop rather than a second copy of it, so main-thread
        mode keeps the same behaviour as the threaded one: tasks abandoned by a
        timed-out caller are skipped instead of running late, and the watchdog
        sees what is in flight.

        No message pump here. COM pumps what it needs while an outbound call is
        in flight, and a driver that waits on its instrument pumps explicitly
        in its own poll loop, which is where the waiting happens. A stack that
        needs the LOOP to pump -- Qt, typically -- wants :meth:`drain_queue`
        from its own event loop instead of this method.
        """
        if threading.current_thread().name != "MainThread":
            raise RuntimeError("MainThreadExecutor.run_forever() must run on the main thread")
        self._stop.clear()
        _log.info("MainThreadExecutor loop running on the main thread")
        self._run_loop()

    def start_on_main_thread(self) -> None:
        """Mark the executor running before the loop starts.

        Called before HTTP serving begins so readiness checks do not see a
        not-yet-running executor during startup. :meth:`run_forever` then takes
        over the thread.
        """
        if threading.current_thread().name != "MainThread":
            raise RuntimeError("MainThreadExecutor must be started on the main thread")
        self._running.set()
        _log.info("MainThreadExecutor initialized on main thread")

    def drain_queue(self) -> None:
        """Process all pending tasks. Call from main thread event loop.

        Skips tasks whose caller already timed out, exactly as the shared loop
        does. Without that a device command runs AFTER its caller was told it
        timed out -- a plate moves, or a method starts, with nobody waiting on
        it and the operator having been told it did not happen.
        """
        while not self._queue.empty():
            try:
                task = self._queue.get_nowait()
            except queue.Empty:
                break

            if task.cancelled:
                _log.warning("Executor: skipped a queued task whose caller had timed out")
                task.done.set()
                continue

            try:
                task.result = task.fn()
            except BaseException as e:
                task.error = e
                _log.error(f"MainThreadExecutor task error: {e}")
            finally:
                task.done.set()

    def call(self, fn: Callable[[], Any], timeout_s: float = 30.0) -> Any:
        """Execute directly if on main thread, otherwise queue and wait."""
        if threading.current_thread().name == "MainThread":
            return fn()
        return super().call(fn, timeout_s)


# Global executor instance
_executor: Executor | None = None


def get_executor() -> Executor:
    """Get the global executor instance."""
    global _executor
    if _executor is None:
        _executor = Executor()
    return _executor


def set_executor(executor: Executor) -> None:
    """Set the global executor instance."""
    global _executor
    _executor = executor
