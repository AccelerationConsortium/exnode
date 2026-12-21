"""
API layer regression tests.
> ExNodeFactory

H-CORE1: endpoints that do blocking (synchronous pg8000) DB I/O must be declared
as plain ``def`` so Starlette dispatches them to a threadpool. If they were
``async def`` the blocking call would run on the event loop and stall every
other request. These tests pin that invariant so a future edit can't silently
reintroduce the freeze.
"""

from __future__ import annotations

import inspect
import os
import pathlib

import pytest
from fastapi.testclient import TestClient
from starlette.middleware.cors import CORSMiddleware

from execution_node.api import app, ready, resolve_cors_origins

# Endpoints whose bodies perform blocking DB round-trips (get_db()/conn.execute).
_BLOCKING_DB_ENDPOINTS = {
    "ready",
    "db_status",
    "db_discovery",
    "db_bootstrap",
    "db_devices",
    "db_nodes",
    "db_resources",
    "db_logs",
    "db_tasks",
    "db_task_by_id",
    "db_update_task_status",
    # The plate registry. Same blocking pg8000 round-trip as the rest -- these
    # were written async and are listed here so that cannot recur.
    "db_plates",
    "db_create_plate",
    "db_labware_types",
}


def _endpoints_by_name() -> dict:
    return {r.endpoint.__name__: r.endpoint for r in app.routes if hasattr(r, "endpoint")}


def test_blocking_db_endpoints_are_sync_threadpool_dispatched():
    eps = _endpoints_by_name()
    missing = _BLOCKING_DB_ENDPOINTS - eps.keys()
    assert not missing, f"expected endpoints not registered: {sorted(missing)}"

    async_offenders = sorted(
        name for name in _BLOCKING_DB_ENDPOINTS if inspect.iscoroutinefunction(eps[name])
    )
    assert (
        not async_offenders
    ), f"blocking DB endpoints declared async (would block the event loop): {async_offenders}"


def test_ready_endpoint_runs_as_plain_sync_callable():
    # Now that it is sync, it can be invoked directly (no event loop) and still
    # returns a usable payload even when the database is unavailable.
    assert not inspect.iscoroutinefunction(ready)
    result = ready()
    assert result["ready"] is True
    assert "db_connected" in result


# ---------------------------------------------------------------------------
# CORS origin allow-list -- findings M-DOC1 and L7
#
# The env var was documented but never read, leaving the origin allow-list a
# hardcoded wildcard. Wiring it up made a previously inert setting live, which is
# exactly the kind of change that silently locks a remote UI out, so the parse
# rules are pinned here. The resolver is tested directly because the middleware is
# configured at import time and cannot be re-parameterized per test.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ["*"]),  # unset -> permissive default, remote access keeps working
        ("*", ["*"]),
        ("", ["*"]),  # empty value must not yield an empty (deny-all) allow-list
        ("   ", ["*"]),
        (",,", ["*"]),
        ("http://198.51.100.5:8880", ["http://198.51.100.5:8880"]),
        (
            "http://localhost:8880,http://127.0.0.1:8880",
            ["http://localhost:8880", "http://127.0.0.1:8880"],
        ),
        # Whitespace and stray empty entries are tolerated: .env files collect both.
        (" http://a:1 , , http://b:2 ,", ["http://a:1", "http://b:2"]),
    ],
)
def test_resolve_cors_origins(raw, expected):
    assert resolve_cors_origins(raw) == expected


def test_empty_cors_value_never_denies_every_origin():
    # A blank EXNODE_CORS_ORIGINS= line is a plausible .env typo. Falling through to
    # [] would reject every browser origin with no server-side error to explain it.
    for blank in ("", "   ", ",", " , "):
        assert resolve_cors_origins(blank) == ["*"]


def test_wildcard_disables_credentials_but_pinned_origins_enable_them():
    # Browsers refuse credentialed requests against "*", so advertising
    # allow_credentials alongside a wildcard promises something that never works.
    assert "*" in resolve_cors_origins(None)
    assert "*" not in resolve_cors_origins("http://198.51.100.5:8880")


def test_cors_middleware_is_installed_with_resolved_origins():
    # Guards the wiring itself: the middleware must consume resolve_cors_origins()
    # output, not a hardcoded list.
    cors = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors) == 1, "expected exactly one CORSMiddleware on the app"

    kwargs = cors[0].kwargs
    origins = kwargs["allow_origins"]
    assert origins == resolve_cors_origins(os.getenv("EXNODE_CORS_ORIGINS"))
    # The credentials flag must track the wildcard, in whichever mode the env sets.
    assert kwargs["allow_credentials"] is ("*" not in origins)


class TestReadyStatusContract:
    """Every ExNode Type must publish the keys the UI scopes listings by.

    The UI polls each ExNode's /ready to work out which device a session holds,
    then narrows Resources, Tasks and Logs to it. An ExNode that omits
    ``session_device_id`` is never recognised as connected, and "auto" scope
    silently WIDENS to every device on the PC instead of narrowing to one --
    which is what the plate reader did: it published only ``device_id``.

    Nothing failed when that happened. The pages simply showed more than they
    should have, which is why this is a test and not a code comment.
    """

    #: Keys the UI reads off /{exnode}/ready. Adding an ExNode Type without
    #: these makes it invisible to the listing scope.
    REQUIRED_KEYS = ("ready", "driver_initialized", "session_device_id")

    def _exnode_services(self):
        import importlib

        from execution_node.ex_node_types import registry

        registry.refresh()
        for name in sorted(registry.list_names()):
            try:
                service = importlib.import_module(f"execution_node.ex_node_types.{name}.service")
            except ImportError:  # pragma: no cover - optional deps
                continue
            if hasattr(service, "get_ready_status"):
                yield name, service

    def test_every_exnode_publishes_the_scoping_keys(self):
        missing = {}
        for name, service in self._exnode_services():
            status = service.get_ready_status()
            absent = [k for k in self.REQUIRED_KEYS if k not in status]
            if absent:
                missing[name] = absent
        assert not missing, (
            f"ExNode Types missing /ready keys the UI scopes by: {missing}. "
            "Without session_device_id the listing pages fall back to showing "
            "every device instead of the connected one."
        )

    def test_ui_knows_every_exnode_the_backend_serves(self):
        """The UI keeps its own list of ExNode segments, in TypeScript.

        A backend ExNode absent from it is never polled for readiness, so it can
        never be seen as connected however correct its /ready is -- and the
        listing pages' "auto" scope then widens to every device instead of
        narrowing to the connected one. Nothing raises; a filter just stops
        filtering, which is why this is checked here.
        """
        import re

        source = pathlib.Path("ui/src/lib/exnodeTypes.ts").read_text()
        match = re.search(r"SUPPORTED_EXNODES = \[(.*?)\]", source, re.S)
        assert match, "SUPPORTED_EXNODES not found in ui/src/lib/exnodeTypes.ts"
        listed = set(re.findall(r"'([a-z_]+)'", match.group(1)))

        from execution_node.ex_node_types import registry

        registry.refresh()
        backend = set(registry.list_names())

        assert backend <= listed, (
            f"ExNode Types the backend serves but the UI never polls: "
            f"{sorted(backend - listed)}. Add them to SUPPORTED_EXNODES in "
            "ui/src/lib/exnodeTypes.ts."
        )

    def test_ui_maps_a_category_for_every_exnode(self):
        """Every ExNode segment must be reachable from some DB category.

        dbCategoryToExnodeName translates device_types.category into the segment
        an ExNode mounts at. The two are deliberately not identical (a
        lab may file a centrifuge under 'sample_handling'), so an unmapped
        segment leaves pages unable to tell which ExNode owns a device.
        """
        import re

        source = pathlib.Path("ui/src/lib/exnodeTypes.ts").read_text()
        body = source[source.index("function dbCategoryToExnodeName") :]
        mapped = set(re.findall(r"return '([a-z_]+)'", body))

        from execution_node.ex_node_types import registry

        registry.refresh()
        backend = set(registry.list_names())

        assert backend <= mapped, (
            f"ExNode Types with no category mapping: {sorted(backend - mapped)}. "
            "Add a branch to dbCategoryToExnodeName in ui/src/lib/exnodeTypes.ts."
        )

    def test_the_category_mapping_is_not_duplicated(self):
        """It was copied three times, and adding an ExNode updated two of them.

        The stale copy answered null for the new category, so the pages built on
        it silently stopped resolving which ExNode owned a device.
        """
        ui_src = pathlib.Path("ui/src")
        defining = sorted(
            str(f.relative_to(ui_src.parent.parent))
            for f in ui_src.rglob("*.ts*")
            if "function dbCategoryToExnodeName" in f.read_text(encoding="utf-8")
        )
        assert defining == ["ui/src/lib/exnodeTypes.ts"], (
            f"dbCategoryToExnodeName is defined in {defining}. It must exist once, "
            "in ui/src/lib/exnodeTypes.ts, and be imported everywhere else."
        )


# ---------------------------------------------------------------------------
# Plate registry (/db/plates, /db/labware_types)
# ---------------------------------------------------------------------------
#
# The reader's Plate tab is built on these. Two behaviours matter enough to pin:
# a deployment that has not applied db/21_plates.sql must still be able to drive
# the device, and an empty barcode field must not become a stored empty string --
# the unique index would then permit exactly one unlabelled plate, and the second
# operator to leave the field blank would be told their plate already exists.


class _FailingDB:
    """Available, but every query raises -- i.e. db/21_plates.sql not applied."""

    is_available = True

    class engine:  # noqa: N801 - mirrors the attribute it stands in for
        @staticmethod
        def connect():
            raise RuntimeError('relation "plates" does not exist')

        @staticmethod
        def begin():
            raise RuntimeError('relation "plates" does not exist')


def test_plate_endpoints_degrade_with_a_reason_when_the_table_is_missing(monkeypatch):
    from execution_node import api as api_mod

    # Every plate route -- read and write -- resolves its database through
    # get_catalogue_database(), which is the seam that lets a node keep plates
    # and labware somewhere other than its own database.
    monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (_FailingDB(), False))
    monkeypatch.setattr(api_mod, "get_database_manager", lambda: _FailingDB())

    plates = api_mod.db_plates()
    assert plates["plates"] == []
    # The reason travels to the UI, which names the migration to apply. A bare
    # empty list would read as "no plates registered yet" and send an operator
    # looking for a plate that was never creatable.
    assert "plates" in plates["error"]

    labware = api_mod.db_labware_types()
    assert labware["labware_types"] == [] and labware["error"]

    created = api_mod.db_create_plate(
        api_mod.PlateCreateRequest(name="GFP timecourse"),
    )
    assert created["success"] is False and created["message"]


def test_blank_barcode_is_stored_as_null_not_empty_string(monkeypatch):
    from execution_node import api as api_mod

    captured = {}

    class _Conn:
        def execute(self, _stmt, params):
            captured.update(params)

            class _Row:
                def __getitem__(self, _i):
                    return 7

            return type("R", (), {"fetchone": staticmethod(lambda: _Row())})()

    class _DB:
        is_available = True

        class engine:  # noqa: N801
            @staticmethod
            def begin():
                import contextlib

                return contextlib.nullcontext(_Conn())

    # The route resolves its database through get_catalogue_database(), so that
    # is the seam to replace. Patching get_database_manager instead only worked
    # by way of that function's fallback, which it reaches through its OWN module
    # -- so the patch did not apply, and the test passed or failed depending on
    # whether an earlier test had left IMAGE_DATABASE_URL set.
    monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (_DB(), False))

    for blank in (None, "", "   "):
        api_mod.db_create_plate(api_mod.PlateCreateRequest(name="Plate", barcode=blank))
        assert captured["barcode"] is None, f"{blank!r} became {captured['barcode']!r}"

    result = api_mod.db_create_plate(api_mod.PlateCreateRequest(name="Plate", barcode="  BC-1  "))
    assert captured["barcode"] == "BC-1", "a real barcode must survive, trimmed"
    assert result["success"] is True
    assert result["id"] == 7


def test_plate_fields_stay_within_what_the_external_catalogue_accepts():
    """The table is kept a subset of the external catalogue's so rows can move there.

    ``barcode`` is VARCHAR(100) there. A wider field here would accept a barcode
    the eventual migration truncates -- and a truncated barcode stops identifying
    the plate at exactly the moment the two systems have to agree on which plate
    it is. Rejected at the edge, so the operator gets a field error rather than a
    raw Postgres constraint violation.
    """
    import pydantic

    from execution_node import api as api_mod

    assert api_mod.PlateCreateRequest(name="p", barcode="X" * 100).barcode
    with pytest.raises(pydantic.ValidationError):
        api_mod.PlateCreateRequest(name="p", barcode="X" * 101)

    # A blank name is accepted by the MODEL, because the catalogue names a plate from
    # a sequence in a BEFORE INSERT trigger and a caller is meant to be able to
    # leave it to the database. Whether blank is usable is a property of the
    # catalogue, not of the request, so the route decides it -- see
    # TestCreateFollowsTheCatalogue.
    assert api_mod.PlateCreateRequest(name="").name == ""
    assert api_mod.PlateCreateRequest().name is None


class _CatalogueDB:
    """Records the statement and parameters of the one query it is given.

    Used wherever a plate route's SQL is the thing under test: the two
    catalogues have different column names, so what the route *sends* is the
    behaviour, and a fake that returned rows would only prove it can read a
    list it was handed.
    """

    is_available = True

    def __init__(self):
        self.sql = ""
        self.params: dict | None = None
        self.engine = self

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, statement, params=None):
        self.sql = " ".join(str(statement).split())
        self.params = params
        return self

    def fetchall(self):
        return []


class TestCreateFollowsTheCatalogue:
    """Creating a plate must write where listing one reads.

    It did not. ``db_create_plate`` resolved ``get_database_manager()`` while the
    read routes resolved ``get_catalogue_database()``, so on a node pointed at the
    lab's operational database -- which holds devices and storage but no
    ``plates`` -- registering a plate failed outright against a table that was
    never there.
    """

    @staticmethod
    def _capturing(lab_catalogue: bool, returns=(7, "PLATE_0042")):
        """A DB that records the statement and params of the one INSERT it gets."""
        seen: dict = {}

        class _Conn:
            def execute(self, stmt, params):
                seen["sql"] = str(stmt)
                seen["params"] = params
                return type("R", (), {"fetchone": staticmethod(lambda: returns)})()

        class _DB:
            is_available = True

            class engine:  # noqa: N801 - mirrors the attribute it stands in for
                @staticmethod
                def begin():
                    import contextlib

                    return contextlib.nullcontext(_Conn())

        return _DB(), seen, lab_catalogue

    def test_the_catalogue_is_written_not_the_nodes_own_database(self, monkeypatch):
        from execution_node import api as api_mod

        db, seen, flag = self._capturing(lab_catalogue=True)
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, flag))
        # Left deliberately broken: reaching for it at all is the bug.
        monkeypatch.setattr(
            api_mod,
            "get_database_manager",
            lambda *_a, **_k: pytest.fail("create must not use the node's own database"),
        )

        result = api_mod.db_create_plate(api_mod.PlateCreateRequest(name="GFP timecourse"))
        assert result["success"] is True

    def test_a_blank_name_reaches_the_lab_catalogue_as_null(self, monkeypatch):
        """The catalogue's BEFORE INSERT trigger names the plate, so blank means NULL.

        An empty string would be stored as a plate literally named "", and the
        trigger only fires when the column arrives NULL.
        """
        from execution_node import api as api_mod

        db, seen, flag = self._capturing(lab_catalogue=True)
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, flag))

        for blank in (None, "", "   "):
            api_mod.db_create_plate(api_mod.PlateCreateRequest(name=blank))
            assert seen["params"]["name"] is None, f"{blank!r} became {seen['params']['name']!r}"

    def test_the_name_reported_back_is_the_one_the_database_chose(self, monkeypatch):
        """Echoing the request would report '' for a plate the trigger called
        PLATE_0042, and the operator would go looking for the wrong name."""
        from execution_node import api as api_mod

        db, _seen, flag = self._capturing(lab_catalogue=True, returns=(7, "PLATE_0042"))
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, flag))

        result = api_mod.db_create_plate(api_mod.PlateCreateRequest(name=""))
        assert result["name"] == "PLATE_0042"
        assert "PLATE_0042" in result["message"]

    def test_the_free_text_column_is_named_per_catalogue(self, monkeypatch):
        """The catalogue spells it ``comment``; a node's own table spells it ``notes``.
        GET /db/plates already reads the lab's back as ``notes``, so the write has
        to go to the column the read came from."""
        from execution_node import api as api_mod

        db, seen, flag = self._capturing(lab_catalogue=True)
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, flag))
        api_mod.db_create_plate(api_mod.PlateCreateRequest(name="p", notes="second shelf"))
        columns = seen["sql"].split("VALUES")[0]
        assert "comment" in columns
        assert "notes" not in columns

        db, seen, flag = self._capturing(lab_catalogue=False)
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, flag))
        api_mod.db_create_plate(api_mod.PlateCreateRequest(name="p", notes="second shelf"))
        assert "notes" in seen["sql"].split("VALUES")[0]

    def test_a_blank_name_is_refused_on_a_nodes_own_database(self, monkeypatch):
        """No trigger there and the column is NOT NULL, so a blank name would be a
        raw constraint violation. Refused with something an operator can act on,
        and nothing is sent."""
        from execution_node import api as api_mod

        db, seen, flag = self._capturing(lab_catalogue=False)
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, flag))

        result = api_mod.db_create_plate(api_mod.PlateCreateRequest(name="  "))
        assert result["success"] is False
        assert "name is required" in result["message"]
        assert seen == {}, "a refused create must not reach the database"


class TestPlatesAndLabwareFollowOneCatalogue:
    """/db/plates must read the same database the ExNode Types do.

    They diverged once. The incubator moved its catalogue to the lab's imaging
    database while this route kept reading the node's own -- so on a node whose
    DATABASE_URL pointed somewhere with no `labware_types`, the join failed and
    the route answered {"plates": [], "error": ...}. Polite, and useless: the
    dashboard THROWS on that error field, inside an unguarded Promise.all, so
    the whole plate workflow modal failed to load rather than showing no plates.
    """

    FakeDB = _CatalogueDB

    def _run(self, monkeypatch, fn, *, lab_catalogue, **kwargs):
        from execution_node import api as api_mod

        db = self.FakeDB()
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, lab_catalogue))
        getattr(api_mod, fn)(**kwargs)
        self.db = db
        return db.sql

    def test_plates_join_the_labs_table_when_configured(self, monkeypatch):
        sql = self._run(monkeypatch, "db_plates", lab_catalogue=True)
        assert "JOIN labware " in sql
        assert "labware_types" not in sql, "still joining a table the lab database lacks"

    def test_plates_join_our_table_otherwise(self, monkeypatch):
        """Every node that has not moved must behave exactly as before."""
        sql = self._run(monkeypatch, "db_plates", lab_catalogue=False)
        assert "JOIN labware_types" in sql

    def test_labware_reads_the_labs_table_when_configured(self, monkeypatch):
        sql = self._run(monkeypatch, "db_labware_types", lab_catalogue=True)
        assert "FROM labware " in sql
        assert "FROM labware_types" not in sql

    def test_labware_reads_ours_otherwise(self, monkeypatch):
        sql = self._run(monkeypatch, "db_labware_types", lab_catalogue=False)
        assert "FROM labware_types" in sql

    def test_the_response_keys_do_not_depend_on_the_schema(self, monkeypatch):
        """A caller must not have to know which database a node reads.

        The dashboard types a plate as {id, name, barcode, wells_count}; our own
        UI also reads labware_name, notes and is_active. Both
        shapes have to supply all of them.
        """
        wanted = {
            "id",
            "name",
            "barcode",
            "labware_id",
            "notes",
            "is_active",
            "external_plate_id",
            "labware_name",
            "wells_count",
            "labware_rows",
            "labware_columns",
        }
        for lab_catalogue in (True, False):
            sql = self._run(monkeypatch, "db_plates", lab_catalogue=lab_catalogue)
            missing = sorted(k for k in wanted if k not in sql)
            assert not missing, f"lab_catalogue={lab_catalogue} does not return {missing}"

    def test_the_lab_schema_is_never_asked_for_columns_it_lacks(self, monkeypatch):
        """Its plates have no notes/is_active/external_plate_id of their own."""
        sql = self._run(monkeypatch, "db_plates", lab_catalogue=True)
        assert "p.notes" not in sql
        assert "p.is_active" not in sql
        assert "p.external_plate_id" not in sql

    def test_status_is_compared_as_text_not_coalesced_into_one(self, monkeypatch):
        """In the deployed imaging database ``plates.status`` is an ENUM, not the
        VARCHAR its schema file declares.

        ``COALESCE(p.status, '')`` therefore asks Postgres to read "" as a
        plate_status, and the whole route fails with
        `invalid input value for enum plate_status: ""` -- an error about a value
        no row holds, from a query nobody changed. Casting to text compares the
        same way whichever type it is.
        """
        sql = self._run(monkeypatch, "db_plates", lab_catalogue=True)
        assert "COALESCE(p.status" not in sql
        assert "p.status::text" in sql


class TestPlateSearch:
    """The picker searches rather than pages, so the filter is the behaviour.

    It has to work identically against both catalogues, because this one route
    is what lets every node share a picker instead of each growing its own.
    """

    def _run(self, monkeypatch, *, lab_catalogue=True, **kwargs):
        from execution_node import api as api_mod

        db = _CatalogueDB()
        monkeypatch.setattr(api_mod, "get_catalogue_database", lambda: (db, lab_catalogue))
        api_mod.db_plates(**kwargs)
        return db

    def test_no_query_adds_no_filter(self, monkeypatch):
        db = self._run(monkeypatch)
        assert " AND (lower(p.name)" not in db.sql
        assert "plate_id" not in db.params

    def test_text_matches_name_barcode_and_labware(self, monkeypatch):
        db = self._run(monkeypatch, query="  GFP  ")
        assert db.params["q"] == "%gfp%", "trimmed and lowered before matching"
        for column in ("p.name", "p.barcode", "labware_name"):
            assert column in db.sql.split(" AND (lower")[1]

    def test_a_bare_number_is_an_id_not_a_substring(self, monkeypatch):
        """Typing 7 means plate 7, not every plate with a 7 in its name."""
        db = self._run(monkeypatch, query="7")
        assert db.params["plate_id"] == 7
        assert "q" not in db.params

    def test_the_labware_column_follows_the_catalogue(self, monkeypatch):
        """The lab calls it labware.labware_name; ours calls it labware_types.name.
        Searching the wrong one is a query that errors rather than one that
        quietly finds nothing, but only on the catalogue it does not match."""
        lab = self._run(monkeypatch, lab_catalogue=True, query="corning")
        assert "l.labware_name" in lab.sql.split(" AND (lower")[1]

        own = self._run(monkeypatch, lab_catalogue=False, query="corning")
        assert "lt.name" in own.sql.split(" AND (lower")[1]

    def test_the_limit_is_clamped_not_trusted(self, monkeypatch):
        """It arrives as a query parameter, so an unbounded LIMIT is a way to ask
        a node to render every plate the lab has ever registered."""
        assert self._run(monkeypatch, limit=10).params["limit"] == 10
        assert self._run(monkeypatch, limit=99999).params["limit"] == 500
        assert self._run(monkeypatch, limit=0).params["limit"] == 100, "0 means default"
        assert self._run(monkeypatch, limit=-5).params["limit"] == 1

    def test_a_superscript_does_not_take_the_request_down(self, monkeypatch):
        """``"\u00b2".isdigit()`` is True and ``int("\u00b2")`` raises, and the
        conversion runs before the route's try block -- so this returned a 500
        rather than the empty list and reason the endpoint otherwise gives."""
        db = self._run(monkeypatch, query="\u00b2")
        assert "plate_id" not in db.params, "not an id"
        assert db.params["q"] == "%\u00b2%", "searched as text instead"

    def test_a_non_ascii_digit_is_text_not_an_id(self, monkeypatch):
        """``int()`` reads an Arabic-Indic seven as 7, so this quietly returned
        plate 7 -- which is not what anyone typing it meant."""
        db = self._run(monkeypatch, query="\u0667")
        assert "plate_id" not in db.params
        assert db.params["q"] == "%\u0667%"

    def test_a_number_too_large_to_be_an_id_is_text(self, monkeypatch):
        """plates.id is a SERIAL, so nothing above int4 can be one."""
        db = self._run(monkeypatch, query="9" * 40)
        assert "plate_id" not in db.params
        assert db.params["q"] == "%" + "9" * 40 + "%"

        at_the_edge = self._run(monkeypatch, query="2147483647")
        assert at_the_edge.params["plate_id"] == 2147483647, "the largest id is still an id"

    def test_an_overlong_query_is_cut_rather_than_sent(self, monkeypatch):
        db = self._run(monkeypatch, query="x" * 500)
        assert len(db.params["q"]) == 82, "80 characters, plus the two wildcards"


class _BootstrapDB:
    """Records every statement db_bootstrap sends, and answers each with id 1."""

    is_available = True

    def __init__(self):
        self.calls: list[tuple[str, dict | None]] = []
        self.engine = self

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, statement, params=None):
        self.calls.append((" ".join(str(statement).split()), params))
        return self

    def fetchone(self):
        return (1,)

    def commit(self):
        pass


class TestBootstrapRegistersADisconnectedDevice:
    """A bootstrapped device has no driver session, so it must not read as ready.

    'ready' renders green in the header, so a freshly bootstrapped device looked
    connected until the API next restarted and the startup reconcile wrote it
    'offline'.
    """

    def _device_insert(self, monkeypatch) -> tuple[str, dict]:
        import execution_node.api as api_mod

        db = _BootstrapDB()
        monkeypatch.setattr(api_mod, "get_db", lambda: db)
        response = TestClient(app).post(
            "/db/bootstrap", json={"device_name": "centrifuge-1", "ip_address": "192.0.2.1"}
        )

        assert response.status_code == 200
        assert response.json()["success"] is True
        return next((sql, p) for sql, p in db.calls if sql.startswith("INSERT INTO devices"))

    def test_a_new_device_is_written_disconnected(self, monkeypatch):
        from execution_node.core.constants import DB_STATUS_DISCONNECTED

        sql, params = self._device_insert(monkeypatch)

        assert params["status"] == DB_STATUS_DISCONNECTED
        assert "'ready'" not in sql

    def test_an_existing_device_keeps_its_status(self, monkeypatch):
        """Re-running bootstrap must not flip a device that is connected right now."""
        sql, _ = self._device_insert(monkeypatch)

        conflict = sql.split("ON CONFLICT", 1)[1]
        assert "status" not in conflict
