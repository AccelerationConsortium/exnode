"""
DatabaseManager per-category isolation (C4)
> ExNodeFactory

One process can host several ExNodes. get_database_manager must return a
DISTINCT manager per (device_category, source_name) so each service's
category-scoped device discovery resolves the RIGHT devices.id. A single
first-wins singleton made every service share the first-discovered device, so an
incubator status write could clobber the centrifuge's row.
"""

import pytest

from execution_node.core import database
from execution_node.core.database import DatabaseManager


@pytest.fixture(autouse=True)
def _reset_managers():
    # Isolate module-global manager state around each test.
    database.set_database_manager(None)
    yield
    database.set_database_manager(None)


def test_distinct_managers_per_category_with_correct_category():
    cf = database.get_database_manager(
        device_category="centrifuge", source_name="centrifuge_service"
    )
    inc = database.get_database_manager(
        device_category="incubator", source_name="incubator_service"
    )

    assert cf is not inc, "each category must get its own manager"
    assert cf.device_category == "centrifuge"
    # Pre-fix (first-wins singleton) this was "centrifuge" — the contamination.
    assert inc.device_category == "incubator"


def test_same_key_returns_cached_instance():
    a = database.get_database_manager(device_category="incubator", source_name="incubator_service")
    b = database.get_database_manager(device_category="incubator", source_name="incubator_service")
    assert a is b


def test_override_is_returned_for_every_category():
    sentinel = DatabaseManager(device_category="device", source_name="test")
    database.set_database_manager(sentinel)

    assert database.get_database_manager(device_category="centrifuge") is sentinel
    assert database.get_database_manager(device_category="incubator") is sentinel


def test_reset_clears_override_and_rebuilds_per_category():
    sentinel = DatabaseManager(device_category="device", source_name="test")
    database.set_database_manager(sentinel)
    assert database.get_database_manager(device_category="centrifuge") is sentinel

    database.set_database_manager(None)  # reset

    cf = database.get_database_manager(
        device_category="centrifuge", source_name="centrifuge_service"
    )
    assert cf is not sentinel
    assert cf.device_category == "centrifuge"


class _RecordingEngine:
    """Minimal SQLAlchemy-engine stand-in that records executed statement params."""

    def __init__(self):
        self.writes = []

    def connect(self):
        engine = self

        class _Conn:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, _stmt, params=None):
                engine.writes.append(params or {})

            def commit(self):
                pass

        return _Conn()


def test_two_devices_in_one_process_write_status_to_their_own_rows():
    """A multi-device node (docs/MULTI_DEVICE_NODE.md): incubator + centrifuge.

    Two devices in one process: incubator (device 4) connects first, then the
    centrifuge (device 5). A centrifuge status write with NO explicit device_id must
    land on the centrifuge's row (5), not the incubator's (4). A first-wins
    singleton would share the incubator's manager, so the write would hit device 4.
    """
    from execution_node.core.status_manager import StatusManager

    # Incubator manager created FIRST (simulates it connecting first in the process).
    m_inc = database.get_database_manager(
        device_category="incubator", source_name="incubator_service"
    )
    m_inc._device_id = 4  # simulate category discovery (no live DB in tests)
    m_inc.engine = _RecordingEngine()

    m_cf = database.get_database_manager(
        device_category="centrifuge", source_name="centrifuge_service"
    )
    m_cf._device_id = 5
    m_cf.engine = _RecordingEngine()

    # Status writes with NO explicit device_id: the path non-connect UOs use
    # (they fall back to the manager's own device_id).
    StatusManager(device_category="centrifuge", source_name="centrifuge_service").set("running")
    StatusManager(device_category="incubator", source_name="incubator_service").set("idle")

    cf_targets = [w["device_id"] for w in m_cf.engine.writes]
    inc_targets = [w["device_id"] for w in m_inc.engine.writes]

    # Each device's status landed on its OWN row — no cross-contamination.
    assert cf_targets == [5], f"centrifuge status hit rows {cf_targets}, expected [5]"
    assert inc_targets == [4], f"incubator status hit rows {inc_targets}, expected [4]"


# -----------------------------------------------------------------------------
# One engine per database, shared by the whole process
# -----------------------------------------------------------------------------
# A manager per (device_category, source_name) is right: each writes status to
# its own devices row. A connection POOL per manager is not. A host running two
# devices in one process holds six managers against one database; a pool each
# would hold twelve connections where two would do, and a server with no
# connection slots left refuses device lookups, which then look exactly like
# "this device configures no driver".

_URL_ONE = "postgresql://u:p@localhost:5432/shared_engine_one"
_URL_TWO = "postgresql://u:p@localhost:5432/shared_engine_two"

#: What a two-device host creates, as the running code requests it.
_TWO_DEVICE_HOST_MANAGERS = (
    ("device", "exnode_agent"),
    ("incubator", "exnode_agent"),
    ("incubator", "incubator_service"),
    ("incubator", "incubator_resource_manager"),
    ("centrifuge", "exnode_agent"),
    ("centrifuge", "centrifuge_service"),
)


def test_managers_on_one_database_share_its_engine(monkeypatch):
    """Separate identities, one pool. Both halves matter."""
    monkeypatch.setenv("DATABASE_URL", _URL_ONE)

    incubator = database.get_database_manager(
        device_category="incubator", source_name="incubator_service"
    )
    centrifuge = database.get_database_manager(
        device_category="centrifuge", source_name="centrifuge_service"
    )

    assert incubator is not centrifuge, "each device must keep its own identity"
    assert incubator.engine is centrifuge.engine, "one database means one pool"


def test_a_second_database_gets_its_own_engine(monkeypatch):
    """The arm reads positions from one database and devices from another.

    Sharing a pool between them would hand one database's connections to the
    other, which is the bug the two URLs exist to prevent.
    """
    monkeypatch.setenv("DATABASE_URL", _URL_ONE)

    lab = database.get_database_manager(device_category="centrifuge", source_name="node")
    exnode = database.get_database_manager(
        device_category="exnode", source_name="exnode_db", database_url=_URL_TWO
    )

    assert lab.engine is not exnode.engine
    assert exnode.database_url == _URL_TWO


def test_a_two_device_host_opens_one_pool_not_six(monkeypatch):
    """The regression this exists for, with the real shape of a real host."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/one_pool_not_six")
    built: list[str] = []
    real_create_engine = database.create_engine
    monkeypatch.setattr(
        database,
        "create_engine",
        lambda url, **kw: (built.append(url), real_create_engine(url, **kw))[1],
    )

    for category, source in _TWO_DEVICE_HOST_MANAGERS:
        database.get_database_manager(device_category=category, source_name=source)

    assert len(built) == 1, (
        f"{len(_TWO_DEVICE_HOST_MANAGERS)} managers against one database built "
        f"{len(built)} pools; each holds connections open for the life of the process"
    )


def test_an_injected_engine_overrides_only_its_own_manager(monkeypatch):
    """Test injection has to keep working, and must not leak between managers.

    Six test files assign a fake engine straight onto a manager. Had the shared
    engine been exposed as a property, those assignments would have failed, or
    worse, replaced the engine every other manager was using.
    """
    monkeypatch.setenv("DATABASE_URL", _URL_ONE)

    one = database.get_database_manager(device_category="centrifuge", source_name="a")
    two = database.get_database_manager(device_category="centrifuge", source_name="b")
    shared = one.engine
    sentinel = _RecordingEngine()

    one.engine = sentinel

    assert one.engine is sentinel
    assert two.engine is shared, "injecting into one manager must not disturb another"


def test_the_same_database_spelled_two_ways_is_one_pool(monkeypatch):
    """pg8000 is implied, so naming it must not split the pool in two."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/spelled_two_ways")

    implied = database.get_database_manager(device_category="incubator", source_name="x")
    explicit = database.get_database_manager(
        device_category="incubator",
        source_name="y",
        database_url="postgresql+pg8000://u:p@localhost:5432/spelled_two_ways",
    )

    assert implied.engine is explicit.engine
