"""
Core Sensor Manager
> ExNodeFactory

The loop mechanics these tests cover used to live inline in
``incubator/service.py``, and the busy-vs-broken tests below were written against
it (H-IN5). They moved here with the logic rather than being rewritten, because
what they encode is a bench finding, not an implementation detail: a dead link
and a busy executor are indistinguishable unless you separate them by exception
TYPE, and getting that wrong leaves an incubator reporting READY for hours with
cells inside.

The incubator's own tests now cover the WIRING -- that it supplies the right
read, recovery handler and cadence -- rather than re-testing the loop.
"""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock

import pytest

from execution_node.core.sensor_manager import (
    ReadDecision,
    SensorHooks,
    SensorLogging,
    SensorManager,
    SensorSchedule,
)


class _Executor:
    """Stands in for the executor, failing every dispatch a chosen way."""

    def __init__(self, raises: BaseException | None = None, reading=None):
        self.raises = raises
        self.reading = reading
        self.calls = 0

    def call(self, fn, timeout_s=None):
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        return self.reading if self.reading is not None else fn()


#: Hooks are grouped in SensorHooks on the real constructor; accepting them as
#: loose kwargs here keeps each test reading as "this stream, with this gate".
_HOOK_NAMES = ("should_read", "on_reading", "on_connection_lost", "publish")


def _manager(monkeypatch, executor, **kwargs) -> SensorManager:
    from execution_node.core import sensor_manager as module

    monkeypatch.setattr(module, "get_executor", lambda: executor)
    kwargs.setdefault("name", "test.sensor")
    kwargs.setdefault("read", lambda: {"temperature_c": 37.0})
    kwargs.setdefault(
        "schedule", SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01, failure_threshold=3)
    )
    kwargs.setdefault("log_manager", MagicMock())
    hooks = {name: kwargs.pop(name) for name in _HOOK_NAMES if name in kwargs}
    if hooks:
        kwargs["hooks"] = SensorHooks(**hooks)
    return SensorManager(**kwargs)


def _spin(manager: SensorManager, iterations: int) -> None:
    """Run the loop body N times without waiting out the poll interval."""
    calls = {"n": 0}
    real_wait = manager._stop.wait

    def fake_wait(_interval):
        calls["n"] += 1
        if calls["n"] >= iterations:
            manager._stop.set()
        return real_wait(0)

    manager._stop.clear()
    manager._stop.wait = fake_wait  # type: ignore[method-assign]
    try:
        thread = threading.Thread(target=manager._loop, daemon=True)
        thread.start()
        thread.join(timeout=5)
        assert not thread.is_alive(), "sensor loop did not exit"
    finally:
        manager._stop.wait = real_wait  # type: ignore[method-assign]
        manager._stop.set()


class TestBusyVersusBroken:
    """A busy executor and a dead link must not look the same (H-IN5).

    The loop this replaced swallowed every exception identically, so a dead TCP
    link looked exactly like a busy executor and the node kept reporting READY
    until the next command failed -- possibly hours later, with cells in the
    machine. They are told apart by exception TYPE, which is race-free where
    inspecting shared state afterwards would not be.
    """

    def test_a_busy_executor_is_not_treated_as_connection_loss(self, monkeypatch):
        """A long operation must not make the watchdog reconnect underneath it.

        TimeoutError means the read NEVER RAN, so it says nothing about the link.
        Counting it would let any operation slower than the threshold trigger a
        reconnect on a perfectly healthy connection -- mid-operation.
        """
        lost = []
        manager = _manager(
            monkeypatch,
            _Executor(raises=TimeoutError("executor busy")),
            on_connection_lost=lambda: lost.append(1),
        )
        _spin(manager, 6)

        assert not lost, (
            "a busy executor was reported as connection loss; a slow operation "
            "would reconnect the link out from under itself"
        )
        assert manager.consecutive_failures == 0

    def test_repeated_driver_failures_declare_connection_loss(self, monkeypatch):
        lost = []
        manager = _manager(
            monkeypatch,
            _Executor(raises=OSError("connection reset by peer")),
            on_connection_lost=lambda: lost.append(1),
        )
        _spin(manager, 3)

        assert lost, "3 consecutive failed reads did not declare connection loss"

    def test_one_failure_short_of_the_threshold_does_not(self, monkeypatch):
        """The threshold exists to ride out a blip; it must actually be applied."""
        lost = []
        manager = _manager(
            monkeypatch,
            _Executor(raises=OSError("blip")),
            on_connection_lost=lambda: lost.append(1),
        )
        _spin(manager, 2)

        assert not lost, "declared connection loss before the threshold was reached"

    def test_a_success_resets_the_failure_count(self, monkeypatch):
        """Occasional blips must never accumulate into a false connection loss.

        The threshold is meant to be CONSECUTIVE. Without a reset on success, one
        failed read today plus one next week plus one the week after eventually
        reconnects a perfectly healthy link, at an arbitrary moment.
        """
        executor = _Executor(raises=OSError("blip"))
        manager = _manager(monkeypatch, executor)
        _spin(manager, 2)
        assert manager.consecutive_failures == 2

        executor.raises = None
        _spin(manager, 1)
        assert manager.consecutive_failures == 0


class TestReadinessGate:
    """A closed gate is a skip, not a failure.

    The incubator's stream outlives individual sessions: a watchdog reconnect
    clears readiness and then tears the driver down to rebuild it. Reads dispatched
    through that window fail by construction, so counting them would let the
    reconnect keep re-declaring the very connection loss that triggered it -- and
    would put sensor traffic on a serial port mid-reopen.
    """

    def test_a_closed_gate_never_dispatches_a_read(self, monkeypatch):
        executor = _Executor(reading={"temperature_c": 37.0})
        manager = _manager(monkeypatch, executor, should_read=lambda: False)
        _spin(manager, 4)
        assert executor.calls == 0, "read the hardware while the gate was closed"

    def test_a_closed_gate_does_not_count_toward_connection_loss(self, monkeypatch):
        lost = []
        manager = _manager(
            monkeypatch,
            _Executor(raises=OSError("no session")),
            should_read=lambda: False,
            on_connection_lost=lambda: lost.append(1),
        )
        _spin(manager, 6)
        assert manager.consecutive_failures == 0
        assert not lost, "a closed gate was reported as connection loss"

    def test_the_stream_resumes_when_the_gate_reopens(self, monkeypatch):
        """A reconnect that succeeds must get its cache back, not a dead stream."""
        open_gate = {"value": False}
        executor = _Executor(reading={"temperature_c": 37.0})
        manager = _manager(monkeypatch, executor, should_read=lambda: open_gate["value"])
        _spin(manager, 2)
        assert manager.latest_reading is None

        open_gate["value"] = True
        _spin(manager, 1)
        assert manager.latest_reading == {"temperature_c": 37.0}

    def test_a_gate_that_raises_skips_rather_than_reading(self, monkeypatch):
        """If we cannot tell whether a session is live, do not touch the device."""

        def explode():
            raise RuntimeError("cannot tell")

        executor = _Executor(reading={"temperature_c": 37.0})
        manager = _manager(monkeypatch, executor, should_read=explode)
        _spin(manager, 3)
        assert executor.calls == 0
        assert manager.consecutive_failures == 0

    def test_no_gate_means_always_read(self, monkeypatch):
        executor = _Executor(reading={"temperature_c": 37.0})
        manager = _manager(monkeypatch, executor)
        _spin(manager, 2)
        assert executor.calls == 2


class TestTwoKindsOfSkip:
    """A skip may or may not invalidate failures already counted.

    The robot arm needs both at once. If the driver is not ready it skips and
    keeps its tally; while a MOTION holds the hardware lock it skips and clears
    it, because it knows exactly why a read would fail and it is not the link.
    Collapsing the two lets failures counted before a move carry across it, so
    one failure afterwards declares the link lost and fires a reconnect just as
    the arm finishes moving -- the hazard the arm's own comment warns about.
    """

    def _accumulate_two_failures(self, monkeypatch, gate):
        executor = _Executor(raises=OSError("blip"))
        manager = _manager(monkeypatch, executor, should_read=lambda: gate["decision"])
        gate["decision"] = ReadDecision.READ
        _spin(manager, 2)
        assert manager.consecutive_failures == 2, "setup: expected two counted failures"
        return manager, executor

    def test_a_plain_skip_preserves_the_tally(self, monkeypatch):
        gate = {}
        manager, _ = self._accumulate_two_failures(monkeypatch, gate)

        gate["decision"] = ReadDecision.SKIP
        _spin(manager, 3)
        assert manager.consecutive_failures == 2, (
            "a plain skip forgot real failures; not knowing why reads would fail "
            "is no reason to forget that they did"
        )

    def test_skip_and_reset_clears_the_tally(self, monkeypatch):
        gate = {}
        manager, _ = self._accumulate_two_failures(monkeypatch, gate)

        gate["decision"] = ReadDecision.SKIP_AND_RESET
        _spin(manager, 1)
        assert manager.consecutive_failures == 0

    def test_reset_stops_a_reconnect_firing_the_moment_motion_ends(self, monkeypatch):
        """The arm's actual hazard, end to end.

        Two failures, then a motion takes the hardware, then the motion ends and
        one more read fails. With the reset that is 1 of 3 and nothing happens.
        Without it, it is the 3rd -- and a reconnect fires on an arm that has just
        stopped moving.
        """
        lost = []
        gate = {"decision": ReadDecision.READ}
        executor = _Executor(raises=OSError("blip"))
        manager = _manager(
            monkeypatch,
            executor,
            should_read=lambda: gate["decision"],
            on_connection_lost=lambda: lost.append(1),
        )
        _spin(manager, 2)  # two failures before the move

        gate["decision"] = ReadDecision.SKIP_AND_RESET  # motion holds the hardware
        _spin(manager, 2)

        gate["decision"] = ReadDecision.READ  # motion done; one more failure
        _spin(manager, 1)

        assert not lost, "declared connection loss one failure after a motion ended"
        assert manager.consecutive_failures == 1

    def test_a_bool_gate_still_works_and_means_plain_skip(self, monkeypatch):
        """Devices with one kind of skip should not have to know about the enum."""
        assert ReadDecision.coerce(True) is ReadDecision.READ
        assert ReadDecision.coerce(False) is ReadDecision.SKIP

        executor = _Executor(reading={"temperature_c": 37.0})
        manager = _manager(monkeypatch, executor, should_read=lambda: True)
        _spin(manager, 2)
        assert executor.calls == 2


class TestReArmingAfterConnectionLoss:
    """How eagerly recovery is re-attempted, made explicit rather than incidental.

    Both ExNodes declare loss the same way and differ only in what happens next,
    and each difference is defensible -- so it is a stated choice per stream, not
    a side effect of where the counter happened to be reset.
    """

    def _manager(self, monkeypatch, *, reset):
        lost = []
        manager = _manager(
            monkeypatch,
            _Executor(raises=OSError("down")),
            schedule=SensorSchedule(
                poll_interval_s=0.01,
                read_timeout_s=0.01,
                failure_threshold=3,
                reset_failures_on_loss=reset,
            ),
            on_connection_lost=lambda: lost.append(1),
        )
        return manager, lost

    def test_re_arming_needs_the_full_threshold_again(self, monkeypatch):
        """The incubator's behaviour: quieter, and a dead link is not re-declared
        on every poll for the rest of the day."""
        manager, lost = self._manager(monkeypatch, reset=True)
        _spin(manager, 3)
        assert len(lost) == 1
        assert manager.consecutive_failures == 0

        _spin(manager, 2)
        assert len(lost) == 1, "re-declared loss before the threshold was reached again"
        _spin(manager, 1)
        assert len(lost) == 2

    def test_not_re_arming_retries_on_the_very_next_failure(self, monkeypatch):
        """The robot arm's behaviour: its recovery has to fight motion for the TCP
        session, so waiting three more polls can mean minutes of a dead link."""
        manager, lost = self._manager(monkeypatch, reset=False)
        _spin(manager, 3)
        assert len(lost) == 1
        assert manager.consecutive_failures == 3, "the tally was cleared despite reset=False"

        _spin(manager, 1)
        assert len(lost) == 2, "did not retry recovery on the next failure"

    def test_a_success_still_clears_the_tally_either_way(self, monkeypatch):
        """Whatever the policy, a working read means the link is not lost."""
        executor = _Executor(raises=OSError("down"))
        manager = _manager(
            monkeypatch,
            executor,
            schedule=SensorSchedule(
                poll_interval_s=0.01,
                read_timeout_s=0.01,
                failure_threshold=3,
                reset_failures_on_loss=False,
            ),
        )
        _spin(manager, 3)
        assert manager.consecutive_failures == 3

        executor.raises = None
        _spin(manager, 1)
        assert manager.consecutive_failures == 0

    def test_re_arming_is_the_default(self):
        assert SensorSchedule(poll_interval_s=1.0, read_timeout_s=1.0).reset_failures_on_loss


class TestReadingCache:
    def test_the_latest_reading_is_cached_for_hardware_free_status(self, monkeypatch):
        manager = _manager(monkeypatch, _Executor(reading={"temperature_c": 37.0}))
        _spin(manager, 1)
        assert manager.latest_reading == {"temperature_c": 37.0}

    def test_a_failed_read_does_not_clobber_the_last_good_one(self, monkeypatch):
        """A stale value beats no value: the UI shows the last known temperature."""
        executor = _Executor(reading={"temperature_c": 37.0})
        manager = _manager(monkeypatch, executor)
        _spin(manager, 1)

        executor.raises = OSError("gone")
        _spin(manager, 1)
        assert manager.latest_reading == {"temperature_c": 37.0}


class TestPublishCadence:
    """Polling and publishing are independent, without a second thread."""

    def _counting_manager(self, monkeypatch, publish_every):
        published = []
        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            schedule=SensorSchedule(
                poll_interval_s=0.01, read_timeout_s=0.01, publish_every=publish_every
            ),
            publish=lambda reading: published.append(reading),
        )
        return manager, published

    def test_publishing_happens_every_nth_reading(self, monkeypatch):
        manager, published = self._counting_manager(monkeypatch, 3)
        _spin(manager, 6)
        assert len(published) == 2, f"expected 2 publishes in 6 readings, got {len(published)}"

    def test_no_publish_callable_means_no_publishing(self, monkeypatch):
        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01, publish_every=1),
        )
        _spin(manager, 3)  # must not raise

    def test_publish_every_none_disables_publishing(self, monkeypatch):
        published = []
        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01, publish_every=None),
            publish=lambda reading: published.append(reading),
        )
        _spin(manager, 5)
        assert published == []

    def test_a_failing_publish_never_stops_the_stream(self, monkeypatch):
        """A broker being down must cost a telemetry message, nothing more."""

        def explode(_reading):
            raise RuntimeError("broker unreachable")

        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01, publish_every=1),
            publish=explode,
        )
        _spin(manager, 3)
        # The stream kept reading despite every publish raising.
        assert manager.latest_reading == {"temperature_c": 37.0}

    def test_the_publish_interval_is_derived_from_the_poll_interval(self):
        schedule = SensorSchedule(poll_interval_s=10.0, read_timeout_s=5.0, publish_every=6)
        assert schedule.publish_interval_s == 60.0
        assert SensorSchedule(poll_interval_s=10.0, read_timeout_s=5.0).publish_interval_s is None


class TestLogTrailShape:
    """The trail an operator reads afterwards is a contract with them.

    An ExNode moving onto this manager must keep writing the line it always
    wrote -- a searchable message and a scannable details format -- rather than
    changing format part-way through its own history.
    """

    def test_the_message_and_details_default_to_the_stream_name_and_reading(self, monkeypatch):
        log = MagicMock()
        manager = _manager(monkeypatch, _Executor(reading={"temperature_c": 37.0}), log_manager=log)
        _spin(manager, 1)
        log.info.assert_called_with("test.sensor", details="{'temperature_c': 37.0}")

    def test_a_stream_can_keep_its_own_message_and_details_format(self, monkeypatch):
        """The robot arm's exact line: message ``telemetry``, details ``joints=...``."""
        log = MagicMock()
        manager = _manager(
            monkeypatch,
            _Executor(reading={"joints": [0.0], "gripper_state": "open"}),
            log_manager=log,
            logging_policy=SensorLogging(
                message="telemetry",
                format_details=lambda r: f"joints={r['joints']} gripper_state={r['gripper_state']}",
            ),
        )
        _spin(manager, 1)
        log.info.assert_called_with("telemetry", details="joints=[0.0] gripper_state=open")

    def test_a_broken_formatter_still_records_the_reading(self, monkeypatch):
        """Losing the row would hide the very reading that shows what changed."""
        log = MagicMock()

        def explode(_reading):
            raise KeyError("gripper_state")

        manager = _manager(
            monkeypatch,
            _Executor(reading={"joints": [0.0]}),
            log_manager=log,
            logging_policy=SensorLogging(format_details=explode),
        )
        _spin(manager, 1)
        assert log.info.called, "a formatter error dropped the reading from the trail"
        assert "joints" in log.info.call_args.kwargs["details"]

    def test_failures_are_recorded_by_default(self, monkeypatch):
        log = MagicMock()
        manager = _manager(monkeypatch, _Executor(raises=OSError("down")), log_manager=log)
        _spin(manager, 2)
        assert log.warning.call_count == 2

    def test_a_fast_stream_can_keep_failures_out_of_the_trail(self, monkeypatch):
        """At a 1 s poll, an hour of downtime is thousands of identical rows."""
        log = MagicMock()
        manager = _manager(
            monkeypatch,
            _Executor(raises=OSError("down")),
            log_manager=log,
            logging_policy=SensorLogging(log_failures=False),
        )
        _spin(manager, 5)
        assert log.warning.call_count == 0, "flooded the log trail on a dead link"

    def test_silencing_failures_does_not_silence_connection_loss(self, monkeypatch):
        """Quieter must not mean the watchdog stops firing."""
        lost = []
        manager = _manager(
            monkeypatch,
            _Executor(raises=OSError("down")),
            log_manager=MagicMock(),
            logging_policy=SensorLogging(log_failures=False),
            on_connection_lost=lambda: lost.append(1),
        )
        _spin(manager, 3)
        assert lost == [1]


class TestHooksAreIsolated:
    def test_a_failing_on_reading_hook_never_stops_the_stream(self, monkeypatch):
        """A secondary poll failing must not take the primary one down with it."""

        def explode(_reading, _tick):
            raise RuntimeError("atmosphere read failed")

        manager = _manager(
            monkeypatch, _Executor(reading={"temperature_c": 37.0}), on_reading=explode
        )
        _spin(manager, 3)
        assert manager.latest_reading == {"temperature_c": 37.0}

    def test_the_hook_sees_a_monotonic_tick(self, monkeypatch):
        """Callers key their slower cadences off it, so it must not restart."""
        ticks = []
        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            on_reading=lambda _r, tick: ticks.append(tick),
        )
        _spin(manager, 4)
        assert ticks == [1, 2, 3, 4]


class TestEmergencyStopMustNotWait:
    """A P0 stop cannot block on a P3 thread.

    The robot arm's E-stop calls into the sensor stream on its way to cutting
    power. Its own read can take as long as its timeout, so a stop that joined
    would put that delay in front of the emergency action -- inverting the
    priority order the executor exists to enforce.
    """

    def _slow_manager(self, monkeypatch):
        release = threading.Event()

        class _Slow:
            def call(self, _fn, timeout_s=None):
                release.wait(timeout=5)
                return {"temperature_c": 37.0}

        manager = _manager(
            monkeypatch,
            _Slow(),
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01, join_timeout_s=2.0),
        )
        return manager, release

    def test_a_non_joining_stop_returns_without_waiting_out_a_read(self, monkeypatch):
        manager, release = self._slow_manager(monkeypatch)
        manager.start()
        try:
            started = time.monotonic()
            manager.stop(join=False)
            elapsed = time.monotonic() - started
            assert elapsed < 0.5, f"stop(join=False) waited {elapsed:.2f}s on an emergency path"
        finally:
            release.set()
            manager.stop()

    def test_a_non_joining_stop_still_stops_the_stream(self, monkeypatch):
        """Signalling is what stops it; the join only makes that observable."""
        executor = _Executor(reading={"temperature_c": 37.0})
        manager = _manager(
            monkeypatch,
            executor,
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01),
        )
        manager.start()
        manager.stop(join=False)
        for _ in range(50):
            if not manager.is_running:
                break
            time.sleep(0.02)
        assert not manager.is_running, "the stream was still polling after stop(join=False)"

    def test_the_default_stop_still_joins(self, monkeypatch):
        """Ordinary teardown wants the thread provably gone before returning."""
        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01),
        )
        manager.start()
        manager.stop()
        assert not manager.is_running
        assert manager._thread is None


class TestRestartAfterStop:
    """Stop-then-start must leave the stream POLLING.

    A thread being alive is not the stream running: after a stop it lingers until
    its current read finishes. Treating that as "already running" returns early
    with the stop flag still set, the lingering thread exits, and nothing polls --
    a node that has silently stopped watching its own device. Reconnect paths
    call stop-then-start, so this window is reachable.
    """

    def _manager_with_slow_read(self, monkeypatch, release):
        class _Slow:
            def __init__(self):
                self.calls = 0

            def call(self, _fn, timeout_s=None):
                self.calls += 1
                release.wait(timeout=5)
                return {"temperature_c": 37.0}

        executor = _Slow()
        manager = _manager(
            monkeypatch,
            executor,
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01, join_timeout_s=2.0),
        )
        return manager, executor

    def test_start_after_a_non_joining_stop_leaves_the_stream_running(self, monkeypatch):
        release = threading.Event()
        manager, _executor = self._manager_with_slow_read(monkeypatch, release)
        manager.start()
        try:
            # Stop without waiting, then immediately restart while the old thread
            # is still parked in its read -- the reconnect sequence.
            manager.stop(join=False)
            release.set()
            manager.start()

            assert manager.is_running, "no thread is polling after stop-then-start"
            assert not manager._stop.is_set(), (
                "the stop flag survived start(): the running thread will exit and "
                "nothing will poll the device"
            )
        finally:
            release.set()
            manager.stop()

    def test_restarting_does_not_leave_two_loops_on_one_device(self, monkeypatch):
        """Two loops would double the traffic on a single-cable device."""
        release = threading.Event()
        manager, _executor = self._manager_with_slow_read(monkeypatch, release)
        manager.start()
        first = manager._thread
        try:
            manager.stop(join=False)
            release.set()
            manager.start()
            assert manager._thread is not first
            for _ in range(50):
                if not first.is_alive():
                    break
                time.sleep(0.02)
            assert not first.is_alive(), "the previous sensor loop is still running"
        finally:
            release.set()
            manager.stop()


class TestLifecycle:
    def test_start_is_idempotent(self, monkeypatch):
        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            schedule=SensorSchedule(poll_interval_s=5.0, read_timeout_s=0.01),
        )
        manager.start()
        first = manager._thread
        manager.start()
        try:
            assert manager._thread is first, "a second start() spawned another thread"
        finally:
            manager.stop()

    def test_stop_joins_the_thread(self, monkeypatch):
        manager = _manager(
            monkeypatch,
            _Executor(reading={"temperature_c": 37.0}),
            schedule=SensorSchedule(poll_interval_s=0.01, read_timeout_s=0.01),
        )
        manager.start()
        manager.stop()
        assert not manager.is_running

    def test_stop_before_start_is_harmless(self, monkeypatch):
        _manager(monkeypatch, _Executor()).stop()


def _failing_manager(monkeypatch, threshold, lost):
    return _manager(
        monkeypatch,
        _Executor(raises=OSError("down")),
        schedule=SensorSchedule(
            poll_interval_s=0.01, read_timeout_s=0.01, failure_threshold=threshold
        ),
        on_connection_lost=lambda: lost.append(1),
    )


# Only thresholds above 1: _spin always runs at least one iteration, so
# "one short of the threshold" is not expressible for a threshold of 1.
# That case is covered on its own below.
@pytest.mark.parametrize("threshold", [2, 3, 5])
def test_the_threshold_is_honoured_exactly(monkeypatch, threshold):
    lost = []
    manager = _failing_manager(monkeypatch, threshold, lost)

    _spin(manager, threshold - 1)
    assert not lost, f"fired before {threshold} failures"
    _spin(manager, 1)
    assert lost, f"did not fire at {threshold} failures"


def test_a_threshold_of_one_fires_on_the_first_failure(monkeypatch):
    """No tolerance for a blip -- valid config, so it must behave exactly."""
    lost = []
    manager = _failing_manager(monkeypatch, 1, lost)
    _spin(manager, 1)
    assert lost == [1]
