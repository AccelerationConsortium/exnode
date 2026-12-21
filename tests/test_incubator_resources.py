"""
Incubator resource / drawer-occupancy validation.
> ExNodeFactory

H-IN3: close_drawer validates a plate load against the probed open drawer but
commits occupancy to the drawer the driver actually closed. When the pre-close
probe can't determine the open drawer (``drawer_id=None``), validation must NOT
silently pass and let the caller commit unvalidated occupancy — it must fail
closed so a plate is never recorded into a drawer whose reservation/occupancy
was never checked.
"""

from __future__ import annotations

import logging

import pytest

from execution_node.core import database
from execution_node.core.executor import Executor, set_executor
from execution_node.ex_node_types.incubator import resource_manager as rm_module
from execution_node.ex_node_types.incubator import service as incubator_service
from execution_node.ex_node_types.incubator.constants import (
    DEFAULT_RESOURCES,
    DRAWER_ID_TO_RESOURCE,
)
from execution_node.ex_node_types.incubator.resource_manager import (
    IncubatorResourceManager,
    ResourceConflictError,
)


def _rm() -> IncubatorResourceManager:
    # device_id=None keeps it in-memory (no DB), suitable for a unit test.
    return IncubatorResourceManager(device_id=None)


class TestValidateCloseDrawerFailClosed:
    def test_plate_load_with_unknown_drawer_is_refused(self):
        # Probe failed (drawer_id=None) but a plate is being loaded → cannot
        # validate → must fail closed rather than return silently.
        rm = _rm()
        with pytest.raises(ResourceConflictError):
            rm.validate_close_drawer(None, plate_id=42)

    def test_refused_validation_leaves_all_drawers_unoccupied(self):
        rm = _rm()
        with pytest.raises(ResourceConflictError):
            rm.validate_close_drawer(None, plate_id=42)
        assert all(not st.get("is_occupied") for st in rm.get_all().values())

    def test_physical_close_without_plate_is_allowed_when_drawer_unknown(self):
        # No plate to load → a bare physical close needs no validation.
        _rm().validate_close_drawer(None, None)  # must not raise

    def test_valid_load_into_known_empty_drawer_passes(self):
        _rm().validate_close_drawer(1, plate_id=42)  # empty + unreserved → ok


class TestCloseDrawerContents:
    """plate_id on close declares the drawer's contents afterward: a plate id
    loads it (into a drawer not already holding a different plate), None empties
    it (unload if occupied)."""

    def test_load_into_occupied_drawer_refused(self):
        # A drawer already holding a different plate must be unloaded first;
        # loading a new plate over it is refused (no silent overwrite).
        rm = _rm()
        rm.apply_close_drawer(1, plate_id=7)
        with pytest.raises(ResourceConflictError):
            rm.validate_close_drawer(1, plate_id=42)

    def test_reload_same_plate_is_allowed(self):
        # Closing with the plate already in the drawer is fine (a no-op), not a
        # conflict — this is the UI "leave the field unchanged" case.
        rm = _rm()
        rm.apply_close_drawer(1, plate_id=7)
        rm.validate_close_drawer(1, plate_id=7)  # must not raise

    def test_load_refused_when_reserved_for_other_plate(self):
        rm = _rm()
        rm.apply_open_drawer(1, reserved=True, plate_id=7)  # drawer 1 reserved for 7
        with pytest.raises(ResourceConflictError):
            rm.validate_close_drawer(1, plate_id=42)

    def test_load_refused_when_plate_reserved_for_another_drawer(self):
        rm = _rm()
        rm.apply_open_drawer(2, reserved=True, plate_id=42)  # plate 42 reserved for drawer 2
        with pytest.raises(ResourceConflictError):
            rm.validate_close_drawer(1, plate_id=42)

    def test_none_unloads_occupied_drawer(self):
        rm = _rm()
        rm.apply_close_drawer(1, plate_id=7)
        rm.apply_close_drawer(1, None)  # declarative empty → unload
        entry = rm.get_all()[DRAWER_ID_TO_RESOURCE[1]]
        assert entry["is_occupied"] is False
        assert entry["occupied_by"] is None

    def test_none_on_empty_drawer_is_noop(self):
        rm = _rm()
        rm.apply_close_drawer(1, None)  # already empty → stays empty
        assert rm.get_all()[DRAWER_ID_TO_RESOURCE[1]]["is_occupied"] is False


@pytest.fixture
def inc_service():
    """Incubator service on a real executor with the mock driver, DB disabled."""
    inc = incubator_service
    database.set_database_manager(None)
    executor = Executor()
    executor.start()
    set_executor(executor)
    try:
        yield inc
    finally:
        inc._stop_sensor_stream()
        executor.stop()
        set_executor(None)
        inc._DRIVER = None
        inc._READY.clear()
        inc._CURRENT_DRIVER_TYPE = None
        database.set_database_manager(None)


class TestOpenDrawerUpdatesTheDoorReading:
    def test_the_open_drawer_reads_as_open_at_once(self, inc_service):
        """Not one sensor tick later: access_state is what the panel shows."""
        inc = inc_service
        assert inc.initialize(driver="mock").get("success")
        assert inc.open_drawer(1).get("success")

        state = inc.get_access_state()
        assert state["open_drawer_id"] == 1
        assert state["drawers"][0]["door_open"] is True


class TestSingleOpenDrawerGuard:
    def test_open_second_drawer_refused_and_no_stray_reservation(self, inc_service):
        inc = inc_service
        assert inc.initialize(driver="mock").get("success")
        assert inc.open_drawer(1).get("success")

        # Opening a different drawer (with a reservation) while drawer 1 is open
        # must be refused BEFORE the reservation is applied.
        res = inc.open_drawer(2, reserved=True, plate_id=99)
        assert res.get("success") is False
        assert "already open" in f"{res.get('message', '')} {res.get('error', '')}".lower()

        states = inc._RESOURCE_MANAGER.get_all()
        assert states[DRAWER_ID_TO_RESOURCE[2]].get("reserved_for") is None

    def test_open_other_drawer_allowed_after_close(self, inc_service):
        inc = inc_service
        inc.initialize(driver="mock")
        assert inc.open_drawer(1).get("success")
        assert inc.close_drawer(1).get("success")
        # Once closed, a different drawer may be opened again.
        assert inc.open_drawer(2).get("success")

    def test_close_names_a_drawer_that_is_not_the_open_one_is_refused(self, inc_service):
        inc = inc_service
        inc.initialize(driver="mock")
        resource = DRAWER_ID_TO_RESOURCE[1]
        assert inc.open_drawer(1).get("success")

        res = inc.close_drawer(2, plate_id=7)
        assert res.get("success") is False
        assert "drawer 1 is open" in f"{res.get('message', '')} {res.get('error', '')}".lower()
        # Nothing moved and nothing was recorded against either drawer.
        assert inc._DRIVER.find_open_drawer() == 1
        assert inc._RESOURCE_MANAGER.get_all()[resource]["is_occupied"] is False

        res = inc.close_drawer(1)
        assert res.get("success")
        assert res.get("drawer_id") == 1
        assert inc._DRIVER.find_open_drawer() is None

    def test_after_maintenance_any_open_drawer_closes_in_any_order(self, inc_service):
        """Maintenance leaves all four open; each is closed by its own id, in any order."""
        inc = inc_service
        inc.initialize(driver="mock")
        # The state Maintenance leaves the Scila in once it is powered back on.
        inc._DRIVER._drawer_open = dict.fromkeys(inc._DRIVER._drawer_open, True)

        res = inc.close_drawer(3)
        assert res.get("success"), res
        assert res.get("closed_drawer_id") == 3
        assert res.get("still_open_drawer_ids") == [1, 2, 4]
        assert "still open" in res.get("message", "")

        # Drawer 3 is shut now, so naming it again is refused while others are open.
        again = inc.close_drawer(3)
        assert again.get("success") is False
        assert "not open" in f"{again.get('message', '')} {again.get('error', '')}".lower()

        for did, remaining in ((4, [1, 2]), (1, [2]), (2, [])):
            res = inc.close_drawer(did)
            assert res.get("success"), res
            assert res.get("still_open_drawer_ids") == remaining
        assert inc._DRIVER.find_open_drawer() is None

    def test_after_maintenance_a_plate_can_be_recorded_in_any_open_drawer(self, inc_service):
        inc = inc_service
        inc.initialize(driver="mock")
        inc._DRIVER._drawer_open = dict.fromkeys(inc._DRIVER._drawer_open, True)

        assert inc.close_drawer(2, plate_id=7).get("success")
        state = inc._RESOURCE_MANAGER.get_all()[DRAWER_ID_TO_RESOURCE[2]]
        assert state["occupied_by"] == 7

    def test_close_request_requires_drawer_id(self):
        from pydantic import ValidationError

        from execution_node.ex_node_types.incubator.models import CloseDrawerRequest

        with pytest.raises(ValidationError):
            CloseDrawerRequest()
        with pytest.raises(ValidationError):
            CloseDrawerRequest(drawer_id=5)
        assert CloseDrawerRequest(drawer_id=3).drawer_id == 3


class TestCloseDrawerServiceContents:
    def test_close_loads_plate_then_unloads_on_empty_close(self, inc_service):
        inc = inc_service
        inc.initialize(driver="mock")
        resource = DRAWER_ID_TO_RESOURCE[1]

        # Load: close declaring plate 7 → drawer occupied by 7.
        inc.open_drawer(1)
        assert inc.close_drawer(1, plate_id=7).get("success")
        assert inc._RESOURCE_MANAGER.get_all()[resource]["occupied_by"] == 7

        # Unload: reopen, close with no plate → drawer emptied.
        inc.open_drawer(1)
        assert inc.close_drawer(1, plate_id=None).get("success")
        assert inc._RESOURCE_MANAGER.get_all()[resource]["is_occupied"] is False


# ---------------------------------------------------------------------------
# Persistence (H-IN4): hard-fail on missing seed rows, check rowcount, and route
# occupancy to the correctly-typed DB column.
# ---------------------------------------------------------------------------


class _FakeResult:
    def __init__(self, rows=(), rowcount=1):
        self._rows = list(rows)
        self.rowcount = rowcount

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, engine):
        self._engine = engine

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split()).upper()
        if sql.startswith("SELECT"):
            return _FakeResult(rows=self._engine.select_rows)
        self._engine.updates.append(params)  # an UPDATE
        return _FakeResult(rowcount=self._engine.update_rowcount)


class _FakeEngine:
    def __init__(self, select_rows=(), update_rowcount=1):
        self.select_rows = list(select_rows)
        self.update_rowcount = update_rowcount
        self.updates: list = []

    def connect(self):
        return _FakeConn(self)

    def begin(self):
        return _FakeConn(self)


class _FakeDB:
    def __init__(self, engine):
        self.engine = engine
        self.is_available = True


def _seeded_rows():
    # (location_name, status, plate_id, plate_barcode, reserved_plate_id) — all empty.
    return [(r["location_name"], None, None, None, None) for r in DEFAULT_RESOURCES]


def _rm_with_engine(monkeypatch, engine) -> IncubatorResourceManager:
    monkeypatch.setattr(rm_module, "get_database_manager", lambda **_kw: _FakeDB(engine))
    return IncubatorResourceManager(device_id=4)


class TestOccupancyColumns:
    def test_empty_clears_both(self):
        assert IncubatorResourceManager._occupancy_columns(
            {"is_occupied": False, "occupied_by": None}
        ) == (None, None)

    def test_int_plate_id_goes_to_plate_id_column(self):
        assert IncubatorResourceManager._occupancy_columns(
            {"is_occupied": True, "occupied_by": 7}
        ) == (7, None)

    def test_str_barcode_goes_to_barcode_column(self):
        assert IncubatorResourceManager._occupancy_columns(
            {"is_occupied": True, "occupied_by": "BC-42"}
        ) == (None, "BC-42")


class TestPersistence:
    def test_missing_rows_are_self_seeded_not_hard_fail(self, monkeypatch):
        # DB reachable but no drawer rows yet → the manager seeds them (like
        # the centrifuge) and connects, rather than hard-failing.
        engine = _FakeEngine(select_rows=[])
        rm = _rm_with_engine(monkeypatch, engine)  # must NOT raise
        assert rm._db_available is True
        # One INSERT … ON CONFLICT DO NOTHING per drawer was issued (connect
        # only seeds + SELECTs — no UPDATE — so every captured write is a seed).
        assert len(engine.updates) == len(DEFAULT_RESOURCES)

    def test_persist_warns_when_no_row_updated(self, monkeypatch, caplog):
        engine = _FakeEngine(select_rows=_seeded_rows(), update_rowcount=0)
        rm = _rm_with_engine(monkeypatch, engine)
        with caplog.at_level(logging.WARNING):
            rm.apply_close_drawer(1, plate_id=7)
        assert any("changed no rows" in r.getMessage() for r in caplog.records)

    def test_barcode_persists_to_barcode_column(self, monkeypatch):
        engine = _FakeEngine(select_rows=_seeded_rows())
        rm = _rm_with_engine(monkeypatch, engine)
        rm.occupy(DRAWER_ID_TO_RESOURCE[1], occupied_by="BC-42")
        last = engine.updates[-1]
        assert last["plate_barcode"] == "BC-42"
        assert last["plate_id"] is None

    def test_int_plate_persists_to_plate_id_column(self, monkeypatch):
        engine = _FakeEngine(select_rows=_seeded_rows())
        rm = _rm_with_engine(monkeypatch, engine)
        rm.apply_close_drawer(1, plate_id=7)
        last = engine.updates[-1]
        assert last["plate_id"] == 7
        assert last["plate_barcode"] is None


class TestForceSetReportsWhetherItSaved:
    """A manual override that does not reach the DB must not report success.

    If ``_persist``'s UPDATE matches no row and only logs, the in-memory state
    shows a slot occupied while ``storage_locations`` still shows the old status.
    The operator is told the record is corrected; the table a scheduler reads
    disagrees.
    """

    def test_force_set_persists_status_and_plate_id(self, monkeypatch):
        engine = _FakeEngine(select_rows=_seeded_rows())
        rm = _rm_with_engine(monkeypatch, engine)
        assert rm.force_set(DRAWER_ID_TO_RESOURCE[1], is_occupied=True, occupied_by=42) is True
        last = engine.updates[-1]
        assert last["status"] == "occupied"
        assert last["plate_id"] == 42

    def test_force_set_reports_false_when_no_row_matched(self, monkeypatch):
        engine = _FakeEngine(select_rows=_seeded_rows(), update_rowcount=0)
        rm = _rm_with_engine(monkeypatch, engine)
        assert rm.force_set(DRAWER_ID_TO_RESOURCE[1], is_occupied=True, occupied_by=42) is False

    def test_force_set_persists_an_explicit_barcode(self, monkeypatch):
        """The UI has its own barcode field; it must reach plate_barcode.

        Setting a slot occupied with a barcode (and no plate id) must not mark it
        occupied while dropping the barcode before it reaches the DB.
        """
        engine = _FakeEngine(select_rows=_seeded_rows())
        rm = _rm_with_engine(monkeypatch, engine)
        rm.force_set(DRAWER_ID_TO_RESOURCE[1], is_occupied=True, plate_barcode="PLATE123")
        last = engine.updates[-1]
        assert last["plate_barcode"] == "PLATE123"
        assert last["status"] == "occupied"

    def test_force_set_keeps_both_a_plate_id_and_a_barcode(self, monkeypatch):
        """A plate has both; neither should shadow the other."""
        engine = _FakeEngine(select_rows=_seeded_rows())
        rm = _rm_with_engine(monkeypatch, engine)
        rm.force_set(
            DRAWER_ID_TO_RESOURCE[1], is_occupied=True, occupied_by=42, plate_barcode="PLATE123"
        )
        last = engine.updates[-1]
        assert last["plate_id"] == 42
        assert last["plate_barcode"] == "PLATE123"

    def test_clearing_a_slot_clears_the_barcode_too(self, monkeypatch):
        """A stale barcode on an empty slot reads as "a plate is still here"."""
        engine = _FakeEngine(select_rows=_seeded_rows())
        rm = _rm_with_engine(monkeypatch, engine)
        rm.force_set(DRAWER_ID_TO_RESOURCE[1], is_occupied=True, plate_barcode="PLATE123")
        rm.force_set(DRAWER_ID_TO_RESOURCE[1], is_occupied=False)
        last = engine.updates[-1]
        assert last["plate_barcode"] is None
        assert last["plate_id"] is None

    def test_a_legacy_str_occupied_by_still_reaches_the_barcode_column(self, monkeypatch):
        engine = _FakeEngine(select_rows=_seeded_rows())
        rm = _rm_with_engine(monkeypatch, engine)
        rm.force_set(DRAWER_ID_TO_RESOURCE[1], is_occupied=True, occupied_by="BC-9")
        last = engine.updates[-1]
        assert last["plate_barcode"] == "BC-9"
        assert last["plate_id"] is None

    def test_in_memory_only_mode_still_reports_success(self, monkeypatch):
        """No DB is a supported mode, not a failed write."""
        monkeypatch.setattr(rm_module, "get_database_manager", lambda **_kw: _FakeDB(_FakeEngine()))
        rm = IncubatorResourceManager(device_id=None)  # no device_id → in-memory
        assert rm.force_set(DRAWER_ID_TO_RESOURCE[1], is_occupied=True, occupied_by=42) is True

    def test_service_surfaces_the_unsaved_override_as_a_failure(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service

        class _Mgr:
            def force_set(self, *_a, **_kw):
                return False

        monkeypatch.setattr(service, "_RESOURCE_MANAGER", _Mgr())
        result = service.force_set_resource("2_1", is_occupied=True, occupied_by=42)
        assert result["success"] is False
        assert "NOT saved" in result["message"]

    def test_service_reports_success_when_the_write_landed(self, monkeypatch):
        from execution_node.ex_node_types.incubator import service

        class _Mgr:
            def force_set(self, *_a, **_kw):
                return True

        monkeypatch.setattr(service, "_RESOURCE_MANAGER", _Mgr())
        result = service.force_set_resource("2_1", is_occupied=True, occupied_by=42)
        assert result["success"] is True


# ---------------------------------------------------------------------------
# M-IN3: the reservation is committed before the drawer physically opens (which
# the already-open branch depends on), so a failed open must put it back rather
# than leave committed state describing a drawer that never moved.
# ---------------------------------------------------------------------------


class TestFailedOpenRollsBackTheReservation:
    def test_a_failed_open_leaves_no_new_reservation(self, inc_service, monkeypatch):
        inc = inc_service
        inc.initialize(driver="mock")
        resource = DRAWER_ID_TO_RESOURCE[1]

        def _boom(*_args, **_kwargs):
            raise RuntimeError("drawer jammed")

        monkeypatch.setattr(inc._DRIVER, "open_drawer", _boom)

        res = inc.open_drawer(1, reserved=True, plate_id=7)
        assert res.get("success") is False

        state = inc._RESOURCE_MANAGER.get_all()[resource]
        assert (
            state.get("reserved_for") is None
        ), "the drawer never opened, so it must not be recorded as reserved for a plate"

    def test_a_failed_open_restores_the_reservation_it_replaced(self, inc_service, monkeypatch):
        """The rollback is a restore, not a clear."""
        inc = inc_service
        inc.initialize(driver="mock")
        resource = DRAWER_ID_TO_RESOURCE[1]

        # Drawer 1 already reserved for plate 7 by an earlier, successful open.
        assert inc.open_drawer(1, reserved=True, plate_id=7).get("success")
        assert inc.close_drawer(1, plate_id=7).get("success")
        assert inc._RESOURCE_MANAGER.get_all()[resource]["reserved_for"] == 7

        # A later open that clears the reservation (reserved=False) then fails.
        def _boom(*_args, **_kwargs):
            raise RuntimeError("drawer jammed")

        monkeypatch.setattr(inc._DRIVER, "open_drawer", _boom)
        assert inc.open_drawer(1).get("success") is False

        assert (
            inc._RESOURCE_MANAGER.get_all()[resource]["reserved_for"] == 7
        ), "a failed open must not clear a reservation that was standing before it"

    def test_a_successful_open_keeps_its_reservation(self, inc_service):
        """The rollback must not fire on the happy path."""
        inc = inc_service
        inc.initialize(driver="mock")
        resource = DRAWER_ID_TO_RESOURCE[1]

        assert inc.open_drawer(1, reserved=True, plate_id=7).get("success")
        assert inc._RESOURCE_MANAGER.get_all()[resource]["reserved_for"] == 7

    def test_restore_bypasses_the_conflict_checks(self):
        """An undo must not be refused by the rules that accepted the value."""
        rm = _rm()
        resource_1 = DRAWER_ID_TO_RESOURCE[1]

        rm.reserve(resource_1, 7)
        # Plate 7 is now reserved for drawer 1. reserve() would refuse to put
        # plate 7 on drawer 2 (Req 5) -- but restoring a value drawer 2 already
        # held must still work, or a rollback could fail and leave the very
        # divergence it exists to repair.
        rm.restore_drawer_reservation(2, 7)
        assert rm.get_all()[DRAWER_ID_TO_RESOURCE[2]]["reserved_for"] == 7

    def test_reservation_reader_matches_what_was_applied(self):
        rm = _rm()
        assert rm.reservation_of_drawer(1) is None
        rm.apply_open_drawer(1, reserved=True, plate_id=42)
        assert rm.reservation_of_drawer(1) == 42
        rm.apply_open_drawer(1, reserved=False)
        assert rm.reservation_of_drawer(1) is None


# ---------------------------------------------------------------------------
# M-IN7: a driver either reads the drawer back from the device or remembers
# what it last commanded. Same UO, different guarantee -- declared by the driver
# instead of inferred from its name.
# ---------------------------------------------------------------------------


class TestDrawerVerificationIsDeclaredNotInferred:
    def test_each_driver_declares_whether_it_reads_the_drawer_back(self):
        from execution_node.ex_node_types.incubator.drivers.mock import MockDriver
        from execution_node.ex_node_types.incubator.drivers.PLR_inheco import InhecoDriver

        # PLR probes request_drawer_status and confirms with _verify_drawer_status.
        assert InhecoDriver.VERIFIES_DRAWER_STATE is True
        # The mock has no hardware, so its memory IS the device.
        assert MockDriver.VERIFIES_DRAWER_STATE is True

    def test_the_default_is_conservative(self):
        """A driver that has not said it verifies is assumed not to."""
        from execution_node.ex_node_types.incubator.primitives import IncubatorDriverBase

        assert IncubatorDriverBase.VERIFIES_DRAWER_STATE is False

    def test_the_claim_matches_what_the_driver_actually_does(self):
        """Guards the declaration against drifting away from the code.

        A driver claiming to verify must reach the device in find_open_drawer,
        not answer from a tracked attribute.
        """
        import inspect

        from execution_node.ex_node_types.incubator.drivers.PLR_inheco import InhecoDriver

        # The device read lives on read_door_positions (SiLA GetDoorStatus).
        # find_open_drawer goes through it, so a verifying driver cannot answer
        # from memory.
        plr_src = inspect.getsource(InhecoDriver.read_door_positions)
        assert "request_drawer_statuses" in plr_src
        find_src = inspect.getsource(InhecoDriver.find_open_drawer)
        assert "read_door_positions" in find_src
        assert "_open_drawer_id" not in find_src

    def test_the_service_asks_the_capability_not_the_driver_name(self):
        """Regression: the check was `_CURRENT_DRIVER_TYPE == "PLR_inheco"`, which
        a third verifying driver would have silently failed."""
        import inspect

        src = inspect.getsource(incubator_service._drawer_already_open)
        assert "PLR_inheco" not in src
        assert "_driver_verifies_drawer_state" in src

    def test_access_state_reports_how_much_open_drawer_id_is_worth(self, inc_service):
        inc = inc_service
        inc.initialize(driver="mock")
        assert inc.get_access_state()["drawer_state_verified"] is True

    def test_a_non_verifying_driver_warns_when_it_cannot_see_a_prior_drawer(
        self, inc_service, monkeypatch, caplog
    ):
        inc = inc_service
        inc.initialize(driver="mock")
        # Present the mock as a driver that only remembers what it commanded.
        monkeypatch.setattr(type(inc._DRIVER), "VERIFIES_DRAWER_STATE", False)

        assert inc.get_access_state()["drawer_state_verified"] is False
        with caplog.at_level(logging.WARNING):
            assert inc.open_drawer(1).get("success")

        assert any(
            "does not read drawer state back" in record.getMessage() for record in caplog.records
        ), "the session-memory-only caveat must be stated, not left to a comment"


# ---------------------------------------------------------------------------
# M-CF-RESOURCE-STALE (incubator half): the row was raised against the
# centrifuge but noted that this manager has the same construction-time-only
# hydrate. Reservation conflicts (Req 4/5) are rules about OTHER drawers, so a
# session-old view is exactly what lets a double reservation through.
# ---------------------------------------------------------------------------


class _FakeIncReadConn:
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


class _FakeIncReadEngine:
    def __init__(self, rows=(), raise_on_read: bool = False):
        self.rows = list(rows)
        self.selects: list = []
        self.raise_on_read = raise_on_read

    def connect(self):
        return _FakeIncReadConn(self)

    def begin(self):
        return _FakeIncReadConn(self)


class TestIncubatorOccupancyIsRereadBeforeItGates:
    def _manager(self, engine):
        mgr = _rm()  # device_id=None → in-memory
        mgr._device_id = 4
        mgr._engine = engine
        mgr._db_available = True
        return mgr

    def test_a_reservation_taken_by_a_peer_becomes_visible(self):
        """Req 5: one drawer per plate, judged against current state."""
        drawer_2 = DRAWER_ID_TO_RESOURCE[2]

        # Nothing in memory: reserving plate 42 on drawer 1 is fine.
        offline = _rm()
        offline.validate_open_drawer(1, reserved=True, plate_id=42)

        # Same start, but the DB says drawer 2 already reserves plate 42.
        mgr = self._manager(_FakeIncReadEngine(rows=[(drawer_2, "available", None, None, 42)]))
        with pytest.raises(ResourceConflictError):
            mgr.validate_open_drawer(1, reserved=True, plate_id=42)

    def test_a_load_is_judged_against_current_occupancy(self):
        """Req 6: a peer's plate in the drawer must block a different load."""
        drawer_1 = DRAWER_ID_TO_RESOURCE[1]
        mgr = self._manager(_FakeIncReadEngine(rows=[(drawer_1, "occupied", 9, None, None)]))
        with pytest.raises(ResourceConflictError):
            mgr.validate_close_drawer(1, plate_id=42)

    def test_an_unreserved_open_does_not_query(self):
        """reserved=False validates nothing, so it must not pay for a round-trip."""
        mgr = self._manager(_FakeIncReadEngine(rows=[]))
        mgr.validate_open_drawer(1, reserved=False)
        assert mgr._engine.selects == []

    def test_an_empty_close_does_not_query(self):
        mgr = self._manager(_FakeIncReadEngine(rows=[]))
        mgr.validate_close_drawer(1, plate_id=None)
        assert mgr._engine.selects == []

    def test_reads_stay_in_memory(self):
        mgr = self._manager(_FakeIncReadEngine(rows=[]))
        mgr.get_all()
        mgr.get_all()
        assert mgr._engine.selects == [], "get_all must not query per poll"

    def test_a_database_blip_does_not_block_the_operation(self, caplog):
        mgr = self._manager(_FakeIncReadEngine(raise_on_read=True))
        with caplog.at_level(logging.WARNING):
            assert mgr.refresh_from_db() is False
            mgr.validate_open_drawer(1, reserved=True, plate_id=42)
        assert any("last known state" in r.getMessage() for r in caplog.records)
