"""
Incubator driver behaviour (PLR_inheco / mock)
> ExNodeFactory

Driver-level regression tests:

- ``_run_coro`` must cancel a timed-out coroutine so pylabrobot's SiLA
  single-command lock is released. For observable commands (open/close/load)
  the coroutine parks on ``await fut`` *holding* that lock; abandoning it wedges
  every later command with "can't send multiple commands at the same time".

- ``get_status`` must serve in-memory state only — no live device I/O. It runs
  off the executor thread (the /status handler calls it via ``asyncio.to_thread``),
  so issuing device commands there would contend with a unit operation running
  on the executor over the same connection. Live readings reach status through
  the service-layer climate cache, refreshed on the executor.
"""

from __future__ import annotations

import asyncio
import time
from concurrent import futures
from unittest.mock import MagicMock

import pytest

from execution_node.ex_node_types.incubator.constants import (
    MAX_SETPOINT_C,
    MIN_SETPOINT_C,
    STATE_ERROR,
    STATE_READY,
)
from execution_node.ex_node_types.incubator.drivers.PLR_inheco import InhecoDriver
from execution_node.ex_node_types.incubator.errors import IncubatorOperationalError


@pytest.fixture
def scila_driver():
    drv = InhecoDriver(default_timeout_s=5.0, scila_ip="127.0.0.1")
    drv._start_loop()
    try:
        yield drv
    finally:
        drv._stop_loop()


class TestRunCoroTimeout:
    def test_timeout_cancels_coroutine_and_releases_lock(self, scila_driver):
        # A lock + a never-resolving wait, both bound to the driver's own loop —
        # a faithful stand-in for the SiLA interface parked on ``await fut`` while
        # holding ``_making_request``.
        shared: dict[str, asyncio.Lock] = {}

        async def acquire_and_park() -> None:
            shared["lock"] = asyncio.Lock()
            async with shared["lock"]:
                await asyncio.Event().wait()  # mimics awaiting the device callback

        # The command outlives its (short) timeout, so _run_coro must give up...
        with pytest.raises(futures.TimeoutError):
            scila_driver._run_coro(acquire_and_park(), timeout_s=0.2)

        lock = shared["lock"]
        assert lock.locked()  # sanity: the parked command did take the lock

        # ...and, crucially, cancel the abandoned coroutine so the lock frees up.
        async def locked() -> bool:
            return lock.locked()

        for _ in range(50):
            if not scila_driver._run_coro(locked(), timeout_s=1.0):
                break
            time.sleep(0.02)
        assert not lock.locked(), "SiLA single-command lock stayed held after timeout"

        # A follow-up command now goes through instead of being rejected.
        async def next_command() -> str:
            async with lock:
                return "ok"

        assert scila_driver._run_coro(next_command(), timeout_s=1.0) == "ok"


class TestStatusNoLiveIO:
    def test_plr_get_status_is_in_memory_only_when_ready(self):
        drv = InhecoDriver(scila_ip="127.0.0.1")
        drv.state = STATE_READY
        drv.profile = "default"
        backend = MagicMock()
        drv._backend = backend

        status = drv.get_status()

        # Connected + READY, yet not a single SiLA command is issued.
        for method in (
            "request_status",
            "request_drawer_statuses",
            "measure_temperature",
            "request_target_temperature",
        ):
            getattr(backend, method).assert_not_called()
        assert status["state"] == STATE_READY
        assert status["state_text"] == "READY"
        assert status["driver"] == "inheco"


# =============================================================================
# H-IN1: the E-stop must halt drawer motion, over a path a running command
#        cannot block
# =============================================================================


class TestScilaP0AbortBypassesTheCommandLock:
    """The incubator's version of the robot arm's C-RA-ESTOP-NOPREEMPT.

    pylabrobot's ``InhecoSiLAInterface.send_command`` refuses outright while
    ``_making_request`` is held::

        if self._making_request.locked():
            raise RuntimeError("can't send multiple commands at the same time")

    and an observable command -- open, close, load -- holds that lock parked on
    ``await fut`` for the WHOLE drawer travel. So the one command that exists to
    interrupt a moving drawer is the one that cannot be sent while it is moving.
    These tests pin the bypass: the abort must reach the wire with that lock held.
    """

    ABORT_OK = (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
        '<AbortResponse xmlns="http://sila.coop"><return>'
        "<returnCode>1</returnCode><message>ok</message>"
        "</return></AbortResponse></s:Body></s:Envelope>"
    )
    ABORT_REJECTED = ABORT_OK.replace(
        "<returnCode>1</returnCode><message>ok</message>",
        "<returnCode>9</returnCode><message>Command not implemented</message>",
    )

    def _driver(self, machine_ip="192.0.2.77"):
        import asyncio
        from unittest.mock import MagicMock

        from execution_node.ex_node_types.incubator.drivers.PLR_inheco import InhecoDriver

        driver = InhecoDriver(scila_ip=machine_ip)
        interface = MagicMock()
        interface._machine_ip = machine_ip
        # The real lock, genuinely held, exactly as a drawer move leaves it.
        interface._making_request = asyncio.Lock()
        backend = MagicMock()
        backend._sila_interface = interface
        driver._backend = backend
        return driver, interface

    def _capture(self, monkeypatch, reply):
        """Record the single POST the abort makes, without touching the network."""
        sent = {}

        class _Response:
            def read(self):
                return reply.encode()

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        def fake_urlopen(request, timeout=None):
            sent["url"] = request.full_url
            sent["soap_action"] = request.get_header("Soapaction")
            sent["body"] = request.data.decode()
            sent["timeout"] = timeout
            return _Response()

        monkeypatch.setattr(
            "execution_node.ex_node_types.incubator.drivers.PLR_inheco." "urllib.request.urlopen",
            fake_urlopen,
        )
        return sent

    def test_abort_is_sent_while_a_drawer_command_holds_the_lock(self, monkeypatch):
        pytest.importorskip("pylabrobot.storage.inheco.scila.soap")
        driver, interface = self._driver()
        sent = self._capture(monkeypatch, self.ABORT_OK)

        # Hold the lock the way an in-flight open_drawer does.
        loop = __import__("asyncio").new_event_loop()
        try:
            loop.run_until_complete(interface._making_request.acquire())
            assert interface._making_request.locked()
            accepted = driver._send_p0_abort()
        finally:
            loop.close()

        assert accepted is True
        assert sent, "no request was made -- the abort never reached the wire"
        assert sent["url"] == "http://192.0.2.77:8080/"
        assert sent["soap_action"] == "http://sila.coop/Abort"
        assert "Abort" in sent["body"]
        # send_command is the path that would have refused; it must not be used.
        interface.send_command.assert_not_called()

    def test_a_rejected_abort_is_reported_as_failure(self, monkeypatch):
        pytest.importorskip("pylabrobot.storage.inheco.scila.soap")
        driver, _ = self._driver()
        self._capture(monkeypatch, self.ABORT_REJECTED)
        assert driver._send_p0_abort() is False

    def test_an_unreachable_device_is_reported_as_failure(self, monkeypatch):
        driver, _ = self._driver()

        def boom(_request, timeout=None):
            raise OSError("connection refused")

        monkeypatch.setattr(
            "execution_node.ex_node_types.incubator.drivers.PLR_inheco." "urllib.request.urlopen",
            boom,
        )
        assert driver._send_p0_abort() is False

    def test_emergency_stop_never_claims_a_mid_travel_halt(self, monkeypatch):
        """Measured on the bench 2026-08-09: the device ACCEPTS Abort (returnCode 2)
        and a drawer already travelling still completes its move before stopping.

        So "Abort accepted" must not be reported in a way that reads as "the drawer
        stopped". An operator who believes a moving drawer has been halted is worse
        off than one told plainly what the stop does and does not do. The bare
        phrase is what the first version of this shipped, which is why the
        assertion below is negative rather than merely checking for a substring.
        """
        from execution_node.ex_node_types.incubator.constants import STATE_E_STOP

        driver, _ = self._driver()
        driver._loop = None  # skip the temperature half; this is about the message

        monkeypatch.setattr(type(driver), "_send_p0_abort", lambda _self: True)
        driver.emergency_stop()
        assert driver.state == STATE_E_STOP
        accepted = driver.last_error
        assert "accepted" in accepted
        assert "completes its current travel" in accepted, (
            f"{accepted!r} does not say a moving drawer finishes its move; on this "
            "hardware it does, and reporting only 'Abort accepted' implies otherwise"
        )

        monkeypatch.setattr(type(driver), "_send_p0_abort", lambda _self: False)
        driver.emergency_stop()
        assert driver.state == STATE_E_STOP
        assert "NOT accepted" in driver.last_error

    def test_abort_precedes_the_temperature_stop(self, monkeypatch):
        """Order matters: the moving drawer is the hazard, heating is not."""
        calls = []
        driver, _ = self._driver()
        monkeypatch.setattr(
            type(driver), "_send_p0_abort", lambda _self: (calls.append("abort"), True)[1]
        )
        driver._loop = object()
        monkeypatch.setattr(
            type(driver),
            "_run_coro",
            lambda _self, _coro, timeout_s=None: calls.append("stop_temperature"),
        )
        driver.emergency_stop()
        assert calls == ["abort", "stop_temperature"], calls

    def test_an_unreadable_reply_is_reported_as_failure(self, monkeypatch):
        """Bias toward 'it did not stop'. Claiming a P0 landed when it may not
        have is the one error worth being wrong about in this direction."""
        driver, _ = self._driver()
        self._capture(monkeypatch, "<html>404 not found</html>")
        assert driver._send_p0_abort() is False

    def test_a_reply_with_no_return_code_is_reported_as_failure(self, monkeypatch):
        pytest.importorskip("pylabrobot.storage.inheco.scila.soap")
        driver, _ = self._driver()
        self._capture(
            monkeypatch,
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
            '<AbortResponse xmlns="http://sila.coop"><return><message>hm</message></return>'
            "</AbortResponse></s:Body></s:Envelope>",
        )
        assert driver._send_p0_abort() is False


# =============================================================================
# H-IN5: a dead link must stop the node claiming READY, and reconnect itself
# =============================================================================


class TestIncubatorConnectionLossWatchdog:
    """What the incubator DOES once the link is declared lost.

    An incubation runs for hours with no traffic between operations, so a dead
    link would otherwise leave the node answering READY indefinitely -- the
    caller finding out only when the next drawer command fails, possibly hours
    later and with cells in the machine.

    The loop mechanics that DETECT it -- busy-vs-broken, failure counting, the
    threshold -- moved to core.SensorManager along with the logic, and are tested
    in tests/test_core_sensor_manager.py. What remains here is incubator-specific:
    the recovery handler's effect, and that a reconnect rebuilds the same session
    rather than a default one.
    """

    def test_the_node_stops_reporting_ready_when_the_link_dies(self, monkeypatch):
        """The half that matters even if the reconnect fails.

        While READY is still set, /status and callers' preconditions both say the
        incubator is usable, so a scheduler dispatches a drawer operation into a
        dead socket. Better visibly broken than invisibly.
        """
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.constants import (
            STATE_DISCONNECTED,
            STATE_ERROR,
        )

        driver = MagicMock()
        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)
        monkeypatch.setattr(svc, "reconnect_incubator", lambda: {"success": False})
        svc._READY.set()
        svc._WATCHDOG_RECONNECTING.clear()

        svc._trigger_watchdog_reconnect()

        assert not svc._READY.is_set(), "still claiming READY on a dead link"
        # DISCONNECTED, not ERROR. STATE_MODEL.md reaches ERROR only via "fault
        # during execution" and forbids automatic recovery FROM error -- so calling
        # a dead link an error would make the reconnect that follows an illegal
        # self-heal, where reconnecting from DISCONNECTED is just connecting.
        assert driver.state == STATE_DISCONNECTED
        assert driver.state != STATE_ERROR
        assert "lost" in driver.last_error, (
            "DISCONNECTED alone reads as 'never connected'; the reason is what "
            "distinguishes a dead link from a device nobody started"
        )

    def test_reconnect_reuses_the_session_parameters(self, monkeypatch):
        """Reconnect must rebuild the SAME session, not a default one.

        Silently reconnecting to a different device or driver would be worse than
        failing: the caller would be talking to hardware it never selected.
        """
        from execution_node.ex_node_types.incubator import service as svc

        calls = []
        monkeypatch.setattr(svc, "_CURRENT_DRIVER_TYPE", "PLR_inheco", raising=False)
        monkeypatch.setattr(svc, "_SESSION_DEVICE_ID", 7, raising=False)
        driver = MagicMock()
        driver.profile = "coldroom"
        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)
        monkeypatch.setattr(
            svc, "initialize", lambda **kwargs: calls.append(kwargs) or {"success": True}
        )

        result = svc.reconnect_incubator()

        assert result["success"] is True
        assert calls == [{"driver": "PLR_inheco", "profile": "coldroom", "device_id": 7}], calls

    def test_reconnect_retries_then_gives_up_without_claiming_success(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc

        attempts = []

        def _boom(**_kwargs):
            attempts.append(1)
            raise OSError("still down")

        monkeypatch.setattr(svc, "_CURRENT_DRIVER_TYPE", "PLR_inheco", raising=False)
        monkeypatch.setattr(svc, "_SESSION_DEVICE_ID", 1, raising=False)
        monkeypatch.setattr(svc, "_DRIVER", MagicMock(), raising=False)
        monkeypatch.setattr(svc, "initialize", _boom)
        monkeypatch.setattr(svc.time, "sleep", lambda _s: None)

        result = svc.reconnect_incubator(max_retries=3)

        assert len(attempts) == 3
        assert result["success"] is False
        assert "3 attempts" in result["message"]

    def test_giving_up_on_recovery_reports_disconnected_not_error(self, monkeypatch):
        """ERROR means recovery is pending. Once retries are exhausted the gate is
        closed and nothing is polling, so nothing will ever retry -- staying ERROR
        would advertise a recovery that is never coming. DISCONNECTED is the honest
        report, and it tells the caller the next step is a fresh initialize.
        """
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.constants import STATE_DISCONNECTED

        status = MagicMock()
        driver = MagicMock()
        monkeypatch.setattr(svc, "_CURRENT_DRIVER_TYPE", "PLR_inheco", raising=False)
        monkeypatch.setattr(svc, "_SESSION_DEVICE_ID", 1, raising=False)
        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)
        monkeypatch.setattr(svc, "_STATUS_MANAGER", status)
        monkeypatch.setattr(svc, "initialize", lambda **_k: (_ for _ in ()).throw(OSError("down")))
        monkeypatch.setattr(svc.time, "sleep", lambda _s: None)
        svc._READY.set()

        result = svc.reconnect_incubator(max_retries=2)

        assert result["success"] is False
        assert driver.state == STATE_DISCONNECTED
        assert not svc._READY.is_set()
        status.disconnected.assert_called_once()

    def test_giving_up_keeps_the_session_parameters_for_a_later_retry(self, monkeypatch):
        """Dropping them would turn a recoverable outage into a re-configuration."""
        from execution_node.ex_node_types.incubator import service as svc

        monkeypatch.setattr(svc, "_CURRENT_DRIVER_TYPE", "PLR_inheco", raising=False)
        monkeypatch.setattr(svc, "_SESSION_DEVICE_ID", 7, raising=False)
        monkeypatch.setattr(svc, "_DRIVER", MagicMock(), raising=False)
        monkeypatch.setattr(svc, "_STATUS_MANAGER", MagicMock())
        monkeypatch.setattr(svc, "initialize", lambda **_k: (_ for _ in ()).throw(OSError("down")))
        monkeypatch.setattr(svc.time, "sleep", lambda _s: None)

        svc.reconnect_incubator(max_retries=1)

        assert svc._CURRENT_DRIVER_TYPE == "PLR_inheco"
        assert svc._SESSION_DEVICE_ID == 7

    def test_no_co2_flow_and_an_empty_reservoir_raise_alarms(self):
        from execution_node.ex_node_types.incubator.atmosphere import evaluate_atmosphere

        result = evaluate_atmosphere(
            co2_flow="NOK",
            liquid_level="Empty",
            valves={"H2O": "Opened", "CO2 Normal": "Opened", "CO2 Boost": "Closed"},
        )
        assert len(result["alarms"]) == 2, result["alarms"]
        assert any("CO2" in a for a in result["alarms"])
        assert any("reservoir" in a for a in result["alarms"])

    def test_healthy_readings_raise_nothing(self):
        from execution_node.ex_node_types.incubator.atmosphere import evaluate_atmosphere

        result = evaluate_atmosphere(co2_flow="OK", liquid_level="Full", valves={})
        assert result["alarms"] == []
        assert result["co2_flow_state"] == "ok"
        assert result["liquid_level_state"] == "ok"

    @pytest.mark.parametrize("value", ["NOK", "nok", "  NoK  "])
    def test_the_fault_word_is_matched_regardless_of_case_or_padding(self, value):
        """The device's exact casing is not a contract worth betting an alarm on."""
        from execution_node.ex_node_types.incubator.atmosphere import classify_co2_flow

        assert classify_co2_flow(value) == "alarm"

    def test_an_unseen_word_is_unknown_rather_than_ok(self):
        """Only FAULT values have been observed on hardware, never healthy ones.

        So classification alarms on known-bad, and anything unrecognised must be
        reported as UNKNOWN -- not quietly folded into OK, which would hide a
        fault word nobody has seen yet, and not treated as an alarm, which would
        cry wolf on a healthy word nobody has seen yet.
        """
        from execution_node.ex_node_types.incubator.atmosphere import evaluate_atmosphere

        result = evaluate_atmosphere(co2_flow="Standby", liquid_level="Quarter")
        assert result["co2_flow_state"] == "unknown"
        assert result["alarms"] == []
        assert result["unrecognised"], "an unseen value must be reported so the vocabulary grows"

    def test_valves_never_raise_an_alarm_by_themselves(self):
        """A closed valve is correct when the setpoint is met; an open one when it
        is not. Neither position is a fault on its own."""
        from execution_node.ex_node_types.incubator.atmosphere import evaluate_atmosphere

        for position in ("Opened", "Closed"):
            result = evaluate_atmosphere(
                co2_flow="OK", liquid_level="Full", valves={"H2O": position}
            )
            assert result["alarms"] == [], f"{position} valve raised an alarm"

    def test_missing_readings_are_unknown_not_healthy(self):
        from execution_node.ex_node_types.incubator.atmosphere import evaluate_atmosphere

        result = evaluate_atmosphere()
        assert result["co2_flow_state"] == "unknown"
        assert result["liquid_level_state"] == "unknown"
        assert result["alarms"] == []


class TestIncubatorSensorStreamWiring:
    """What this ExNode supplies to core.SensorManager.

    The loop itself is tested in tests/test_core_sensor_manager.py. These pin the
    incubator's half of the contract, which the loop cannot check for itself.
    """

    def test_the_stream_is_gated_on_a_live_ready_session(self, monkeypatch):
        """The gate is what keeps the stream off the port during a reconnect.

        A watchdog reconnect clears READY and then runs ``initialize`` repeatedly,
        tearing the driver down and rebuilding it. Without the gate every read in
        that window is dispatched at a serial port being closed and reopened, and
        every one fails -- so the failure count would keep re-declaring the
        connection lost while the reconnect was still working on it.
        """
        from execution_node.ex_node_types.incubator import service as svc

        monkeypatch.setattr(svc, "_DRIVER", MagicMock(), raising=False)
        svc._READY.set()
        assert svc._sensor_gate() is True

        svc._READY.clear()
        assert svc._sensor_gate() is False, "polled a session that is not READY"

        svc._READY.set()
        monkeypatch.setattr(svc, "_DRIVER", None, raising=False)
        assert svc._sensor_gate() is False, "polled with no driver"

    def test_the_read_refuses_rather_than_returning_a_fake_reading(self, monkeypatch):
        """Losing the driver between the gate and the read must not cache a lie."""
        from execution_node.ex_node_types.incubator import service as svc

        monkeypatch.setattr(svc, "_DRIVER", None, raising=False)
        with pytest.raises(RuntimeError):
            svc._read_environment_for_sensor()

    def test_atmosphere_is_polled_on_its_own_slower_cadence(self, monkeypatch):
        """Reading the gas/water subsystem every tick would spend the serial line
        on a value that changes over minutes."""
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.constants import ATMOSPHERE_POLL_EVERY

        polls = []
        monkeypatch.setattr(svc, "_DRIVER", MagicMock(), raising=False)
        monkeypatch.setattr(svc, "_poll_atmosphere", lambda *_a: polls.append(1))
        monkeypatch.setattr(svc, "get_executor", MagicMock())

        for tick in range(1, ATMOSPHERE_POLL_EVERY + 1):
            svc._on_sensor_reading({"temperature_c": 37.0}, tick)

        assert len(polls) == 1, f"expected 1 atmosphere poll in {ATMOSPHERE_POLL_EVERY} ticks"

    def test_a_reading_reaches_the_cache_that_status_serves(self, monkeypatch):
        """The cache is why /status never touches hardware."""
        from execution_node.ex_node_types.incubator import service as svc

        monkeypatch.setattr(svc, "_DRIVER", None, raising=False)
        svc._clear_climate_cache()
        svc._on_sensor_reading({"temperature_c": 37.4}, 1)
        assert svc._climate_snapshot()["temperature_c"] == 37.4

    def test_a_disabled_sink_costs_nothing_not_even_a_db_query(self, monkeypatch):
        """Publishing is off by default, so the default path must be free."""
        from execution_node.ex_node_types.incubator import service as svc

        sink = MagicMock()
        sink.is_enabled = False
        monkeypatch.setattr(svc, "get_mqtt_sink", lambda: sink)
        monkeypatch.setattr(
            svc, "_device_name", lambda: pytest.fail("queried the DB with publishing disabled")
        )

        svc._publish_sensor_reading({"temperature_c": 37.0})

        sink.publish.assert_not_called()

    def test_the_published_message_is_the_full_snapshot_not_one_reading(self, monkeypatch):
        """Atmosphere is polled on a slower cadence, so it is usually absent from
        whichever reading happens to trigger a publish. Publishing that reading
        alone would drop the gas and water state from most messages -- the one
        signal that says a human has to refill something."""
        from execution_node.ex_node_types.incubator import service as svc

        sink = MagicMock()
        sink.is_enabled = True
        monkeypatch.setattr(svc, "get_mqtt_sink", lambda: sink)
        monkeypatch.setattr(svc, "_device_name", lambda: "scila-1")
        monkeypatch.setattr(svc, "_device_location", lambda: "Bench 2")
        monkeypatch.setattr(svc, "_CURRENT_DRIVER_TYPE", "PLR_inheco", raising=False)
        svc._clear_climate_cache()
        svc._update_climate_cache({"temperature_c": 37.0, "co2_flow": "NOK"})

        # The triggering reading carries no atmosphere -- the snapshot does.
        svc._publish_sensor_reading({"temperature_c": 37.0})

        sink.publish.assert_called_once()
        telemetry = sink.publish.call_args[0][0]
        assert telemetry.client_id == "scila-1"
        assert telemetry.sensor_type == "Scila-Environmental"
        assert telemetry.metadata["co2_flow"] == "NOK"

    def test_drawer_occupancy_is_published_without_touching_the_device(self, monkeypatch):
        """Drawer state belongs in the message, and must come from the Resource
        Manager's memory: a device read here would run on the sensor thread and
        contend with the operations the stream must never disturb."""
        from execution_node.ex_node_types.incubator import service as svc

        manager = MagicMock()
        manager.get_all.return_value = {
            "drawer_1": {"status": "occupied"},
            "drawer_2": {"status": "available"},
        }
        sink = MagicMock()
        sink.is_enabled = True
        monkeypatch.setattr(svc, "_RESOURCE_MANAGER", manager, raising=False)
        monkeypatch.setattr(svc, "get_mqtt_sink", lambda: sink)
        monkeypatch.setattr(svc, "_device_name", lambda: "scila")
        monkeypatch.setattr(svc, "_device_location", lambda: None)
        monkeypatch.setattr(svc, "_CURRENT_DRIVER_TYPE", "PLR_inheco", raising=False)
        monkeypatch.setattr(svc, "_DRIVER", None, raising=False)  # no driver: proves no device read
        svc._clear_climate_cache()
        svc._update_climate_cache({"temperature_c": 37.0})

        svc._publish_sensor_reading({"temperature_c": 37.0})

        telemetry = sink.publish.call_args[0][0]
        assert telemetry.metadata["drawers"] == {
            "drawer_1": "occupied",
            "drawer_2": "available",
        }

    def test_occupancy_failing_never_breaks_the_stream(self, monkeypatch):
        """Telemetry is best-effort; a resource-manager hiccup must not stop it."""
        from execution_node.ex_node_types.incubator import service as svc

        manager = MagicMock()
        manager.get_all.side_effect = RuntimeError("resource state unavailable")
        monkeypatch.setattr(svc, "_RESOURCE_MANAGER", manager, raising=False)
        assert svc._drawer_occupancy_snapshot() is None

    def test_the_published_interval_matches_the_publish_cadence(self):
        """Not the poll cadence: a consumer uses it to spot a missing reading."""
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.constants import (
            MQTT_PUBLISH_EVERY,
            SENSOR_POLL_INTERVAL_S,
        )

        schedule = svc._sensor_schedule()
        assert schedule.publish_interval_s == SENSOR_POLL_INTERVAL_S * MQTT_PUBLISH_EVERY

    def test_an_unsupported_device_column_is_refused(self):
        """``_device_field`` builds SQL by concatenation, so the whitelist is the
        only thing standing between it and injection if a caller ever varies."""
        from execution_node.ex_node_types.incubator import service as svc

        with pytest.raises(ValueError, match="Unsupported device column"):
            svc._device_field(1, "name; DROP TABLE devices")


class TestIncubatorAtmosphereReporting:
    def test_a_driver_that_cannot_read_it_does_not_claim_it_is_fine(self):
        """The recurring bug this session: a base class optimistically answering a
        question only the driver can answer.

        Returning an empty alarm list from the base would make every driver that
        cannot see the gas subsystem assert the gas subsystem is fine -- and the
        failure being monitored for is silent, so nothing would contradict it.
        """
        from execution_node.ex_node_types.incubator.primitives import IncubatorDriverBase

        base = IncubatorDriverBase.read_atmosphere
        result = base(MagicMock(), timeout_s=1.0)
        assert result is None, (
            "the base driver reported an atmosphere result; None (not monitored) is "
            "the only honest answer from a driver that cannot read the subsystem"
        )

    def test_alarms_are_logged_and_cached(self, monkeypatch, caplog):
        import logging as _logging

        from execution_node.ex_node_types.incubator import service as svc

        cached = {}
        monkeypatch.setattr(svc, "_update_climate_cache", lambda d: cached.update(d))

        class _Executor:
            def call(self, fn, timeout_s=None):
                return fn()

        driver = MagicMock()
        driver.read_atmosphere.return_value = {
            "co2_flow": "NOK",
            "co2_flow_state": "alarm",
            "liquid_level": "Empty",
            "liquid_level_state": "alarm",
            "valves": {"H2O": "Opened"},
            "alarms": ["CO2 flow fault (reported 'NOK')"],
            "unrecognised": [],
        }

        with caplog.at_level(_logging.WARNING):
            svc._poll_atmosphere(_Executor(), driver)

        assert cached["co2_flow"] == "NOK"
        assert cached["atmosphere_alarms"] == ["CO2 flow fault (reported 'NOK')"]
        assert any("ATMOSPHERE ALARM" in r.message for r in caplog.records), (
            "an alarm condition was cached but never logged; the operator has no "
            "reason to open /status unprompted"
        )

    def test_a_none_result_caches_nothing(self, monkeypatch):
        """Not-monitored must not write 'no alarms' into the cache."""
        from execution_node.ex_node_types.incubator import service as svc

        cached = {}
        monkeypatch.setattr(svc, "_update_climate_cache", lambda d: cached.update(d))

        class _Executor:
            def call(self, fn, timeout_s=None):
                return fn()

        driver = MagicMock()
        driver.read_atmosphere.return_value = None
        svc._poll_atmosphere(_Executor(), driver)
        assert cached == {}, f"not-monitored wrote {cached} into the climate cache"

    def test_a_failed_read_does_not_stall_the_loop(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc

        class _Executor:
            def call(self, _fn, timeout_s=None):
                raise OSError("device busy")

        svc._poll_atmosphere(_Executor(), MagicMock())  # must not raise


class TestDoorPositionPolling:
    """The controls page must show the door the Scila reports, not the last command.

    PyLabRobot's ``request_drawer_statuses`` is SiLA ``GetDoorStatus``. It is
    polled on the temperature tick and cached, the same way climate is, so the
    2-second UI poll never opens its own SiLA call.
    """

    def test_the_base_driver_does_not_invent_a_position(self):
        from execution_node.ex_node_types.incubator.primitives import IncubatorDriverBase

        assert IncubatorDriverBase.read_door_positions(MagicMock()) is None

    def test_pylabrobot_reads_get_door_status(self):
        drv = InhecoDriver(scila_ip="127.0.0.1")
        drv.state = STATE_READY
        drv._backend = MagicMock()

        def _run(coro, timeout_s=None):
            close = getattr(coro, "close", None)
            if close is not None:
                close()
            return {1: "Closed", 2: "Opened", 3: "Closed", 4: "Closed"}

        drv._run_coro = _run
        assert drv.read_door_positions() == {1: False, 2: True, 3: False, 4: False}
        drv._backend.request_drawer_statuses.assert_called_once()

    def test_pylabrobot_closes_any_open_drawer_when_several_are_open(self):
        """After Maintenance all four read Opened; closing 3 must close 3, not the lowest."""
        drv = InhecoDriver(scila_ip="127.0.0.1")
        drv.state = STATE_READY
        drv._backend = MagicMock()
        statuses = {1: "Opened", 2: "Opened", 3: "Opened", 4: "Opened"}

        def _run(coro, timeout_s=None):
            close = getattr(coro, "close", None)
            if close is not None:
                close()
            return dict(statuses)

        drv._run_coro = _run
        drv._verify_drawer_status = MagicMock()

        assert drv.close_drawer(3) == 3
        drv._backend.close.assert_called_once_with(3)
        drv._verify_drawer_status.assert_called_once()
        assert drv._verify_drawer_status.call_args.args[:2] == (3, "Closed")

        statuses[3] = "Closed"
        with pytest.raises(IncubatorOperationalError, match="not open"):
            drv.close_drawer(3)

    def test_the_sensor_tick_pulls_the_door_with_every_temperature_reading(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.constants import ATMOSPHERE_POLL_EVERY

        polls = []
        monkeypatch.setattr(svc, "_DRIVER", MagicMock(), raising=False)
        monkeypatch.setattr(svc, "_poll_door_positions", lambda *_a: polls.append(1))
        monkeypatch.setattr(svc, "_poll_atmosphere", lambda *_a: None)
        monkeypatch.setattr(svc, "get_executor", MagicMock())

        for tick in range(1, ATMOSPHERE_POLL_EVERY + 1):
            svc._on_sensor_reading({"temperature_c": 37.0}, tick)

        assert len(polls) == ATMOSPHERE_POLL_EVERY

    def test_a_device_reading_replaces_the_commanded_drawer(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        driver = MockDriver(simulate_delays=False)
        driver.state = STATE_READY
        driver._drawer_open[2] = True
        published: list = []
        monkeypatch.setattr(svc, "_publish_open_drawer", lambda did: published.append(did))
        svc._clear_door_positions()

        class _Executor:
            def call(self, fn, timeout_s=None):
                return fn()

        svc._poll_door_positions(_Executor(), driver)
        assert published == [2]
        assert svc._door_positions_snapshot() == {1: False, 2: True, 3: False, 4: False}
        # Unchanged on the next tick: do not write live-state again.
        svc._poll_door_positions(_Executor(), driver)
        assert published == [2]
        svc._clear_door_positions()

    def test_a_poll_reading_cannot_land_after_a_later_open(self, monkeypatch):
        """The poll used to cache its reading after the executor job returned, so
        a reading taken just before an open_drawer replaced the open's fresher
        one and the panel showed the drawer closed."""
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        driver = MockDriver(simulate_delays=False)
        driver.state = STATE_READY
        monkeypatch.setattr(svc, "_publish_open_drawer", lambda _did: None)
        svc._clear_door_positions()

        class _ExecutorThenOpen:
            """Runs the poll's job, then the open that was queued behind it."""

            def call(self, fn, timeout_s=None):
                result = fn()
                svc._apply_door_positions({1: True, 2: False, 3: False, 4: False})
                return result

        svc._poll_door_positions(_ExecutorThenOpen(), driver)
        assert svc._door_positions_snapshot()[1] is True
        svc._clear_door_positions()

    def test_a_driver_that_cannot_read_the_door_is_not_asked(self):
        from execution_node.ex_node_types.incubator import service as svc

        class _Executor:
            def call(self, _fn, timeout_s=None):
                raise AssertionError("queried a driver that cannot report door position")

        svc._poll_door_positions(_Executor(), MagicMock())

    def test_a_failed_read_keeps_the_last_position(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        monkeypatch.setattr(svc, "_publish_open_drawer", lambda _did: None)
        svc._clear_door_positions()
        svc._apply_door_positions({1: False, 2: True, 3: False, 4: False})

        class _Executor:
            def call(self, _fn, timeout_s=None):
                raise OSError("device busy")

        driver = MockDriver(simulate_delays=False)
        driver.state = STATE_READY
        svc._poll_door_positions(_Executor(), driver)
        assert svc._door_positions_snapshot()[2] is True
        svc._clear_door_positions()

    def test_access_state_uses_the_device_reading(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        driver = MockDriver(simulate_delays=False)
        driver.state = STATE_READY
        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)
        monkeypatch.setattr(svc, "_RESOURCE_MANAGER", None, raising=False)
        monkeypatch.setattr(svc, "_publish_open_drawer", lambda _did: None)
        svc._READY.set()
        svc._clear_door_positions()
        try:
            svc._apply_door_positions({1: False, 2: False, 3: True, 4: False})
            monkeypatch.setattr(svc, "_session_device_id", lambda: 7)

            def _db(**_kw):
                raise AssertionError("queried device_live_state over a device reading")

            monkeypatch.setattr(svc, "get_database_manager", _db)
            state = svc.get_access_state()
            assert state["door_positions_known"] is True
            assert state["open_drawer_id"] == 3
        finally:
            svc._READY.clear()
            svc._clear_door_positions()
            monkeypatch.setattr(svc, "_DRIVER", None, raising=False)


class TestIncubatorDriverCapabilityGating:
    """UNSUPPORTED_OPERATIONS gating (parity with centrifuge).

    A driver for a machine without part of UNIT_OPERATIONS opts out of it. These
    tests pin the property that makes that safe: what a driver advertises and
    what the service will actually accept are the same thing, for every caller
    and not just the UI dropdown.
    """

    def test_base_default_supports_every_declared_operation(self):
        """A driver that opts out of nothing advertises the type's whole set."""
        from execution_node.ex_node_types.incubator import UNIT_OPERATIONS
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        class _OptsOutOfNothing(MockDriver):
            UNSUPPORTED_OPERATIONS = frozenset()

        assert set(_OptsOutOfNothing().supported_operations()) == set(UNIT_OPERATIONS)

    def test_the_shipped_drivers_support_every_operation(self):
        """Both drive a Scila, which has everything UNIT_OPERATIONS describes."""
        from execution_node.ex_node_types.incubator import UNIT_OPERATIONS
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        for cls in (InhecoDriver, MockDriver):
            assert set(cls.supported_operations()) == set(UNIT_OPERATIONS), cls.__name__

    def test_unsupported_operations_are_withheld(self):
        from execution_node.ex_node_types.incubator import UNIT_OPERATIONS
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        class _NoDrawers(MockDriver):
            UNSUPPORTED_OPERATIONS = frozenset({"open_drawer", "close_drawer"})

        supported = _NoDrawers().supported_operations()
        assert "open_drawer" not in supported
        assert "close_drawer" not in supported
        # Everything else survives -- opting out is subtractive, not a whitelist.
        assert set(supported) == set(UNIT_OPERATIONS) - {"open_drawer", "close_drawer"}

    def test_plr_inheco_sends_the_sila_maintenance_command(self, scila_driver):
        from unittest.mock import AsyncMock

        backend = MagicMock()
        backend._sila_interface.send_command = AsyncMock()
        scila_driver._backend = backend
        scila_driver.state = STATE_READY

        scila_driver.maintenance(timeout_s=2.0)

        backend._sila_interface.send_command.assert_awaited_once_with("Maintenance")


class TestIncubatorCapabilityGuard:
    """The service refuses unsupported operations rather than dispatching them."""

    @pytest.fixture(autouse=True)
    def _reset_driver(self):
        from execution_node.ex_node_types.incubator import service as svc

        original = svc._DRIVER
        original_type = svc._CURRENT_DRIVER_TYPE
        yield
        svc._DRIVER = original
        svc._CURRENT_DRIVER_TYPE = original_type

    def _install(self, unsupported):
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        class _Limited(MockDriver):
            UNSUPPORTED_OPERATIONS = frozenset(unsupported)

        svc._DRIVER = _Limited()
        svc._CURRENT_DRIVER_TYPE = "limited"
        return svc

    def test_unsupported_operation_is_rejected(self):
        svc = self._install({"open_drawer"})
        message = svc._capability_error("open_drawer")
        assert message is not None
        assert "open_drawer" in message
        assert "limited" in message

    def test_supported_operation_passes(self):
        svc = self._install({"open_drawer"})
        assert svc._capability_error("close_drawer") is None

    def test_emergency_task_types_are_never_gated(self):
        """A P0 path must not be refusable on a capability check.

        ``emergency_stop`` is a task_type, not a UNIT_OPERATIONS key, so it can
        never be withheld even by a driver that declares it -- the one operation
        that must always reach the hardware.
        """
        svc = self._install({"emergency_stop", "open_drawer"})
        assert svc._capability_error("emergency_stop") is None

    def test_no_driver_defers_to_the_not_connected_error(self):
        from execution_node.ex_node_types.incubator import service as svc

        svc._DRIVER = None
        assert svc._capability_error("open_drawer") is None

    def test_a_broken_capability_report_does_not_block_the_operation(self):
        """A driver whose capability report raises must not become unusable."""
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        class _Broken(MockDriver):
            def supported_operations(self):
                raise RuntimeError("capability report exploded")

        svc._DRIVER = _Broken()
        svc._CURRENT_DRIVER_TYPE = "broken"
        assert svc._capability_error("open_drawer") is None

    def test_rejection_is_recoverable_and_does_not_fault_the_driver(self):
        """The refusal returns the standard structured failure, not an exception.

        A 500 out of the REST adapter would make "this machine has no drawers"
        indistinguishable from "the incubator broke", so the guard routes
        through the same path as any other rejected precondition.
        """
        svc = self._install({"open_drawer"})
        called = []
        result = svc._run_tracked(
            name="incubator.open_drawer",
            task_type="open_drawer",
            parameters={},
            fn=lambda: called.append("dispatched"),
        )
        assert result["success"] is False
        assert result.get("recoverable") is True
        assert "not supported" in result["message"]
        assert called == [], "the driver primitive ran despite being unsupported"
        assert svc._DRIVER.state != STATE_ERROR, "a capability refusal must not fault the driver"

    def test_simulator_mode_is_gated_too(self):
        """Simulating an operation the device cannot perform would be a lie."""
        svc = self._install({"open_drawer"})
        result = svc._run_tracked(
            name="incubator.open_drawer",
            task_type="open_drawer",
            parameters={},
            simulator=True,
            fn=lambda: None,
        )
        assert result["success"] is False
        assert result.get("simulator") is not True

    def test_status_surfaces_supported_operations(self):
        svc = self._install({"open_drawer"})
        status = svc.get_status()
        assert "open_drawer" not in status["supported_operations"]
        assert "close_drawer" in status["supported_operations"]


class TestIncubatorSetpointBounds:
    """M-IN1: the setpoint bound must hold for callers that skip the REST model.

    ``adapters/mcp.py`` calls ``service.set_temperature`` directly, so a bound
    living only on ``SetTemperatureRequest`` never ran for MCP clients and any
    float reached the hardware.
    """

    @pytest.mark.parametrize("celsius", [80.0, 500.0, 45.1, 19.9, -20.0, 4.0])
    def test_out_of_range_is_refused_before_the_driver_is_touched(self, celsius, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc

        driver = MagicMock()
        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)

        with pytest.raises(ValueError, match="outside the safe range"):
            svc.set_temperature(celsius=celsius)

        # The point of the fix: refused *before* the instrument is asked.
        driver.set_temperature.assert_not_called()

    @pytest.mark.parametrize("celsius", [MIN_SETPOINT_C, 37.0, MAX_SETPOINT_C])
    def test_in_range_reaches_the_driver(self, celsius, monkeypatch):
        """An accepted setpoint still travels the real executor path."""
        from execution_node.core.executor import Executor, set_executor
        from execution_node.ex_node_types.incubator import service as svc

        executor = Executor()
        executor.start()
        set_executor(executor)
        try:
            driver = MagicMock()
            driver.read_environment.return_value = {"temperature_c": celsius}
            monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)
            monkeypatch.setattr(svc, "_run_tracked", lambda **kw: kw["fn"](), raising=False)

            svc.set_temperature(celsius=celsius)
        finally:
            executor.stop()
            set_executor(Executor())

        assert driver.set_temperature.call_args.kwargs["celsius"] == celsius

    def test_a_bad_setpoint_is_refused_without_touching_the_executor(self, monkeypatch):
        """The check is pure computation, so it must not be queued behind hardware.

        On the executor thread a bad value would wait out the guard timeout and
        surface as TimeoutError -- and would sit behind an incubation with hours
        left to run.
        """
        from execution_node.ex_node_types.incubator import service as svc

        called = []
        monkeypatch.setattr(
            svc, "_set_temperature_uo", lambda **kw: called.append(kw), raising=False
        )

        with pytest.raises(ValueError, match="outside the safe range"):
            svc.set_temperature(celsius=500.0)

        assert not called, "an out-of-range setpoint reached the executor-bound operation"

    def test_rest_model_bounds_match_the_scila_range(self):
        """The REST edge rejects what the Scila cannot hold, from the same constants."""
        from execution_node.ex_node_types.incubator.constants import (
            SETPOINT_MODEL_MAX_C,
            SETPOINT_MODEL_MIN_C,
        )
        from execution_node.ex_node_types.incubator.models import SetTemperatureRequest

        meta = SetTemperatureRequest.model_fields["celsius"].metadata
        assert any(getattr(m, "ge", None) == SETPOINT_MODEL_MIN_C for m in meta)
        assert any(getattr(m, "le", None) == SETPOINT_MODEL_MAX_C for m in meta)
        assert SETPOINT_MODEL_MIN_C == MIN_SETPOINT_C
        assert SETPOINT_MODEL_MAX_C == MAX_SETPOINT_C

    def test_a_setpoint_is_never_silently_clamped(self, monkeypatch):
        """Coercing 500 C to 45 C would run the experiment at a temperature
        nobody asked for and report success."""
        from execution_node.ex_node_types.incubator import service as svc

        driver = MagicMock()
        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)

        with pytest.raises(ValueError):
            svc.set_temperature(celsius=500.0)
        driver.set_temperature.assert_not_called()


class TestSetpointRangeIsPerDriver:
    """A bound justified by one machine's physics must not judge another.

    MIN/MAX_SETPOINT_C are the Scila's, and their reasoning is the Scila's: it
    heats only, so its floor is ambient-relative. These tests pin the range to
    the CONNECTED driver's ``SETPOINT_RANGE_C``.
    """

    @pytest.fixture(autouse=True)
    def _restore(self):
        from execution_node.ex_node_types.incubator import service as svc

        driver, driver_type = svc._DRIVER, svc._CURRENT_DRIVER_TYPE
        yield
        svc._DRIVER, svc._CURRENT_DRIVER_TYPE = driver, driver_type

    def _connect(self, driver_name: str):
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.drivers import get_driver_class

        cls = get_driver_class(driver_name)
        svc._DRIVER = cls()
        svc._CURRENT_DRIVER_TYPE = driver_name
        return svc

    def test_a_scila_keeps_its_own_floor(self):
        svc = self._connect("mock")
        with pytest.raises(ValueError, match="heats only"):
            svc._validate_setpoint(18.0)

    def test_a_driver_declaring_its_own_range_is_judged_by_it(self):
        """50 C is outside the Scila's range but inside the connected machine's."""
        from execution_node.ex_node_types.incubator import service as svc
        from execution_node.ex_node_types.incubator.constants import SetpointRange
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver

        class _WiderMachine(MockDriver):
            SETPOINT_RANGE_C = SetpointRange(min_c=0.0, max_c=60.0, reason="Holds 0-60 C.")

        svc._DRIVER = _WiderMachine()
        svc._CURRENT_DRIVER_TYPE = "wider"
        svc._validate_setpoint(50.0)  # must not raise
        with pytest.raises(ValueError) as excinfo:
            svc._validate_setpoint(61.0)
        message = str(excinfo.value)
        assert "wider" in message
        assert "heats only" not in message

    def test_with_nothing_connected_the_conservative_range_applies(self):
        from execution_node.ex_node_types.incubator import service as svc

        svc._DRIVER = None
        svc._CURRENT_DRIVER_TYPE = None
        with pytest.raises(ValueError):
            svc._validate_setpoint(18.0)

    def test_a_range_that_is_not_a_range_falls_back_to_the_conservative_one(self):
        """The trap that a plain ``getattr`` default does not catch.

        Any object still answers ``.contains()``. A MagicMock returns a truthy
        mock, so an unchecked read would make EVERY setpoint pass -- silently
        reopening the M-IN1 hole rather than falling back. This is not
        hypothetical: it hung the suite, because 80 C sailed past validation and
        the operation then blocked on an executor no test had started.
        """
        from unittest.mock import MagicMock

        from execution_node.ex_node_types.incubator import service as svc

        svc._DRIVER = MagicMock()  # SETPOINT_RANGE_C auto-creates as a mock
        svc._CURRENT_DRIVER_TYPE = "bogus"
        with pytest.raises(ValueError):
            svc._validate_setpoint(80.0)

    def test_every_registered_driver_declares_a_usable_range(self):
        """A driver whose range is empty or inverted would refuse everything."""
        from execution_node.ex_node_types.incubator.drivers import list_drivers
        from execution_node.ex_node_types.incubator.primitives import IncubatorDriverBase

        for name in list_drivers():
            from execution_node.ex_node_types.incubator.drivers import get_driver_class

            cls = get_driver_class(name)
            assert issubclass(cls, IncubatorDriverBase)
            allowed = cls.SETPOINT_RANGE_C
            assert allowed.min_c < allowed.max_c, f"{name} declares an unusable range"
            assert allowed.reason, f"{name} gives an operator no reason for its limits"


class TestIncubatorRecoveryClearsReadiness:
    """M-IN6: after abort/acknowledge_error the node must stop claiming READY.

    Both call _DRIVER.abort(), which drops the driver to IDLE. Neither cleared the
    service's _READY latch, so is_ready() -- and the ready/connected fields built
    from it -- kept saying yes while every unit operation was refused with
    "not ready (state=IDLE). Call initialize() first."

    The gate itself is correct and deliberately not relaxed here: STATE_MODEL.md
    says only READY permits UO execution and ERROR must reach READY via IDLE. The
    defect was the status lying about it.
    """

    @pytest.fixture(autouse=True)
    def _executor(self):
        """abort/acknowledge_error are @unit_operation, so they need the executor."""
        from execution_node.core.executor import Executor, set_executor

        executor = Executor()
        executor.start()
        set_executor(executor)
        yield
        executor.stop()
        set_executor(None)
        from execution_node.ex_node_types.incubator import service as svc

        svc._READY.clear()  # module-level latch: don't leak it into other tests

    def _service(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service as svc

        driver = MagicMock()
        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)
        svc._READY.set()
        return svc, driver

    @pytest.mark.parametrize("op", ["abort", "acknowledge_error"])
    def test_recovery_drops_the_ready_latch(self, monkeypatch, op):
        svc, driver = self._service(monkeypatch)
        assert svc.is_ready() is True

        result = getattr(svc, op)()

        assert result["success"] is True
        assert driver.abort.called, f"{op}() must still abort the driver"
        assert svc.is_ready() is False, (
            f"{op}() left the READY latch set; /status would advertise ready while "
            "the driver is IDLE and every unit operation is refused"
        )

    @pytest.mark.parametrize("op", ["abort", "acknowledge_error"])
    def test_recovery_tells_the_caller_what_to_do_next(self, monkeypatch, op):
        """Recovery is explicit per STATE_MODEL.md, so the message must say so."""
        svc, _ = self._service(monkeypatch)
        assert "initialize" in getattr(svc, op)()["message"].lower()

    @pytest.mark.parametrize("op", ["abort", "acknowledge_error"])
    def test_no_driver_is_still_a_no_op(self, monkeypatch, op):
        """The early return must not be disturbed by the latch change."""
        from execution_node.ex_node_types.incubator import service as svc

        monkeypatch.setattr(svc, "_DRIVER", None, raising=False)
        svc._READY.clear()
        assert getattr(svc, op)()["success"] is True


class TestAsyncBridgeHasOneImplementation:
    """M-IN8: the asyncio bridge lives in one place and is safe to tear down.

    The Scila driver wraps an async SDK but runs on the ExNode's single
    synchronous executor thread, so it needs a background loop. That loop's
    teardown must survive a loop that already stopped, which a hand-rolled copy
    in a driver once did not.
    """

    def _bridge(self):
        from execution_node.ex_node_types.incubator.drivers._async_bridge import (
            AsyncLoopBridge,
        )

        return AsyncLoopBridge("test", "test-asyncio-loop")

    def test_the_driver_does_not_reimplement_the_bridge(self):
        import inspect

        from execution_node.ex_node_types.incubator.drivers import PLR_inheco

        src = inspect.getsource(PLR_inheco)
        code = "\n".join(
            line for line in src.splitlines() if not line.lstrip().startswith(("#", "``"))
        )
        assert (
            "new_event_loop()" not in code
        ), "PLR_inheco builds its own loop again; the bridge exists so a fix lands in one place"

    def test_the_driver_uses_the_shared_bridge(self):
        from execution_node.ex_node_types.incubator.drivers._async_bridge import (
            AsyncLoopBridge,
        )

        assert isinstance(InhecoDriver(scila_ip="127.0.0.1")._bridge, AsyncLoopBridge)

    def test_stopping_a_loop_that_already_died_is_safe(self):
        """The real divergence: teardown must not fail because it already happened.

        If the loop stopped on its own -- crashed thread, external stop -- its
        thread runs loop.close() on the way out. call_soon_threadsafe then raises
        RuntimeError("Event loop is closed"), which teardown must swallow.
        """
        bridge = self._bridge()
        bridge.start()
        loop = bridge.loop
        assert loop is not None

        # Kill the loop behind the bridge's back and let the thread close it.
        loop.call_soon_threadsafe(loop.stop)
        for _ in range(100):
            if loop.is_closed():
                break
            time.sleep(0.02)
        assert loop.is_closed(), "precondition: the loop should have closed itself"

        bridge.stop()  # must not raise
        assert bridge.loop is None

    def test_stopping_twice_is_safe(self):
        bridge = self._bridge()
        bridge.start()
        assert bridge.loop is not None
        bridge.stop()
        bridge.stop()  # must not raise
        assert bridge.loop is None

    def test_stopping_a_bridge_that_never_started_is_safe(self):
        self._bridge().stop()  # must not raise

    def test_starting_twice_reuses_the_running_loop(self):
        bridge = self._bridge()
        bridge.start()
        try:
            first = bridge.loop
            bridge.start()
            assert bridge.loop is first, "a second start must not orphan the first loop"
        finally:
            bridge.stop()

    def test_running_before_start_names_the_stack(self):
        """The error must say WHICH SDK is unreachable, not just 'no loop'."""
        bridge = self._bridge()
        coro = asyncio.sleep(0)
        try:
            with pytest.raises(RuntimeError, match="test asyncio loop not running"):
                bridge.run(coro, timeout_s=1.0)
        finally:
            coro.close()  # never submitted: close it rather than leak a warning

    def test_a_timeout_cancels_the_abandoned_coroutine(self):
        """The whole reason the bridge cancels: an abandoned SiLA command holds
        the interface's single-command lock and wedges every command after it."""
        bridge = self._bridge()
        bridge.start()
        try:
            holder: dict[str, asyncio.Lock] = {}

            async def park() -> None:
                holder["lock"] = asyncio.Lock()
                async with holder["lock"]:
                    await asyncio.Event().wait()

            with pytest.raises(futures.TimeoutError):
                bridge.run(park(), timeout_s=0.2)

            lock = holder["lock"]

            async def is_locked() -> bool:
                return lock.locked()

            for _ in range(50):
                if not bridge.run(is_locked(), timeout_s=1.0):
                    break
                time.sleep(0.02)
            assert not lock.locked(), "the abandoned coroutine was never cancelled"
        finally:
            bridge.stop()

    def test_the_driver_names_its_stack_in_errors(self):
        """Sharing the mechanism must not blur which SDK failed."""
        coro = asyncio.sleep(0)
        try:
            with pytest.raises(RuntimeError, match="scila asyncio loop not running"):
                InhecoDriver(scila_ip="127.0.0.1")._run_coro(coro)
        finally:
            coro.close()
