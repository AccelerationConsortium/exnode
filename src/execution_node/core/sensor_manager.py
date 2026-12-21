"""
Sensor Manager
> ExNodeFactory Core

Schedules background sensor reads so they can never interfere with the work the
device is actually there to do. Sensors are OBSERVERS: a read may be delayed or
skipped, and must never block a unit operation (docs/SENSOR_PIPELINE.md).

That constraint is sharper than it sounds on a serial device. It has ONE
cable, a long operation can occupy it for minutes, and a temperature read can
take several round trips. So a read is dispatched through the executor with a
short timeout and is expected to be skipped whenever the executor is busy.

Two jobs, and the second is the one that is easy to overlook
-----------------------------------------------------------
1. **Fill the cache.** ``/status`` and ``/access_state`` must never touch
   hardware, so the values they report come from here. That is what lets a UI
   poll every two seconds against a device on a 9600-baud line.

2. **Notice the device has died.** An incubation runs for hours with no traffic,
   so a dead link would otherwise leave the node answering READY indefinitely --
   the caller finding out only when the next command fails, possibly hours later
   and possibly with cells inside. Consecutive read FAILURES are what reveal it.

Telling "busy" from "broken" is done by exception TYPE, which is race-free where
inspecting shared state afterwards would not be:

    TimeoutError   the read never ran; the executor is mid-operation. Says
                   nothing about the link, so it must NOT count toward
                   connection loss -- otherwise a long transfer would trigger a
                   reconnect underneath itself.
    anything else  the read reached the driver and the driver raised. That is a
                   genuine signal about the link.

Observers, not controllers
--------------------------
This manager NEVER touches a device and never changes execution state. It has no
driver reference: every read is dispatched through the executor, and everything
else it does is call a hook the ExNode supplied. That is structural, not a
convention -- there is nothing here to control a device with.

``on_connection_lost`` is a REPORT that reads are not getting through, which is a
fact about the transport rather than a measurement of the process. Per
docs/SENSOR_PIPELINE.md, an ExNode receiving it may correct its OWN state
accounting -- stop advertising READY over a dead socket -- because the alternative
is a node that lies about being usable. What it may not do is act on sensor
VALUES; a reading that suggests the process needs intervention belongs to
workflow-level logic outside the ExNode.

Separate poll and publish schedules
-----------------------------------
Readings are polled often (a cache backing a 2-second UI) and published rarely
(a telemetry stream nobody needs at that rate, over a broker that may be
remote). ``publish_every`` is that ratio, so the two cadences are independent
without a second thread.

This module owns the CADENCE and nothing else about publishing: no message
format, no broker, not even an import of either. The caller passes a ``publish``
callable, so a stream that publishes nowhere simply omits it, and swapping MQTT
for another destination does not touch scheduling. That is what makes telemetry
optional structurally rather than by a flag checked in here.

Extracted from the loop that lived inline in ``incubator/service.py``, then
widened to also carry the robot arm's. Serving both is what forced the sharp
edges into the open: an E-stop must not wait on a P3 thread (``stop(join=False)``),
a skip may or may not invalidate counted failures (:class:`ReadDecision`), and a
1-second stream must not flood the log trail (:class:`SensorLogging`). Each is a
guard one of the two devices already had and would have lost silently.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

from .executor import get_executor

if TYPE_CHECKING:
    from collections.abc import Callable

    from .log_manager import LogManager

_log = logging.getLogger(__name__)


class ReadDecision(Enum):
    """What the readiness gate says about polling right now.

    Two ways of not reading, and they are not interchangeable. The failure tally
    means "the driver was asked and it raised", so what matters is whether the
    reason for skipping also invalidates failures already counted:

    ``SKIP``
        No read, tally untouched. The default: not knowing why reads would fail
        is no reason to forget that they did.
    ``SKIP_AND_RESET``
        No read, tally cleared -- the caller knows exactly why a read would fail
        and it is not the link. The robot arm's case: while a motion holds the
        hardware lock, earlier failures stop being evidence about the connection.
        Without this, failures counted before a move carry across it, so a single
        failure afterwards can declare the link lost and fire a reconnect just as
        the arm finishes moving.

    A gate may return a plain ``bool`` instead -- True is ``READ``, False is
    ``SKIP`` -- which is all a device with one kind of skip needs.
    """

    READ = "read"
    SKIP = "skip"
    SKIP_AND_RESET = "skip_and_reset"

    @classmethod
    def coerce(cls, value: Any) -> ReadDecision:
        """Accept a bool from gates that do not need the distinction."""
        if isinstance(value, cls):
            return value
        return cls.READ if value else cls.SKIP


@dataclass(frozen=True)
class SensorHooks:
    """The device-specific behaviour one stream plugs into the shared loop.

    Every one is optional: a stream with no hooks polls, caches and logs, which is
    the useful minimum. Grouped rather than passed individually because they are
    one idea -- what THIS device needs that the loop cannot know -- and because a
    constructor with nine parameters stops being readable.
    """

    #: Checked BEFORE each read; a falsey answer skips this tick without
    #: dispatching and without counting a failure. This is how a caller says
    #: "there is no live session right now" -- during a reconnect, say, where the
    #: driver is being torn down and rebuilt. Return a :class:`ReadDecision`
    #: instead of a bool to also say whether the skip invalidates failures already
    #: counted. Absent means always read. Raising is treated as ``SKIP``, because a
    #: gate that cannot answer must not be read through.
    should_read: Callable[[], bool | ReadDecision] | None = None
    #: ``(reading, tick)`` after every successful read, for device-specific extras
    #: -- a slower secondary poll, say. Runs off the executor; failures are
    #: swallowed and logged.
    on_reading: Callable[[Any, int], None] | None = None
    #: Called when ``failure_threshold`` consecutive real failures are seen.
    #:
    #: A REPORT, not a command. What it reports is the state of the TRANSPORT --
    #: reads are not getting through -- which is a fact about the node's own
    #: connectivity, not a measurement of the process. The ExNode decides what to
    #: do with it, and docs/SENSOR_PIPELINE.md bounds that: correcting the node's
    #: own state accounting is expected, acting on sensor VALUES is forbidden.
    on_connection_lost: Callable[[], None] | None = None
    #: Sends one reading onward, called every ``schedule.publish_every`` readings.
    #: Absent means this stream publishes nothing. Failures are swallowed and
    #: logged -- a broker is never allowed to break a sensor stream.
    publish: Callable[[Any], None] | None = None


@dataclass(frozen=True)
class SensorLogging:
    """How one stream writes itself to the DB log trail.

    The trail is what operators read after the fact, so its shape is a contract
    with them: a message they search on and a details format they scan. An ExNode
    moving onto this manager keeps the line it has always written rather than
    changing format mid-history.
    """

    #: LogManager message for a successful reading. Defaults to the stream name.
    message: str | None = None
    #: Renders a reading into the ``details`` column.
    format_details: Callable[[Any], str] = str
    #: Whether every FAILED read writes a warning row.
    #:
    #: True: each failure is visible in ``/db/logs``. Suits a slow stream -- the
    #: incubator polls every 10 s, and its inline loop always wrote these.
    #:
    #: False: failures reach the application log only. Suits a fast stream -- the
    #: robot arm polls every second, so a link that is down for an hour would
    #: otherwise write thousands of near-identical rows, which buries the trail it
    #: is supposed to illuminate. Connection loss is still announced at CRITICAL
    #: in the application log, and the recovery handler is still what records the
    #: device's own error state.
    log_failures: bool = True


@dataclass(frozen=True)
class SensorSchedule:
    """Cadences and tolerances for one sensor stream."""

    #: Seconds between read attempts.
    poll_interval_s: float
    #: Executor timeout for a single read. Short on purpose: exceeding it means
    #: the executor is busy, which is a skip rather than an error.
    read_timeout_s: float
    #: Consecutive FAILED reads before the link is declared lost. Reads that
    #: never ran do not count, so this is genuinely consecutive failures of a
    #: read that reached the driver.
    failure_threshold: int = 3
    #: Publish telemetry every Nth successful reading. None disables publishing.
    publish_every: int | None = None
    #: Seconds to wait for the thread to wind down on stop.
    join_timeout_s: float = 2.0
    #: Whether declaring the link lost also clears the tally, which decides how
    #: eagerly recovery is re-attempted once the first attempt finishes.
    #:
    #: True (default): the stream re-arms, so another ``failure_threshold``
    #: failures are needed before recovery is triggered again. Quieter, and it
    #: stops a permanently dead link from re-triggering on every single poll.
    #:
    #: False: the tally stays at or above the threshold, so the FIRST failure
    #: after a recovery attempt finishes triggers another one. Retries harder, at
    #: the cost of hammering a device that is not coming back. The robot arm wants
    #: this -- its recovery has to fight for a TCP session against motion holding
    #: the hardware lock, and giving up for three more polls can mean minutes.
    reset_failures_on_loss: bool = True

    @property
    def publish_interval_s(self) -> float | None:
        """The effective publish cadence, for the message's ``interval`` field."""
        if not self.publish_every:
            return None
        return self.poll_interval_s * self.publish_every


class SensorManager:
    """Polls one sensor stream on a background thread. Start once per session.

    Owns no hardware: every read is dispatched through the executor, which is the
    only component permitted to touch a device.
    """

    def __init__(
        self,
        *,
        name: str,
        read: Callable[[], Any],
        schedule: SensorSchedule,
        log_manager: LogManager,
        logging_policy: SensorLogging | None = None,
        hooks: SensorHooks | None = None,
    ):
        """
        Args:
            name: Thread name and default log message, e.g. ``"incubator.sensor"``.
            read: Runs ON THE EXECUTOR and returns the reading.
            schedule: Cadences and failure tolerance.
            log_manager: Persists each reading and each failure.
            logging_policy: Message, details format and failure verbosity for the
                DB log trail. Defaults keep the stream name as the message and
                ``str(reading)`` as the details.
            hooks: Device-specific behaviour -- gate, extras, recovery, telemetry.
                Omit for a stream that just polls, caches and logs.
        """
        self._name = name
        self._read = read
        self._schedule = schedule
        self._log_manager = log_manager
        self._logging = logging_policy or SensorLogging()
        self._hooks = hooks or SensorHooks()

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: Only ever touched from the sensor thread.
        self._failures = 0
        self._latest: Any = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def latest_reading(self) -> Any:
        """The most recent successful reading, or None. Hardware-free."""
        with self._lock:
            return self._latest

    @property
    def consecutive_failures(self) -> int:
        return self._failures

    def start(self) -> None:
        """Start polling. Idempotent -- a second call while running is a no-op.

        A thread being ALIVE is not the same as the stream running. After a stop
        the thread lingers until it finishes its current read, and treating that
        as "already running" would return early while the stop flag was still
        set: the lingering thread then exits and NOTHING polls, with no error
        anywhere. Reconnect paths call stop-then-start, so that window is
        reachable -- and the failure mode is a node that has silently stopped
        watching its own device. Hence the check is "running AND not stopping",
        and a stopping thread is waited out before a fresh one is started.
        """
        if self.is_running and not self._stop.is_set():
            return
        stopping = self._thread
        if stopping is not None and stopping.is_alive():
            stopping.join(timeout=self._schedule.join_timeout_s)
        self._stop.clear()
        self._failures = 0
        self._thread = threading.Thread(target=self._loop, name=self._name, daemon=True)
        self._thread.start()

    def stop(self, *, join: bool = True) -> None:
        """Stop polling.

        Args:
            join: Wait up to ``schedule.join_timeout_s`` for the thread to wind
                down. Pass **False from an emergency path**: a P0 stop bypasses
                the executor queue precisely so it does not wait on anything, and
                a P3 read already in flight can take as long as its own timeout.
                Making an E-stop block on telemetry inverts the priority order
                the whole executor design exists to enforce
                (docs/PRIORITY_AND_SAFETY.md).

        Signalling is what actually stops the stream; the join only makes the
        wind-down observable. The thread is a daemon and exits on its own either
        way, so skipping the join costs nothing but the guarantee that it is gone
        by the time this returns. The reference is kept when not joining, so a
        later ``start`` can wait out a still-stopping thread instead of running
        two loops over the same device.
        """
        self._stop.set()
        thread = self._thread
        if not join:
            return
        if thread is not None:
            thread.join(timeout=self._schedule.join_timeout_s)
        self._thread = None

    # ------------------------------------------------------------------
    # The loop
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        executor = get_executor()
        tick = 0
        while not self._stop.is_set():
            decision = self._gate_decision()
            if decision is not ReadDecision.READ:
                if decision is ReadDecision.SKIP_AND_RESET:
                    self._failures = 0
                self._stop.wait(self._schedule.poll_interval_s)
                continue
            try:
                reading = executor.call(self._read, timeout_s=self._schedule.read_timeout_s)
            except TimeoutError:
                # The read never ran: a unit operation holds the executor.
                # "Device busy", not "connection lost".
                self._failures = 0
                _log.debug("%s skipped: executor busy (the read did not run)", self._name)
            except Exception as exc:
                self._record_failure(exc)
            else:
                tick += 1
                self._record_reading(reading, tick)
            self._stop.wait(self._schedule.poll_interval_s)

    def _gate_decision(self) -> ReadDecision:
        """Whether there is a live session to read from, and how to treat a skip.

        A closed gate is never a failure: the failure count means "the driver was
        asked and it raised", and a caller that knows there is no session has not
        learned anything about the link. Counting these would make a reconnect --
        which necessarily tears the driver down -- look like the very connection
        loss that triggered it. See :class:`ReadDecision` for why a skip comes in
        two flavours.
        """
        if self._hooks.should_read is None:
            return ReadDecision.READ
        try:
            return ReadDecision.coerce(self._hooks.should_read())
        except Exception as exc:
            _log.warning("%s: readiness gate raised, skipping the read: %s", self._name, exc)
            return ReadDecision.SKIP

    def _record_reading(self, reading: Any, tick: int) -> None:
        with self._lock:
            self._latest = reading
        self._failures = 0
        self._log_manager.info(
            self._logging.message or self._name,
            details=self._safe_details(reading),
        )

        # Device-specific extras and telemetry are both best-effort: a P3 stream
        # must not die because a secondary read or a broker misbehaved, and it
        # must not fail silently either.
        if self._hooks.on_reading is not None:
            self._guarded(lambda: self._hooks.on_reading(reading, tick), "on_reading hook")
        if self._should_publish(tick):
            self._guarded(lambda: self._hooks.publish(reading), "telemetry publish")

    def _safe_details(self, reading: Any) -> str:
        """Render a reading for the log trail; a bad formatter must not lose it.

        Falling back to ``repr`` keeps the reading in the trail even if a custom
        formatter assumed a shape the driver stopped returning -- losing the row
        would hide the very reading that shows what changed.
        """
        try:
            return self._logging.format_details(reading)
        except Exception as exc:
            _log.warning("%s: log details formatter raised: %s", self._name, exc)
            return repr(reading)

    def _record_failure(self, exc: Exception) -> None:
        self._failures += 1
        if self._logging.log_failures:
            self._log_manager.warning(
                f"{self._name} failed",
                details=f"{exc} (consecutive={self._failures})",
            )
        else:
            _log.debug("%s failed: %s (consecutive=%d)", self._name, exc, self._failures)
        if self._failures < self._schedule.failure_threshold:
            return
        _log.critical(
            "%s: %d consecutive failed reads -- declaring the connection lost",
            self._name,
            self._failures,
        )
        if self._schedule.reset_failures_on_loss:
            self._failures = 0
        if self._hooks.on_connection_lost is not None:
            self._guarded(self._hooks.on_connection_lost, "connection-loss handler")

    def _should_publish(self, tick: int) -> bool:
        every = self._schedule.publish_every
        return bool(every) and self._hooks.publish is not None and tick % every == 0

    def _guarded(self, action: Callable[[], Any], what: str) -> None:
        """Run a callback whose failure must not stop the stream, but must be seen."""
        try:
            action()
        except Exception as exc:
            _log.warning("%s: %s raised: %s", self._name, what, exc)
            self._log_manager.warning(f"{self._name} {what} failed", details=str(exc))
