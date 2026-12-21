"""
Scaffold Template Smoke Tests (C6)
> ExNodeFactory

A freshly scaffolded ExNode must actually run. These tests copy the
``templates/exnode_type`` package to a temp location, import it, and exercise
the standard endpoints the way the core API would — guarding against the C6
regressions where:

  * GET /status returned HTTP 500 because the handler splatted the raw service
    dict (int state, no exnode_type) into the core StatusResponse, and
  * the service was missing get_driver_type() that adapters/SKILL tests rely on.

The template is a literal package (name ``exnode_type``); scaffolding copies it
and find/replaces the name. Placeholders live only in strings/comments, so the
copy imports as-is.
"""

import importlib
import shutil
import sys
from pathlib import Path
from typing import ClassVar

import pytest

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates" / "exnode_type"


@pytest.fixture
def scaffolded(tmp_path):
    """Copy the template to a temp package on sys.path; yield its import name."""
    pkg = "scaffold_smoke_node"
    shutil.copytree(TEMPLATE_DIR, tmp_path / pkg)
    sys.path.insert(0, str(tmp_path))
    try:
        yield pkg
    finally:
        sys.path.remove(str(tmp_path))
        for mod in [m for m in sys.modules if m == pkg or m.startswith(pkg + ".")]:
            del sys.modules[mod]


class TestScaffoldedNodeRuns:
    def test_status_endpoint_returns_200(self, scaffolded):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        rest = importlib.import_module(f"{scaffolded}.adapters.rest")

        app = FastAPI()
        app.include_router(rest.router)
        client = TestClient(app)

        resp = client.get("/status")
        assert resp.status_code == 200, resp.text  # C6: was 500 (ValidationError)
        body = resp.json()
        assert body["exnode_type"]  # required field must be present
        assert body["state"] == "disconnected"  # int 0 -> ExNodeState enum value

    def test_service_exposes_get_driver_type(self, scaffolded):
        service = importlib.import_module(f"{scaffolded}.service")
        assert hasattr(service, "get_driver_type"), "template service missing get_driver_type()"
        assert service.get_driver_type() is None  # nothing connected

    def test_main_targets_core_app_and_no_missing_init(self, scaffolded):
        # C6: __main__ pointed uvicorn at a nonexistent `...adapters.rest:app`
        # and called a nonexistent service.initialize_service().
        main_src = (TEMPLATE_DIR / "__main__.py").read_text()
        assert 'uvicorn.Config(\n        "execution_node.api:app"' in main_src
        assert "adapters.rest:app" not in main_src
        assert "initialize_service" not in main_src


class TestScaffoldedEStopIsRealCode:
    """M-TMPL-ESTOP-INERT: a new ExNode Type must not ship an E-stop that does nothing.

    The template used to give ``emergency_stop`` a default body that set state to
    E_STOP and issued no hardware command, so a scaffolded node advertised a P0
    safety operation which was a state assignment: the call succeeded, the status
    went green, and the device kept moving. It is abstract now, so the author has
    to answer the question.
    """

    def test_base_declares_emergency_stop_abstract(self, scaffolded):
        primitives = importlib.import_module(f"{scaffolded}.primitives")

        assert (
            "emergency_stop" in primitives.DeviceDriverBase.__abstractmethods__
        ), "a scaffolded driver would inherit an E-stop that halts nothing"

    def test_a_driver_without_an_estop_cannot_be_constructed(self, scaffolded):
        """The failure must land at construction, not during an emergency."""
        primitives = importlib.import_module(f"{scaffolded}.primitives")

        concrete = {
            name: (lambda self, *a, **k: None)
            for name in primitives.DeviceDriverBase.__abstractmethods__
            if name != "emergency_stop"
        }
        Forgetful = type("Forgetful", (primitives.DeviceDriverBase,), concrete)

        with pytest.raises(TypeError, match="emergency_stop"):
            Forgetful()

    def test_template_mock_implements_it_and_latches(self, scaffolded):
        constants = importlib.import_module(f"{scaffolded}.constants")
        mock = importlib.import_module(f"{scaffolded}.drivers.mock")

        driver = mock.MockDriver()
        driver.initialize()

        driver.emergency_stop()

        assert driver.state == constants.STATE_E_STOP
        assert driver.last_error

    def test_a_latched_node_can_be_released(self, scaffolded):
        """A stop with no release strands the operator.

        The shared header shows RELEASE for every ExNode it can latch, without
        asking whether the node implements it. A scaffolded node that answers
        /stop and not /release_e_stop answers 404 -- "Release not found" -- and
        there is no way out of the latch from the UI. That shipped on the plate
        reader, and the template is where it would have been prevented.
        """
        service = importlib.import_module(f"{scaffolded}.service")

        assert hasattr(service, "release_e_stop"), (
            "template defines stop() with no release_e_stop(); every scaffolded "
            "ExNode would strand an operator after an emergency stop"
        )

    def test_release_does_not_queue_on_the_executor(self, scaffolded):
        """An emergency stop interrupts whatever the executor was doing, so the
        recovery must not wait behind it -- that turns a latched node into an
        unrecoverable one. Same reason stop() is undecorated."""
        service = importlib.import_module(f"{scaffolded}.service")

        assert not hasattr(
            service.release_e_stop, "__wrapped__"
        ), "release_e_stop must not be a @unit_operation"
        assert not hasattr(service.stop, "__wrapped__"), "stop must not be a @unit_operation"

    def test_the_rest_adapter_exposes_both(self, scaffolded):
        """Implementing the service function is half of it; the header posts to
        a route, and an unmounted one is the 404 the operator actually sees."""
        rest = importlib.import_module(f"{scaffolded}.adapters.rest")

        paths = {getattr(r, "path", "") for r in rest.router.routes}
        assert "/stop" in paths
        assert "/release_e_stop" in paths, (
            "the header's RELEASE button posts here; without the route a latched "
            "node cannot be recovered from the UI"
        )


class TestScaffoldedMetadataIsComplete:
    """L11: what the template ships becomes every new ExNode Type's starting point."""

    VALID_PRIORITIES: ClassVar[frozenset[str]] = frozenset({"P0", "P1", "P2", "P3"})

    def test_every_unit_operation_declares_a_priority(self, scaffolded):
        # The real ExNode Types all carry it (see incubator/__init__.py); the
        # template omitted it, so a scaffolded node started out with UO metadata
        # that the priority model in docs/PRIORITY_AND_SAFETY.md cannot read.
        pkg = importlib.import_module(scaffolded)

        assert pkg.UNIT_OPERATIONS, "template ships no unit operations to check"
        missing = [name for name, spec in pkg.UNIT_OPERATIONS.items() if "priority" not in spec]
        assert not missing, f"unit operations with no priority: {missing}"

        bad = {
            name: spec["priority"]
            for name, spec in pkg.UNIT_OPERATIONS.items()
            if spec["priority"] not in self.VALID_PRIORITIES
        }
        assert not bad, f"unit operations with an unrecognised priority: {bad}"

    def test_no_duplicated_database_models(self, scaffolded):
        # /db/* is served by the core app (execution_node/api.py), and no real
        # ExNode Type defines these. The template's copies were unused by its own
        # REST adapter and would drift from what core actually returns.
        models = importlib.import_module(f"{scaffolded}.models")

        db_models = [name for name in vars(models) if name.startswith("Db")]
        assert not db_models, (
            f"template re-declares core-owned database models: {db_models}. "
            "The /db/* endpoints belong to execution_node/api.py."
        )


# =============================================================================
# Drift guards: a fresh copy of the template must pass the same checks as a
# real ExNode Type. The template is exempt from some lint rules where it sits
# (templates/**), and nothing used to check the copy, so a scaffolded node
# could start out failing the linter with nobody having noticed.
# =============================================================================

REPO_ROOT = TEMPLATE_DIR.parent.parent


class TestScaffoldedCopyPassesTheLinter:
    """Lint the copy where a real package lives, with the repo's own config.

    Placed under ``src/execution_node/ex_node_types/`` next to a copy of
    pyproject.toml, so exactly the per-file rules a real package gets apply,
    and none of the template-only exemptions do.
    """

    @pytest.fixture
    def placed(self, tmp_path):
        pkg_dir = tmp_path / "src" / "execution_node" / "ex_node_types" / "scaffoldcheck"
        shutil.copytree(TEMPLATE_DIR, pkg_dir, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(REPO_ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
        return tmp_path

    @staticmethod
    def _ruff(*args: str, cwd: Path):
        import subprocess

        pytest.importorskip("ruff")
        from ruff.__main__ import find_ruff_bin

        return subprocess.run(  # noqa: S603 -- fixed argv, no shell
            [find_ruff_bin(), *args], cwd=cwd, capture_output=True, text=True, check=False
        )

    def test_ruff_check_is_clean(self, placed):
        out = self._ruff("check", ".", "--output-format", "concise", cwd=placed)
        assert out.returncode == 0, f"a fresh copy of the template fails ruff:\n{out.stdout}"

    def test_ruff_format_is_clean(self, placed):
        out = self._ruff("format", "--check", ".", cwd=placed)
        assert out.returncode == 0, f"a fresh copy of the template is not formatted:\n{out.stdout}"


class TestScaffoldedConnectBindsTheRealDevice:
    """A scaffolded node must reach its real device, not quietly run the mock.

    The template's /connect used to drop ``driver`` and ``device_id``, and its
    service used ``driver or "mock"``, so every node built from it connected the
    mock, never read its device row, and never told the UI which device it held.
    """

    @pytest.fixture
    def node(self, scaffolded, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from execution_node.core import database
        from execution_node.core.executor import Executor, set_executor

        monkeypatch.delenv("DATABASE_URL", raising=False)
        database.set_database_manager(None)
        executor = Executor()
        executor.start()
        set_executor(executor)

        service = importlib.import_module(f"{scaffolded}.service")
        rest = importlib.import_module(f"{scaffolded}.adapters.rest")
        drivers = importlib.import_module(f"{scaffolded}.drivers")
        mock = importlib.import_module(f"{scaffolded}.drivers.mock")
        app = FastAPI()
        app.include_router(rest.router)

        class Node:
            pass

        n = Node()
        n.service, n.drivers, n.mock = service, drivers, mock
        n.client = TestClient(app)
        n.constants = importlib.import_module(f"{scaffolded}.constants")
        try:
            yield n
        finally:
            executor.stop()
            set_executor(None)

    @staticmethod
    def _register_real_driver(node, name="realhw", fail=False):
        """A stand-in for a vendor driver, so the test can tell it from the mock."""

        class RealDriver(node.mock.MockDriver):
            def initialize(self, profile="default", timeout_s=None):
                if fail:
                    raise ConnectionError("instrument did not answer")
                super().initialize(profile=profile, timeout_s=timeout_s)

        node.drivers.register_driver(name, RealDriver)
        return RealDriver

    def test_connect_forwards_the_driver_and_binds_the_device(self, node):
        resp = node.client.post("/connect", json={"driver": "mock", "device_id": 42}).json()

        assert resp["success"], resp
        assert resp["driver"] == "mock"
        ready = node.client.get("/ready").json()
        assert ready["session_device_id"] == 42, "the UI could not tell which device is held"

    def test_replies_carry_what_the_operation_returned(self, node):
        resp = node.client.post("/connect", json={"driver": "mock", "device_id": 42}).json()

        # Not standard reply fields: dropped by a plain CommandResponse.
        assert resp["device_id"] == 42
        assert resp["profile"] == "default"
        # A standard field still comes from the result exactly once.
        assert resp["operation"] == "connect"

    def test_the_standard_routes_come_from_the_shared_router(self, node):
        """Release and ready are generated, so a new node cannot forget them."""
        paths = {getattr(r, "path", "") for r in node.client.app.routes}

        for path in ("/status", "/connect", "/disconnect", "/stop", "/release_e_stop", "/ready"):
            assert path in paths, path
        rest_src = (TEMPLATE_DIR / "adapters" / "rest.py").read_text(encoding="utf-8")
        assert "create_exnode_router(" in rest_src
        assert "APIRouter()" not in rest_src, "hand-built routes would bypass the shared ones"

    def test_the_device_row_chooses_the_driver(self, node, monkeypatch):
        real = self._register_real_driver(node)
        monkeypatch.setattr(node.service, "_load_device_config", lambda _id: {"driver": "realhw"})

        resp = node.client.post("/connect", json={"device_id": 42}).json()

        assert resp["success"], resp
        assert resp["driver"] == "realhw"
        assert isinstance(node.service.get_driver(), real)

    def test_an_unreadable_device_row_refuses_instead_of_using_the_mock(self, node):
        # No DATABASE_URL: the row cannot be read. That is not "configures
        # nothing", so it must not become the mock.
        resp = node.client.post("/connect", json={"device_id": 42}).json()

        assert resp["success"] is False
        assert "cannot be read" in resp["message"]
        assert node.service.get_driver() is None

    def test_nothing_naming_a_driver_falls_back_to_mock_loudly(self, node, caplog):
        with caplog.at_level("WARNING"):
            resp = node.client.post("/connect", json={}).json()

        assert resp["success"], resp
        assert resp["driver"] == "mock"
        assert any("falling back to 'mock'" in r.getMessage() for r in caplog.records)

    def test_a_failed_real_driver_is_a_failure_unless_the_mock_is_asked_for(self, node):
        self._register_real_driver(node, fail=True)

        refused = node.client.post("/connect", json={"driver": "realhw"}).json()
        assert refused["success"] is False
        assert node.service.get_driver() is None

        opted_in = node.client.post(
            "/connect", json={"driver": "realhw", "fallback_to_mock": True}
        ).json()
        assert opted_in["success"], opted_in
        assert opted_in["driver"] == "mock"
        assert opted_in["fallback"] is True

    def test_a_second_connect_is_refused_and_keeps_the_first(self, node):
        assert node.client.post("/connect", json={"driver": "mock"}).json()["success"]
        first = node.service.get_driver()

        again = node.client.post("/connect", json={"driver": "mock"}).json()

        assert again["success"] is False
        assert "Already connected" in again["message"]
        assert node.service.get_driver() is first

    @pytest.mark.parametrize("route", ["/disconnect", "/release_e_stop"])
    def test_ending_the_session_releases_the_device(self, node, route):
        node.client.post("/connect", json={"driver": "mock", "device_id": 42})
        if route == "/release_e_stop":
            node.client.post("/stop", json={})

        assert node.client.post(route, json={}).json()["success"]

        ready = node.client.get("/ready").json()
        assert ready["session_device_id"] is None, "the UI would still think the device is held"
        assert ready["driver_initialized"] is False
        assert ready["driver"] is None

    def test_an_operation_with_no_session_is_refused_not_a_fault(self, node, monkeypatch):
        calls = []

        class Recorder:
            def __getattr__(self, name):
                return lambda *a, **k: calls.append(name)

        monkeypatch.setattr(node.service, "_STATUS_MANAGER", Recorder())

        raw = node.client.post("/home", json={})
        assert raw.status_code == 200, "a refusal must not surface as an HTTP 500"
        resp = raw.json()

        assert resp["success"] is False
        assert "Not connected" in resp["message"]
        assert "error" not in calls, f"nothing touched the hardware; status went {calls}"
        assert calls[-1] == "disconnected"

    def test_after_an_error_operations_wait_for_a_fresh_connect(self, node):
        """Acknowledging a fault does not make the device ready again by itself."""
        assert node.client.post("/connect", json={"driver": "mock"}).json()["success"]
        node.service.get_driver().state = node.constants.STATE_ERROR

        ack = node.client.post("/acknowledge_error", json={}).json()
        assert ack["success"], ack
        assert "connect again" in ack["message"]
        assert node.client.get("/ready").json()["ready"] is False

        calls = []

        class Recorder:
            def __getattr__(self, name):
                return lambda *a, **k: calls.append(name)

        real_status = node.service._STATUS_MANAGER
        node.service._STATUS_MANAGER = Recorder()
        try:
            refused = node.client.post("/home", json={}).json()
        finally:
            node.service._STATUS_MANAGER = real_status
        assert refused["success"] is False, "an operation ran on an unconfirmed device"
        assert "error" not in calls, "a refusal was recorded as a fault"

        assert node.client.post("/disconnect", json={}).json()["success"]
        assert node.client.post("/connect", json={"driver": "mock"}).json()["success"]
        assert node.client.post("/home", json={}).json()["success"]

    def test_abort_acknowledges_an_error_but_not_an_e_stop(self, node):
        """ERROR goes to IDLE, never straight to READY (docs/STATE_MODEL.md)."""
        driver = node.mock.MockDriver()
        driver.initialize()

        driver.state = node.constants.STATE_ERROR
        driver.abort()
        assert driver.state == node.constants.STATE_IDLE
        assert driver.last_error is None

        driver.emergency_stop()
        driver.abort()
        assert driver.state == node.constants.STATE_E_STOP, "only release_e_stop clears a latch"

        disconnected = node.mock.MockDriver()
        disconnected.abort()
        assert disconnected.state == node.constants.STATE_DISCONNECTED
