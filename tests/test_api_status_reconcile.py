"""
API Device-Status Reconcile Tests
> ExNodeFactory

Unit tests for the cold-start ``devices.status`` reconciliation in
``execution_node.api._reconcile_device_status``.

The reconcile mirrors the authoritative in-memory execution state onto the DB
display column. It never clears a LIVE fault (STATE_MODEL forbids automatic
ERROR recovery) and never queries hardware — it reads the cached ``driver.state``.
No real database or hardware is required; the DB manager and driver accessor are
patched.
"""

from execution_node.core.constants import DB_STATUS_DISCONNECTED


class _FakeDB:
    """Minimal stand-in for DatabaseManager (never touches a real DB)."""

    def __init__(self, available=True, device_id=1):
        self._available = available
        self._device_id = device_id
        self.updated = []
        #: (device_id, status) per write — the reconcile spans several rows now,
        #: so which row got which status is the part worth asserting.
        self.writes = []

    def discover_device(self):
        return None

    @property
    def is_available(self):
        return self._available

    @property
    def device_id(self):
        return self._device_id

    def update_device_status(self, status, device_id=None):
        resolved = device_id if device_id is not None else self._device_id
        self.updated.append(status)
        self.writes.append((resolved, status))
        return True


class _FakeDriver:
    def __init__(self, state):
        self.state = state


def _returns(value):
    """A zero-arg get_driver stub. Binds ``value`` now, not at call time."""

    def _get():
        return value

    return _get


def _patch(monkeypatch, db, driver, exnode_type="centrifuge"):
    """Patch the DB manager and give exactly ONE ExNode Type a live driver.

    Every discovered type is stubbed, not just the one under test: the reconcile
    now scans them all, so leaving the others unpatched would let a driver left
    behind by another test decide the result.
    """
    import importlib

    from execution_node import api
    from execution_node.ex_node_types import registry

    monkeypatch.setattr(api, "get_database_manager", lambda *a, **k: db)
    for name in registry.list_names():
        try:
            service = importlib.import_module(f"execution_node.ex_node_types.{name}.service")
        except ImportError:
            continue
        monkeypatch.setattr(
            service, "get_driver", _returns(driver if name == exnode_type else None)
        )
    return api


class TestReconcileDeviceStatus:
    def test_baseline_disconnected_when_no_driver(self, monkeypatch):
        """Fresh boot (no driver session) → 'disconnected'.

        Not 'ready': STATE_MODEL defines READY as all preconditions satisfied,
        which a device with no driver session does not have. HeaderStatus maps
        'ready' to a green indicator, so the old baseline made every device look
        connected after a restart -- the symptom this reconcile prevents.
        """
        db = _FakeDB()
        api = _patch(monkeypatch, db, driver=None)
        assert api._reconcile_device_status() is True
        assert db.updated == [DB_STATUS_DISCONNECTED]

    def test_mirrors_idle_when_connected_idle(self, monkeypatch):
        """Connected + in-memory IDLE (state 1) → 'idle'."""
        db = _FakeDB()
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=1))
        assert api._reconcile_device_status() is True
        assert db.updated == ["idle"]

    def test_preserves_live_error(self, monkeypatch):
        """Connected + in-memory ERROR (state 4) → keeps 'error' (no auto-recovery)."""
        db = _FakeDB()
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=4))
        assert api._reconcile_device_status() is True
        assert db.updated == ["error"]

    def test_preserves_live_estop_as_error(self, monkeypatch):
        """E_STOP (state 5) maps to the DB-safe 'error' — the fault stays visible."""
        db = _FakeDB()
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=5))
        assert api._reconcile_device_status() is True
        assert db.updated == ["error"]

    def test_skips_when_db_unavailable(self, monkeypatch):
        """DB not reachable (device_id unresolved) → no write, returns False."""
        db = _FakeDB(available=False, device_id=None)
        api = _patch(monkeypatch, db, driver=None)
        assert api._reconcile_device_status() is False
        assert db.updated == []

    def test_indeterminate_state_does_not_clobber(self, monkeypatch):
        """Connected but unreadable state → don't risk overwriting a real fault."""
        db = _FakeDB()
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=None))
        assert api._reconcile_device_status() is False
        assert db.updated == []


class TestStatusIsDeviceAgnostic:
    """/status and the reconcile must not hardcode the centrifuge service.

    A node running only an incubator would otherwise report
    ``not_initialized`` however healthy it was, and its persisted devices.status
    mirror would never track the live driver. Neither caller has any reason to
    care which ExNode Type is present.
    """

    def test_reconcile_mirrors_a_non_centrifuge_driver(self, monkeypatch):
        db = _FakeDB()
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=1), exnode_type="incubator")

        assert api._reconcile_device_status() is True
        assert db.updated == [
            "idle"
        ], "a connected incubator was mirrored as the no-driver baseline"

    def test_live_lookup_finds_the_connected_type_and_names_it(self, monkeypatch):
        db = _FakeDB()
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=2), exnode_type="incubator")

        live = api._live_exnode_service()

        assert live is not None, "no ExNode Type reported a driver"
        name, _service, driver = live
        assert name == "incubator"
        assert driver.state == 2

    def test_live_lookup_returns_none_when_nothing_is_connected(self, monkeypatch):
        api = _patch(monkeypatch, _FakeDB(), driver=None, exnode_type="none")

        assert api._live_exnode_service() is None

    def test_a_type_that_raises_does_not_hide_the_others(self, monkeypatch):
        """One broken service must not blank out the whole endpoint."""
        import importlib

        from execution_node import api
        from execution_node.ex_node_types import registry

        names = sorted(registry.list_names())
        assert len(names) > 1, "need at least two ExNode Types to test isolation"

        # Break the FIRST type in scan order so the loop has to survive it and
        # keep going rather than returning None.
        broken, working = names[0], names[-1]

        def _raise():
            raise RuntimeError("driver accessor exploded")

        for name in names:
            try:
                service = importlib.import_module(f"execution_node.ex_node_types.{name}.service")
            except ImportError:
                continue
            if name == broken:
                monkeypatch.setattr(service, "get_driver", _raise)
            else:
                monkeypatch.setattr(
                    service,
                    "get_driver",
                    _returns(_FakeDriver(state=3) if name == working else None),
                )

        live = api._live_exnode_service()

        assert live is not None
        assert live[0] == working

    def test_status_endpoint_reports_the_live_type_not_centrifuge(self, monkeypatch):
        from fastapi.testclient import TestClient

        from execution_node import api

        _patch(monkeypatch, _FakeDB(), driver=_FakeDriver(state=2), exnode_type="incubator")

        body = TestClient(api.app).get("/status").json()

        assert body["exnode_type"] == "incubator"
        assert body["init_state_text"] == "ready"
        assert body["init_state"] == 2

    def test_status_endpoint_says_not_initialized_when_nothing_is_connected(self, monkeypatch):
        from fastapi.testclient import TestClient

        from execution_node import api

        _patch(monkeypatch, _FakeDB(), driver=None, exnode_type="none")

        body = TestClient(api.app).get("/status").json()

        assert body["init_state_text"] == "not_initialized"
        assert body["exnode_type"] is None

    def test_selection_is_deterministic_when_two_types_are_live(self, monkeypatch):
        """One device per process means this should not happen — so pin it down.

        If it ever does, the node must report the same type on every call rather
        than whatever order the filesystem handed the registry. list_names is
        patched to a deliberately unsorted order so the sort is observable: without
        it, discovery order would win and the answer would follow directory layout.
        """
        import importlib

        from execution_node import api
        from execution_node.ex_node_types import registry

        unsorted_order = ["incubator", "centrifuge"]
        assert unsorted_order != sorted(unsorted_order), "the fixture must not be pre-sorted"
        monkeypatch.setattr(registry, "list_names", lambda: list(unsorted_order))

        for name in unsorted_order:
            service = importlib.import_module(f"execution_node.ex_node_types.{name}.service")
            # Both are live; only the sort decides.
            live = True
            monkeypatch.setattr(
                service, "get_driver", _returns(_FakeDriver(state=2) if live else None)
            )

        assert api._live_exnode_service()[0] == "centrifuge"


class TestReconcileCoversEveryDeviceOnThisPC:
    """The reset used to write ONE row -- ``db.device_id``, the auto-discovered
    device. A node runs several devices (docs/MULTI_DEVICE_NODE.md), so every
    other row kept whatever status the previous process died holding: a device
    still reading as connected on the Devices page with no session behind it.
    That page renders devices.status directly, so a stale value there claims
    hardware is in hand when nothing is.
    """

    def test_every_pc_device_is_reset_not_just_the_discovered_one(self, monkeypatch):
        db = _FakeDB(device_id=7)
        api = _patch(monkeypatch, db, driver=None)
        monkeypatch.setattr(api, "_connected_device_ids", lambda _db: [2, 3, 7])

        assert api._reconcile_device_status() is True
        assert sorted(db.writes) == [
            (2, DB_STATUS_DISCONNECTED),
            (3, DB_STATUS_DISCONNECTED),
            (7, DB_STATUS_DISCONNECTED),
        ]

    def test_a_live_session_keeps_its_state_while_its_peers_are_reset(self, monkeypatch):
        """Device 3 holds a live ERROR; resetting it would be an automatic fault
        recovery, which STATE_MODEL forbids. Its peers still get the baseline."""
        db = _FakeDB(device_id=3)
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=4), exnode_type="incubator")
        monkeypatch.setattr(api, "_connected_device_ids", lambda _db: [2, 3])

        assert api._reconcile_device_status() is True
        assert sorted(db.writes) == [(2, DB_STATUS_DISCONNECTED), (3, "error")]

    def test_an_unreadable_live_state_leaves_only_that_row_alone(self, monkeypatch):
        """One indeterminate device must not block the others from being reset --
        it used to return False and write nothing at all."""
        db = _FakeDB(device_id=3)
        api = _patch(monkeypatch, db, driver=_FakeDriver(state=None), exnode_type="incubator")
        monkeypatch.setattr(api, "_connected_device_ids", lambda _db: [2, 3])

        assert api._reconcile_device_status() is True
        assert db.writes == [
            (2, DB_STATUS_DISCONNECTED)
        ], "device 3 was written despite an unknown state"

    def test_it_falls_back_to_the_discovered_device_when_no_pc_row_matches(self, monkeypatch):
        """A one-device node whose pc_device_connections are not seeded still has
        to be reset -- this is the pre-existing behaviour and must survive."""
        db = _FakeDB(device_id=9)
        api = _patch(monkeypatch, db, driver=None)
        monkeypatch.setattr(api, "_connected_device_ids", lambda _db: [])

        assert api._reconcile_device_status() is True
        assert db.writes == [(9, DB_STATUS_DISCONNECTED)]

    def test_no_devices_at_all_writes_nothing(self, monkeypatch):
        db = _FakeDB(device_id=None)
        api = _patch(monkeypatch, db, driver=None)
        monkeypatch.setattr(api, "_connected_device_ids", lambda _db: [])

        assert api._reconcile_device_status() is False
        assert db.writes == []

    def test_a_failure_listing_pc_devices_still_resets_the_discovered_one(self, monkeypatch):
        """The device list is a DB read and can fail; losing it must not mean
        losing the reset entirely."""
        db = _FakeDB(device_id=4)
        api = _patch(monkeypatch, db, driver=None)

        def _explode(_db):
            raise RuntimeError("pc lookup failed")

        monkeypatch.setattr(api, "_connected_device_ids", _explode)

        assert api._reconcile_device_status() is True
        assert db.writes == [(4, DB_STATUS_DISCONNECTED)]
