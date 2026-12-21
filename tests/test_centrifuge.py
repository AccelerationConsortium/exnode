"""
Centrifuge ExNode Type Tests
> ExNodeFactory

Tests for the centrifuge example ExNode Type.
"""

import contextlib
import logging

import pytest

from execution_node.ex_node_types.centrifuge.constants import TRANSFER_STATION
from execution_node.ex_node_types.centrifuge.resource_manager import CentrifugeResourceManager


class TestCentrifugePrimitives:
    """Tests for CentrifugeDriver primitives."""

    def test_driver_creation(self):
        """Test creating a centrifuge driver."""
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver
        from execution_node.ex_node_types.centrifuge.primitives import (
            STATE_DISCONNECTED,
        )

        driver = MockDriver()
        assert driver.state == STATE_DISCONNECTED
        assert not driver.is_ready

    def test_driver_initialize(self):
        """Test initializing the driver."""
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver
        from execution_node.ex_node_types.centrifuge.primitives import STATE_READY

        driver = MockDriver()
        driver.initialize(profile="test")

        assert driver.state == STATE_READY
        assert driver.is_ready
        assert driver.profile == "test"

    def test_driver_disconnect(self):
        """Test disconnecting the driver."""
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver
        from execution_node.ex_node_types.centrifuge.primitives import (
            STATE_DISCONNECTED,
        )

        driver = MockDriver()
        driver.initialize()
        driver.disconnect()

        assert driver.state == STATE_DISCONNECTED
        assert not driver.is_ready

    def test_driver_operations_require_ready(self):
        """Test that operations require READY state."""
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver

        driver = MockDriver()  # DISCONNECTED

        with pytest.raises(RuntimeError, match="not ready"):
            driver.home()

    def test_driver_emergency_stop(self):
        """Test emergency stop."""
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver
        from execution_node.ex_node_types.centrifuge.primitives import STATE_E_STOP

        driver = MockDriver()
        driver.initialize()
        driver.emergency_stop()

        assert driver.state == STATE_E_STOP
        assert driver.last_error is not None


class TestCentrifugeService:
    """Tests for the centrifuge service layer."""

    def test_service_status(self):
        """Test getting service status."""
        from execution_node.core.executor import Executor, set_executor
        from execution_node.ex_node_types.centrifuge import service

        # Set up executor
        executor = Executor()
        executor.start()
        set_executor(executor)

        try:
            status = service.get_status()
            assert "state" in status
            assert "state_text" in status
        finally:
            executor.stop()
            set_executor(None)


class TestCentrifugeCapabilityGuard:
    """Service-layer capability guard + executor routing for spin/spin_cycle."""

    def _with_executor(self):
        from execution_node.core.executor import Executor, set_executor

        executor = Executor()
        executor.start()
        set_executor(executor)
        return executor

    def _teardown(self, executor):
        from execution_node.core.executor import set_executor
        from execution_node.ex_node_types.centrifuge import service

        executor.stop()
        set_executor(None)
        service._DRIVER = None
        service._CURRENT_DRIVER_TYPE = None

    def test_spin_cycle_runs_on_executor_thread(self, monkeypatch):
        """spin_cycle must be an @unit_operation: driver call runs on the executor thread.

        Guards against the regression where spin_cycle lacked the decorator and ran
        hardware I/O on the caller thread (unsafe for thread-affine vendor controls).
        """
        import threading

        from execution_node.ex_node_types.centrifuge import service

        executor = self._with_executor()
        recorded = {}

        class _FakeDriver:
            def supported_operations(self):
                return ["spin_cycle"]

            def spin_cycle(self, **kwargs):
                recorded["on_executor"] = executor.is_executor_thread()
                recorded["thread"] = threading.current_thread().name

        monkeypatch.setattr(service, "_DRIVER", _FakeDriver())
        monkeypatch.setattr(service, "_CURRENT_DRIVER_TYPE", "fake")
        monkeypatch.setattr(service, "_RESOURCE_MANAGER", None)
        try:
            result = service.spin_cycle(velocity_percent=50, time_seconds=1)
            assert result["success"] is True
            assert recorded["on_executor"] is True
        finally:
            self._teardown(executor)

    def test_spin_rejected_when_driver_does_not_support_it(self, monkeypatch):
        """The guard makes supported_operations authoritative for every caller."""
        from execution_node.ex_node_types.centrifuge import service

        executor = self._with_executor()

        class _FakeDriver:
            def supported_operations(self):
                return ["spin_cycle"]  # no standalone "spin"

            def spin(self, **kwargs):  # pragma: no cover - must never be called
                raise AssertionError("guard should have rejected spin before this")

        monkeypatch.setattr(service, "_DRIVER", _FakeDriver())
        monkeypatch.setattr(service, "_CURRENT_DRIVER_TYPE", "fake")
        monkeypatch.setattr(service, "_RESOURCE_MANAGER", None)
        try:
            with pytest.raises(RuntimeError, match="not supported"):
                service.spin(velocity_percent=50, time_seconds=1)
        finally:
            self._teardown(executor)


class TestCentrifugeMetadata:
    """Tests for centrifuge ExNode Type metadata."""

    def test_exnode_type_metadata(self):
        """Test that metadata is defined correctly."""
        from execution_node.ex_node_types.centrifuge import (
            DEVICE_ROLES,
            EXNODE_TYPE_NAME,
            EXNODE_TYPE_VERSION,
            UNIT_OPERATIONS,
        )

        assert EXNODE_TYPE_NAME == "centrifuge"
        assert EXNODE_TYPE_VERSION == "1.0.0"
        assert "centrifuge" in DEVICE_ROLES
        assert "spin" in UNIT_OPERATIONS
        assert "spin_cycle" in UNIT_OPERATIONS
        assert "load_plate" in UNIT_OPERATIONS

    def test_exnode_type_discovery(self):
        """Test that centrifuge is discovered by the registry."""
        from execution_node.ex_node_types import registry

        registry.refresh()

        types = registry.get_all()
        assert "centrifuge" in types

        centrifuge_info = registry.get("centrifuge")
        assert centrifuge_info is not None
        assert centrifuge_info.name == "centrifuge"
        assert centrifuge_info.has_adapters is True

    def test_spin_cycle_metadata_shape(self):
        """spin_cycle is a P1 UO with the same spin parameters as spin."""
        from execution_node.ex_node_types.centrifuge import UNIT_OPERATIONS

        cycle = UNIT_OPERATIONS["spin_cycle"]
        assert cycle["priority"] == "P1"
        assert set(cycle["parameters"]) == {
            "velocity_percent",
            "time_seconds",
            "accel_percent",
            "decel_percent",
        }


class TestCentrifugeCapabilities:
    """Driver capability advertising (UNSUPPORTED_OPERATIONS / supported_operations)."""

    def test_base_default_unsupported_is_empty(self):
        """A driver supports every type operation unless it opts out."""
        from execution_node.ex_node_types.centrifuge.primitives import CentrifugeDriverBase

        assert frozenset() == CentrifugeDriverBase.UNSUPPORTED_OPERATIONS

    def test_mock_declares_spin_unsupported(self):
        """The mock mirrors a plate-loading centrifuge: spin_cycle only, no standalone spin."""
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver

        assert frozenset({"spin"}) == MockDriver.UNSUPPORTED_OPERATIONS

    def test_mock_supported_operations(self):
        """supported_operations() == UNIT_OPERATIONS minus UNSUPPORTED_OPERATIONS."""
        from execution_node.ex_node_types.centrifuge import UNIT_OPERATIONS
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver

        supported = set(MockDriver().supported_operations())
        assert supported == set(UNIT_OPERATIONS) - {"spin"}
        assert "spin_cycle" in supported
        assert "spin" not in supported

    def test_supported_operations_surfaced_in_status(self):
        """get_status() exposes supported_operations for the REST/UI capability gate."""
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver

        status = MockDriver().get_status()
        assert "supported_operations" in status
        assert "spin_cycle" in status["supported_operations"]
        assert "spin" not in status["supported_operations"]

    def test_base_spin_raises_not_implemented(self):
        """The base standalone spin() is a safety net for drivers that don't offer one."""
        import pytest as _pytest

        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver

        driver = MockDriver()
        driver.initialize()
        with _pytest.raises(NotImplementedError):
            driver.spin(velocity_percent=50, time_seconds=1)

    def test_mock_spin_cycle_completes_and_is_ready(self):
        """Mock spin_cycle runs the load/spin/unload sequence and returns to READY.

        Phase telemetry was removed (it was not accurate for the compound cycle), so
        the driver no longer exposes a spin_phase; the cycle just runs to completion.
        """
        from execution_node.ex_node_types.centrifuge.drivers.mock import MockDriver
        from execution_node.ex_node_types.centrifuge.primitives import STATE_READY

        driver = MockDriver(simulate_delays=False)
        driver.initialize()
        driver.spin_cycle(velocity_percent=50, time_seconds=1)

        status = driver.get_status()
        assert "spin_phase" not in status
        assert driver.state == STATE_READY


class TestCentrifugeRESTAdapter:
    """Tests for the centrifuge REST adapter."""

    def test_router_creation(self):
        """Test that the REST router is created."""
        from execution_node.ex_node_types.centrifuge.adapters.rest import router

        assert router is not None

        # Check routes exist
        routes = [r.path for r in router.routes]
        assert "/status" in routes
        assert "/connect" in routes
        assert "/disconnect" in routes
        assert "/stop" in routes
        assert "/spin" in routes
        assert "/spin_cycle" in routes

    def test_request_models(self):
        """Test that request models are valid."""
        from execution_node.ex_node_types.centrifuge.adapters.rest import (
            DoorRequest,
            PlateRequest,
            SpinRequest,
        )

        # Valid spin request
        spin = SpinRequest(velocity_percent=50, time_seconds=30)
        assert spin.velocity_percent == 50

        # Valid door request
        door = DoorRequest(bucket_number=1)
        assert door.bucket_number == 1

        # Valid plate request
        plate = PlateRequest(bucket_number=2, gripper_offset=10.0)
        assert plate.bucket_number == 2


# =============================================================================
# Resource persistence: warn (never silently lose a write) when an occupancy
# UPDATE matches no storage_locations row.
# =============================================================================


class _FakeCentConn:
    def __init__(self, engine):
        self._engine = engine

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def execute(self, _statement, params=None):
        self._engine.updates.append(params)
        return type("_Result", (), {"rowcount": self._engine.rowcount})()


class _FakeCentEngine:
    def __init__(self, rowcount: int = 1):
        self.updates: list = []
        self.rowcount = rowcount

    def begin(self):
        return _FakeCentConn(self)


class TestCentrifugeResourcePersistence:
    def _manager(self, engine):
        mgr = CentrifugeResourceManager()  # device_id=None → in-memory
        mgr._device_id = 4
        mgr._engine = engine
        mgr._db_available = True
        return mgr

    def test_persist_warns_when_no_row_updated(self, caplog):
        engine = _FakeCentEngine(rowcount=0)
        mgr = self._manager(engine)
        with caplog.at_level(logging.WARNING):
            mgr.occupy("plate_1", occupied_by=5)
        assert any("no storage_locations row" in r.getMessage() for r in caplog.records)


class TestCentrifugeStatusCarriesItsExtraFields:
    """M-CF2: /status dropped driver, profile and buckets.

    The service has always returned all three. The handler built a base
    StatusResponse and left them out, so CentrifugeStatusResponse was declared but
    never constructed, and the UI could not show which driver was connected or
    which buckets held plates.
    """

    def _status(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from execution_node.ex_node_types.centrifuge.adapters import rest

        app = FastAPI()
        app.include_router(rest.router)
        return TestClient(app).get("/status").json()

    def test_the_extra_fields_are_present(self):
        body = self._status()

        for field in ("driver", "profile", "buckets"):
            assert (
                field in body
            ), f"/status omitted {field!r}; the service returns it and the UI needs it"

    def test_the_service_actually_supplies_them(self):
        """Guards the other direction: the handler forwarding keys nothing provides."""
        from execution_node.ex_node_types.centrifuge import service

        provided = service.get_status()
        for field in ("driver", "profile", "buckets"):
            assert field in provided, f"service.get_status() no longer returns {field!r}"


class TestCentrifugeRejectionDoesNotFaultTheDevice:
    """M-CF3: a refused request must not latch devices.status to 'error'.

    _run_tracked moved the row to 'operational' before running and its blanket
    handler sent every exception to _STATUS_MANAGER.error(). So a caller mistake --
    an unsupported operation, or asking a disconnected node to spin -- recorded the
    device as faulted while the driver was untouched and /status still said READY.
    Nothing cleared the row until the next successful operation.
    """

    @staticmethod
    def _spy(monkeypatch):
        """Capture status transitions without a database."""
        from execution_node.ex_node_types.centrifuge import service as svc

        calls: list[str] = []

        class _Status:
            def __getattr__(self, name):
                return lambda *a, **k: calls.append(name)

        class _Tasks:
            def create_task(self, **kw):
                return 1

            def __getattr__(self, name):
                return lambda *a, **k: None

        class _Logs:
            def __getattr__(self, name):
                return lambda *a, **k: None

        monkeypatch.setattr(svc, "_STATUS_MANAGER", _Status(), raising=False)
        monkeypatch.setattr(svc, "_TASK_MANAGER", _Tasks(), raising=False)
        monkeypatch.setattr(svc, "_LOG_MANAGER", _Logs(), raising=False)
        return svc, calls

    def test_a_rejected_request_does_not_mark_the_device_errored(self, monkeypatch):
        from execution_node.core.errors import OperationRejected

        svc, calls = self._spy(monkeypatch)
        monkeypatch.setattr(svc, "_DRIVER", object(), raising=False)

        def _reject():
            raise OperationRejected("bucket 1 already holds a plate")

        with pytest.raises(OperationRejected):
            svc._run_tracked(
                name="centrifuge.load_plate", task_type="load_plate", parameters=None, fn=_reject
            )

        assert "error" not in calls, (
            "a refused request faulted the device; devices.status would say 'error' "
            f"while the driver is untouched. transitions={calls}"
        )
        assert calls[-1] == "idle", f"expected the row restored to idle, got {calls}"

    def test_a_real_failure_still_marks_the_device_errored(self, monkeypatch):
        """The distinction has to cut both ways or it is not a distinction."""
        svc, calls = self._spy(monkeypatch)
        monkeypatch.setattr(svc, "_DRIVER", object(), raising=False)

        def _break():
            raise OSError("rotor stalled mid-spin")

        with pytest.raises(OSError):
            svc._run_tracked(
                name="centrifuge.spin_cycle", task_type="spin_cycle", parameters=None, fn=_break
            )

        assert calls[-1] == "error", f"a genuine fault must latch error, got {calls}"

    def test_rejection_on_a_disconnected_node_restores_disconnected(self, monkeypatch):
        from execution_node.core.errors import OperationRejected

        svc, calls = self._spy(monkeypatch)
        monkeypatch.setattr(svc, "_DRIVER", None, raising=False)

        def _reject():
            raise OperationRejected("Not connected.")

        with pytest.raises(OperationRejected):
            svc._run_tracked(name="centrifuge.home", task_type="home", parameters=None, fn=_reject)

        assert (
            calls[-1] == "disconnected"
        ), f"a node with no driver is disconnected, not idle or errored. got {calls}"

    def test_not_connected_is_classified_as_a_rejection(self):
        """Asking an absent device to act is a caller error, not a device fault."""
        from execution_node.core.errors import OperationRejected
        from execution_node.ex_node_types.centrifuge import service as svc

        svc._DRIVER = None
        with pytest.raises(OperationRejected):
            svc._home_impl(timeout_s=1.0)

    def test_rejection_stays_catchable_as_runtimeerror(self):
        """Existing callers and tests catch RuntimeError; that must keep working."""
        from execution_node.core.errors import OperationRejected

        assert issubclass(OperationRejected, RuntimeError)

    def test_a_resource_conflict_is_a_rejection_not_a_fault(self, monkeypatch):
        """M-CF3 follow-up: the occupancy check runs before the hardware is touched.

        ResourceConflictError subclassed RuntimeError, so it fell through to the
        blanket handler and faulted the device -- e.g. loading into an occupied
        bucket left devices.status='error' with the centrifuge untouched.
        """
        from execution_node.ex_node_types.centrifuge.resource_manager import (
            ResourceConflictError,
        )

        svc, calls = self._spy(monkeypatch)
        monkeypatch.setattr(svc, "_DRIVER", object(), raising=False)

        def _conflict():
            raise ResourceConflictError("Cannot load plate into plate_1: already occupied")

        with pytest.raises(ResourceConflictError):
            svc._run_tracked(
                name="centrifuge.load_plate", task_type="load_plate", parameters=None, fn=_conflict
            )

        assert (
            "error" not in calls
        ), f"a resource conflict faulted an untouched device. transitions={calls}"
        assert calls[-1] == "idle", f"expected the row restored to idle, got {calls}"


class TestCentrifugeResourceEntryShape:
    """L8: one entry shape everywhere, and the barcode survives a load.

    Entries were built inline at ten sites and only two carried plate_barcode.
    apply_load copied just occupied_by from the transfer station, so _persist then
    read plate_barcode as None and blanked the column -- the barcode was lost on
    every load, with no error anywhere.
    """

    def _rm(self):
        """A manager with no DB: in-memory defaults, persistence disabled."""
        rm = CentrifugeResourceManager(device_id=None)
        assert rm._db_available is False
        return rm

    def test_every_resource_entry_has_the_same_keys(self):
        rm = self._rm()
        expected = {"is_occupied", "occupied_by", "plate_barcode"}
        for name, entry in rm.get_all().items():
            assert set(entry) == expected, f"{name} has a different shape: {sorted(entry)}"

    def test_the_shape_holds_after_every_transition(self):
        """Each mutating path must produce the same keys, not just the defaults."""
        from execution_node.ex_node_types.centrifuge.constants import (
            PLATE_1,
            TRANSFER_STATION,
        )

        expected = {"is_occupied", "occupied_by", "plate_barcode"}
        rm = self._rm()
        rm.occupy(TRANSFER_STATION, occupied_by=7)
        assert set(rm.get_all()[TRANSFER_STATION]) == expected, "occupy() shape"
        rm.apply_load(1)
        assert set(rm.get_all()[PLATE_1]) == expected, "apply_load() shape"
        rm.apply_unload(1)
        assert set(rm.get_all()[TRANSFER_STATION]) == expected, "apply_unload() shape"
        rm.release(TRANSFER_STATION)
        assert set(rm.get_all()[TRANSFER_STATION]) == expected, "release() shape"
        rm.force_set(PLATE_1, True, occupied_by=3, plate_barcode="BC-3")
        assert set(rm.get_all()[PLATE_1]) == expected, "force_set() shape"
        rm.reset_all()
        assert set(rm.get_all()[PLATE_1]) == expected, "reset_all() shape"

    def test_barcode_survives_load_and_unload(self):
        from execution_node.ex_node_types.centrifuge.constants import (
            PLATE_1,
            TRANSFER_STATION,
        )

        rm = self._rm()
        rm.force_set(TRANSFER_STATION, True, occupied_by=42, plate_barcode="BC-42")

        rm.apply_load(1)
        loaded = rm.get_all()[PLATE_1]
        assert loaded["occupied_by"] == 42
        assert (
            loaded["plate_barcode"] == "BC-42"
        ), "the barcode was dropped on load; _persist would blank the DB column"

        rm.apply_unload(1)
        returned = rm.get_all()[TRANSFER_STATION]
        assert returned["occupied_by"] == 42
        assert returned["plate_barcode"] == "BC-42", "the barcode was dropped on unload"

    def test_an_empty_resource_carries_no_plate_identity(self):
        """Clearing occupancy must clear both fields, not leave a stale barcode."""
        from execution_node.ex_node_types.centrifuge.constants import TRANSFER_STATION

        rm = self._rm()
        rm.force_set(TRANSFER_STATION, True, occupied_by=9, plate_barcode="BC-9")
        rm.release(TRANSFER_STATION)

        entry = rm.get_all()[TRANSFER_STATION]
        assert entry["is_occupied"] is False
        assert entry["occupied_by"] is None
        assert entry["plate_barcode"] is None, "a released resource kept its barcode"


class TestCentrifugeDriverResolution:
    """The driver a device uses comes from the device row, not from a table in code.

    A hardcoded device_type -> driver map used to supply a fallback here, which is
    why a seed could omit ``configuration.driver`` and still reach real hardware.
    The map was removed once seeds named the driver explicitly;
    these pin the behaviour that replaced it -- in particular that the remaining
    'mock' fallback is LOUD, since silently mocking a real centrifuge produces a
    node that connects, reports healthy and spins nothing.
    """

    def test_the_device_row_selects_the_driver(self):
        from execution_node.ex_node_types.centrifuge.drivers import resolve_driver

        assert resolve_driver(device_config={"driver": "my_driver"}) == "my_driver"

    def test_an_explicit_driver_beats_the_device_row(self):
        from execution_node.ex_node_types.centrifuge.drivers import resolve_driver

        resolved = resolve_driver(device_config={"driver": "my_driver"}, explicit_driver="mock")
        assert resolved == "mock"

    def test_the_device_type_name_no_longer_selects_a_driver(self):
        """A device type name must not conjure a driver of the same name."""
        from execution_node.ex_node_types.centrifuge.drivers import resolve_driver

        assert resolve_driver(device_type_name="MyCentrifuge", device_config={}) == "mock"

    def test_falling_back_to_mock_is_warned_not_silent(self, caplog):
        from execution_node.ex_node_types.centrifuge.drivers import resolve_driver

        with caplog.at_level(logging.WARNING):
            assert resolve_driver(device_type_name="MyCentrifuge", device_config={}) == "mock"
        message = " ".join(r.getMessage() for r in caplog.records)
        assert "no configuration.driver" in message
        assert "MyCentrifuge" in message, "the warning must name the device type to be actionable"

    def test_a_configured_driver_logs_no_warning(self, caplog):
        from execution_node.ex_node_types.centrifuge.drivers import resolve_driver

        with caplog.at_level(logging.WARNING):
            resolve_driver(device_type_name="MyCentrifuge", device_config={"driver": "my_driver"})
        assert not [r for r in caplog.records if "configuration.driver" in r.getMessage()]

    def test_an_empty_driver_value_is_treated_as_absent(self):
        """A row with "driver": "" or null must not resolve to a blank driver name,
        which would fail later in get_driver_class with a confusing message."""
        from execution_node.ex_node_types.centrifuge.drivers import resolve_driver

        assert resolve_driver(device_config={"driver": ""}) == "mock"
        assert resolve_driver(device_config={"driver": None}) == "mock"

    def test_the_removed_symbols_are_gone(self):
        from execution_node.ex_node_types.centrifuge import drivers

        assert not hasattr(drivers, "DEVICE_TYPE_TO_DRIVER")
        assert not hasattr(drivers, "get_driver_for_device_type")

    def test_the_example_seed_names_its_driver(self):
        """The seed is what the removed fallback used to cover for."""
        import pathlib
        import re

        seed = pathlib.Path("db/03_centrifuge_seed.sql").read_text()
        block = seed[seed.index("INSERT INTO devices") :]
        assert re.search(r'"driver"\s*:\s*"\w+"', block), (
            "db/03_centrifuge_seed.sql must set configuration.driver; without it the "
            "device resolves to mock now that the device_type fallback is gone."
        )

    def test_a_reporting_caller_can_suppress_the_warning(self, caplog):
        """The device listing resolves every row on every poll; warning there would
        bury the connect-time warning that actually matters."""
        from execution_node.ex_node_types.centrifuge.drivers import resolve_driver

        with caplog.at_level(logging.WARNING):
            resolved = resolve_driver(
                device_type_name="MyCentrifuge", device_config={}, warn_on_fallback=False
            )
        assert resolved == "mock"
        assert not [r for r in caplog.records if "configuration.driver" in r.getMessage()]


# =============================================================================
# M-CF-RESOURCE-STALE: occupancy was hydrated from the database only in
# __init__, and the manager is built once per session. A plate placed and
# recorded by another ExNode mid-session stayed invisible until the next
# connect, so cross-ExNode handoff worked only if the handoff came first.
# =============================================================================


class _FakeReadConn:
    """A connect() cursor whose SELECT returns whatever rows are queued."""

    def __init__(self, engine):
        self._engine = engine

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def execute(self, _statement, params=None):
        self._engine.selects.append(params)
        if self._engine.raise_on_read:
            raise RuntimeError("database went away")
        rows = self._engine.rows
        return type("_Result", (), {"fetchall": lambda _self=None: rows})()


class _FakeReadEngine:
    def __init__(self, rows=(), raise_on_read: bool = False):
        self.rows = list(rows)
        self.selects: list = []
        self.raise_on_read = raise_on_read

    def connect(self):
        return _FakeReadConn(self)

    def begin(self):
        return _FakeReadConn(self)


class TestOccupancyIsRereadBeforeItGatesTheHardware:
    def _manager(self, engine):
        mgr = CentrifugeResourceManager()  # device_id=None → in-memory
        mgr._device_id = 4
        mgr._engine = engine
        mgr._db_available = True
        return mgr

    def test_a_peer_loading_the_transfer_station_becomes_visible(self):
        """The finding, end to end.

        In-memory state says the transfer station is empty, so validate_load
        would refuse. The database says a peer put a plate there.
        """
        from execution_node.ex_node_types.centrifuge.resource_manager import ResourceConflictError

        # Nothing in memory: a load must be refused with no DB behind it.
        offline = CentrifugeResourceManager(device_id=None)
        with pytest.raises(ResourceConflictError):
            offline.validate_load(1)

        # Same in-memory start, but the DB records a plate on the transfer station.
        mgr = self._manager(_FakeReadEngine(rows=[(TRANSFER_STATION, "occupied", 7, "BC-7")]))
        mgr.validate_load(1)  # must not raise: the peer's plate is now visible
        assert mgr.get_all()[TRANSFER_STATION]["is_occupied"] is True
        assert mgr.get_all()[TRANSFER_STATION]["occupied_by"] == 7

    def test_the_spin_guard_rereads_before_risking_the_rotor(self):
        """A single plate reaching full speed trips an imbalance fault."""
        mgr = self._manager(
            _FakeReadEngine(
                rows=[
                    ("plate_1", "occupied", 1, None),
                    ("plate_2", "occupied", 2, None),
                ]
            )
        )
        mgr.validate_spin()
        assert mgr._engine.selects, "validate_spin must consult the database"

    def test_a_stale_view_no_longer_hides_an_occupied_bucket(self):
        """The refresh can also make a validation FAIL that used to pass."""
        from execution_node.ex_node_types.centrifuge.resource_manager import ResourceConflictError

        mgr = self._manager(
            _FakeReadEngine(
                rows=[
                    (TRANSFER_STATION, "occupied", 7, None),
                    ("plate_1", "occupied", 9, None),  # peer already filled it
                ]
            )
        )
        with pytest.raises(ResourceConflictError, match="already occupied"):
            mgr.validate_load(1)

    def test_each_gating_validator_refreshes(self):
        for call in (
            lambda m: m.validate_load(1),
            lambda m: m.validate_unload(1),
            lambda m: m.validate_spin(),
        ):
            mgr = self._manager(_FakeReadEngine(rows=[]))
            with contextlib.suppress(Exception):
                call(mgr)
            assert mgr._engine.selects, f"{call} did not re-read occupancy"

    def test_a_database_blip_does_not_block_the_operation(self, caplog):
        """Best-effort by design: validate against the last known state."""
        mgr = self._manager(_FakeReadEngine(raise_on_read=True))
        mgr.occupy(TRANSFER_STATION, occupied_by=7)

        with caplog.at_level(logging.WARNING):
            assert mgr.refresh_from_db() is False
            mgr.validate_load(1)  # in-memory state still validates fine

        assert any("last known state" in r.getMessage() for r in caplog.records)

    def test_no_database_means_no_refresh_attempt(self):
        mgr = CentrifugeResourceManager(device_id=None)
        assert mgr._db_available is False
        assert mgr.refresh_from_db() is False

    def test_reads_do_not_query_per_call(self):
        """Status is polled; get_all must stay in memory."""
        mgr = self._manager(_FakeReadEngine(rows=[]))
        mgr.get_all()
        mgr.get_all()
        assert mgr._engine.selects == [], "get_all must not put a query on every poll"

    def test_the_query_happens_outside_the_lock(self):
        """Holding _lock across a round-trip would block every other reader."""
        import inspect

        src = inspect.getsource(CentrifugeResourceManager.refresh_from_db)
        fetch_at = src.index("_fetch_rows")
        lock_at = src.index("with self._lock")
        assert fetch_at < lock_at, "fetch must complete before the lock is taken"


class TestCentrifugeSessionTeardownForgetsTheSession:
    """Ending a session has to also forget it, or Connect reuses dead hardware.

    ``get_or_create_driver`` returns the existing ``_DRIVER`` whenever the
    requested type still matches ``_CURRENT_DRIVER_TYPE``. ``_disconnect_impl``
    closed the hardware but left both set, so the next Connect re-entered
    ``initialize()`` on the instance whose hardware had just been closed. The failure
    path was already right -- the REST handler falls through to ``drop_session``
    -- which made a SUCCESSFUL disconnect the one an operator could not come
    back from.
    """

    class _FakeDriver:
        """A connected session, with the two sticky wait flags set."""

        def __init__(self):
            self._init_state = 2
            self._spin_cycle_waiting = True
            self.disconnect_calls = 0

        def disconnect(self):
            self.disconnect_calls += 1

    @classmethod
    def _session(cls, monkeypatch):
        """Install a live-looking session with no database behind it."""
        from execution_node.ex_node_types.centrifuge import service as svc

        driver = cls._FakeDriver()

        class _Logs:
            def __getattr__(self, name):
                return lambda *a, **k: None

        monkeypatch.setattr(svc, "_DRIVER", driver, raising=False)
        monkeypatch.setattr(svc, "_CURRENT_DRIVER_TYPE", "mock", raising=False)
        monkeypatch.setattr(svc, "_RESOURCE_MANAGER", object(), raising=False)
        monkeypatch.setattr(svc, "_LOG_MANAGER", _Logs(), raising=False)
        svc._READY.set()
        return svc, driver

    def test_connect_after_disconnect_builds_a_new_driver(self, monkeypatch):
        """The regression: Connect must not hand back the closed instance."""
        svc, closed = self._session(monkeypatch)

        svc._disconnect_impl()
        rebuilt = svc.get_or_create_driver(driver_type="mock")

        assert rebuilt is not closed, (
            "Connect reused the driver whose hardware disconnect had just closed. "
            "On real hardware that means initialize() re-enters an instance whose "
            "session is gone, and only an API restart recovers it."
        )

    def test_disconnect_still_closes_the_hardware_it_detaches(self, monkeypatch):
        """Detaching must not become a way to skip the close."""
        svc, driver = self._session(monkeypatch)

        svc._disconnect_impl()

        assert driver.disconnect_calls == 1, "the driver was detached but never closed"

    @pytest.mark.parametrize("path", ["disconnect", "drop_session", "release_e_stop"])
    def test_every_teardown_path_leaves_the_same_state(self, monkeypatch, path):
        """The drift guard: three paths end a session, all must land in one place.

        This is the assertion that would have caught the original bug. Each path
        owns its hardware teardown (inline, background thread, executor queue),
        but the in-memory session state is a single contract.
        """
        svc, _ = self._session(monkeypatch)

        {
            "disconnect": svc._disconnect_impl,
            "drop_session": svc.drop_session,
            "release_e_stop": svc._release_e_stop_impl,
        }[path]()

        assert svc._DRIVER is None, f"{path} left a driver the next Connect would reuse"
        assert svc._CURRENT_DRIVER_TYPE is None, f"{path} left the driver type set"
        assert svc._RESOURCE_MANAGER is None, f"{path} left a stale resource manager"
        assert not svc.is_ready(), f"{path} left the service marked ready"

    @pytest.mark.parametrize("path", ["drop_session", "release_e_stop"])
    def test_recovery_paths_break_the_wait_loops(self, monkeypatch, path):
        """Both recovery paths free a wedged operation without touching hardware."""
        svc, driver = self._session(monkeypatch)

        {"drop_session": svc.drop_session, "release_e_stop": svc._release_e_stop_impl}[path]()

        assert driver._init_state == 0, f"{path} left _wait_status spinning"
        assert driver._spin_cycle_waiting is False, f"{path} left the spin event mode latched"
