"""
Core Module Tests
> ExNodeFactory

Tests for the core execution cell framework components.
"""

import threading
import time

import pytest


class TestExecutor:
    """Tests for the Executor class."""

    def test_executor_creation(self):
        """Test creating an executor."""
        from execution_node.core.executor import Executor

        executor = Executor()
        assert not executor.is_running

    def test_executor_start_stop(self):
        """Test starting and stopping an executor."""
        from execution_node.core.executor import Executor

        executor = Executor()
        executor.start()
        assert executor.is_running

        executor.stop()
        time.sleep(0.1)  # Give thread time to stop
        assert not executor.is_running

    def test_executor_call(self):
        """Test calling a function through the executor."""
        from execution_node.core.executor import Executor

        executor = Executor()
        executor.start()

        try:
            result = executor.call(lambda: 42, timeout_s=5.0)
            assert result == 42
        finally:
            executor.stop()

    def test_executor_call_with_exception(self):
        """Test that exceptions propagate through the executor."""
        from execution_node.core.executor import Executor

        executor = Executor()
        executor.start()

        try:

            def raise_error():
                raise ValueError("Test error")

            with pytest.raises(ValueError, match="Test error"):
                executor.call(raise_error, timeout_s=5.0)
        finally:
            executor.stop()

    def test_executor_timeout(self):
        """Test executor timeout handling."""
        from execution_node.core.executor import Executor

        executor = Executor()
        executor.start()

        try:

            def slow_function():
                time.sleep(5)
                return "done"

            with pytest.raises(TimeoutError):
                executor.call(slow_function, timeout_s=0.1)
        finally:
            executor.stop()

    def test_is_executor_thread(self):
        """Test is_executor_thread identifies executor thread."""
        from execution_node.core.executor import Executor

        executor = Executor()
        assert not executor.is_executor_thread()  # No thread yet
        executor.start()
        try:
            # Caller thread is not executor
            assert not executor.is_executor_thread()
            # Inside executor.call we are on executor thread
            result = executor.call(executor.is_executor_thread, timeout_s=5.0)
            assert result is True
        finally:
            executor.stop()

    def test_timed_out_queued_task_is_not_run_later(self):
        """H-RA2: a task that times out while still queued must be skipped, not
        run later as a stale 'ghost' command once the executor frees up."""
        from execution_node.core.executor import Executor

        executor = Executor()
        executor.start()
        release = threading.Event()
        ghost_ran = threading.Event()
        try:
            # Occupy the single executor thread so the next call queues behind it.
            executor.submit(lambda: release.wait(timeout=5.0))

            # This call times out while still queued (the blocker holds the thread).
            with pytest.raises(TimeoutError):
                executor.call(ghost_ran.set, timeout_s=0.2)

            # Free the executor; it now dequeues the timed-out task.
            release.set()
            time.sleep(0.5)  # ample time for the loop to reach (and skip) the task
            assert not ghost_ran.is_set(), "timed-out queued task ran later (ghost command)"
        finally:
            release.set()
            executor.stop()

    def test_stop_that_times_out_cannot_be_followed_by_a_second_thread(self, monkeypatch):
        """A stop() whose join times out must not report the executor stopped.

        Clearing _running while the loop thread is alive let the next start() spawn a
        SECOND executor thread *and* clear _stop, so the orphaned loop never exited --
        two threads pulling one queue against one device, breaking the single-executor
        invariant in docs/ARCHITECTURE.md.
        """
        from execution_node.core import executor as executor_mod
        from execution_node.core.executor import Executor

        # Keep the test fast: the production join wait is 5s.
        monkeypatch.setattr(executor_mod, "_STOP_JOIN_TIMEOUT_S", 0.2)

        executor = Executor()
        executor.start()
        first_thread = executor._thread
        release = threading.Event()
        try:
            # Occupy the loop with a task that outlives the shortened join timeout.
            executor.submit(lambda: release.wait(timeout=5.0))
            time.sleep(0.1)  # let the loop pick it up

            executor.stop()  # join times out; the task is still running

            assert first_thread.is_alive(), "test precondition: task should still hold the thread"
            assert executor.is_running, "stop() reported stopped while the thread was still alive"

            executor.start()  # must be refused, not spawn a rival thread
            assert executor._thread is first_thread, "a second executor thread was created"
            live = [
                t for t in threading.enumerate() if t.name == "exnode-executor" and t.is_alive()
            ]
            assert len(live) == 1, f"expected one executor thread, found {len(live)}"
            assert executor._stop.is_set(), "start() cleared the orphaned loop's exit condition"
        finally:
            release.set()
            executor.stop()

    def test_start_refuses_while_a_previous_thread_is_still_alive(self):
        """start() must check the thread, not just the _running flag.

        _run_loop clears _running just before it exits, so there is a window where the
        flag is clear while the thread is still alive. A start() landing in it would
        clear _stop -- removing the old loop's exit condition -- and spawn a rival
        thread. This clears _running directly to land in that window deterministically.
        """
        from execution_node.core.executor import Executor

        executor = Executor()
        executor.start()
        first_thread = executor._thread
        release = threading.Event()
        try:
            executor.submit(lambda: release.wait(timeout=5.0))
            time.sleep(0.1)
            assert first_thread.is_alive()

            executor._running.clear()  # emulate the loop's pre-exit clear
            executor.start()

            assert executor._thread is first_thread, "start() spawned a rival executor thread"
            live = [
                t for t in threading.enumerate() if t.name == "exnode-executor" and t.is_alive()
            ]
            assert len(live) == 1, f"expected one executor thread, found {len(live)}"
        finally:
            release.set()
            executor.stop()

    def test_stop_fails_tasks_left_queued_instead_of_stranding_the_caller(self):
        """Work still queued at shutdown must be failed, not abandoned.

        Otherwise a caller blocked in call() waits out its whole timeout_s (up to
        minutes for a unit operation) for a task that will never run.
        """
        from execution_node.core.executor import Executor

        executor = Executor()
        executor.start()
        release = threading.Event()
        try:
            # Occupy the loop, then queue real work behind it.
            executor.submit(lambda: release.wait(timeout=5.0))
            time.sleep(0.1)
            pending = executor.submit(lambda: "never runs")

            # stop() blocks on join, so run it while we release the blocker: the loop
            # exits on _stop with `pending` still queued.
            stopper = threading.Thread(target=executor.stop)
            stopper.start()
            time.sleep(0.1)  # let stop() set _stop and begin joining
            release.set()
            stopper.join(timeout=5.0)
            assert not stopper.is_alive(), "stop() did not return"

            assert executor._queue.empty(), "tasks were left queued after stop()"
            assert pending.done.is_set(), "queued task was abandoned with done never set"
            assert isinstance(pending.error, RuntimeError)
        finally:
            release.set()
            executor.stop()


class TestUnitOperation:
    """Tests for @unit_operation decorator (atomicity enforcement)."""

    def test_unit_operation_rejects_async(self):
        """Decorating async def must raise TypeError at import/decoration time."""
        from execution_node.core.unit_operation import unit_operation

        with pytest.raises(TypeError, match="async def is not allowed"):

            @unit_operation(timeout_s=10.0)
            async def async_uo():
                return {}

            # never reached

    def test_unit_operation_runs_on_executor(self):
        """Decorated UO runs on executor thread and returns result."""
        from execution_node.core.executor import Executor, set_executor
        from execution_node.core.unit_operation import unit_operation

        executor = Executor()
        executor.start()
        set_executor(executor)
        try:

            @unit_operation(timeout_s=5.0)
            def simple_uo(x: int) -> int:
                return x + 1

            result = simple_uo(41)
            assert result == 42
        finally:
            executor.stop()
            set_executor(None)

    def test_unit_operation_called_from_other_thread_runs_on_executor(self):
        """When UO is called from a non-executor thread, it runs via executor.call."""
        from execution_node.core.executor import Executor, get_executor, set_executor
        from execution_node.core.unit_operation import unit_operation

        executor = Executor()
        executor.start()
        set_executor(executor)
        result_holder = []
        try:

            @unit_operation(timeout_s=5.0)
            def uo_that_checks_thread():
                # Must run on executor thread (decorator ensures this)
                assert get_executor().is_executor_thread()
                return "ok"

            def call_from_other_thread():
                result_holder.append(uo_that_checks_thread())

            t = threading.Thread(target=call_from_other_thread)
            t.start()
            t.join(timeout=5.0)
            assert result_holder == ["ok"]
        finally:
            executor.stop()
            set_executor(None)


class TestExecutionState:
    """Tests for the ExecutionState enum."""

    def test_execution_states(self):
        """Test that all six states are defined."""
        from execution_node.core.base import ExecutionState

        states = [
            ExecutionState.DISCONNECTED,
            ExecutionState.IDLE,
            ExecutionState.READY,
            ExecutionState.RUNNING,
            ExecutionState.ERROR,
            ExecutionState.E_STOP,
        ]

        assert len(states) == 6
        assert len(set(states)) == 6  # All unique


class TestDatabaseManager:
    """Tests for the DatabaseManager class."""

    def test_database_manager_without_url(self):
        """Test DatabaseManager without DATABASE_URL."""
        import os

        from execution_node.core.database import DatabaseManager

        # Ensure DATABASE_URL is not set
        old_url = os.environ.pop("DATABASE_URL", None)

        try:
            db = DatabaseManager()
            assert not db.is_available

            status = db.status()
            assert status["enabled"] is False
        finally:
            if old_url:
                os.environ["DATABASE_URL"] = old_url

    def test_get_local_ip_addresses(self):
        """Test getting local IP addresses."""
        from execution_node.core.database import get_local_ip_addresses

        ips = get_local_ip_addresses()
        assert isinstance(ips, list)
        # Should return at least something on most systems
        # (but may be empty in some CI environments)


class TestDiscoveryCategorySynonyms:
    """Discovery must recognise the category names a lab actually uses.

    A lab's ``device_types`` rows can predate this repo and use coarser names.
    If discovery does not know an alias, the cost is not an error: its category
    pass finds nothing, and it falls through to "any active device on this
    host, lowest id first", binding to whatever else happens to be linked.
    """

    def test_a_listed_alias_answers_for_the_type(self, monkeypatch):
        from execution_node.core import database

        monkeypatch.setitem(database.CATEGORY_SYNONYMS, "robot_arm", ("robot_arm", "robot"))

        assert database.categories_for("robot_arm") == ["robot_arm", "robot"]
        assert database.categories_for("Robot_Arm") == ["robot_arm", "robot"]

    def test_an_alias_is_not_claimed_by_another_type(self, monkeypatch):
        """An alias listed for one type must not leak into another's lookup, or
        whichever device had the lower id would win."""
        from execution_node.core import database

        monkeypatch.setitem(
            database.CATEGORY_SYNONYMS, "liquid_handler", ("liquid_handler", "sample_handling")
        )

        assert database.categories_for("centrifuge") == ["centrifuge"]

    def test_an_unknown_category_stands_for_itself(self):
        from execution_node.core.database import categories_for

        assert categories_for("some_new_machine") == ["some_new_machine"]

    def test_the_list_is_never_empty(self):
        """It becomes an IN clause. An empty one is not valid SQL, so a missing
        category must still produce something to compare against."""
        from execution_node.core.database import categories_for

        for falsy in (None, "", "   "):
            assert categories_for(falsy), repr(falsy)

    def test_matching_is_case_insensitive(self):
        """A row reading 'Sample_Handling' is the same category; the query
        lowercases dt.category, so these must be lowercase to match it."""
        from execution_node.core.database import categories_for

        assert categories_for("CENTRIFUGE") == categories_for("centrifuge")
        assert all(c == c.lower() for c in categories_for("centrifuge"))


class TestDBAdapterProtocol:
    """Tests for the DBAdapter Protocol."""

    def test_db_adapter_methods(self):
        """Test that DBAdapter defines required methods."""

        from execution_node.core.db_adapter import DBAdapter

        required_methods = [
            "get_node_instances",
            "get_node_instance_config",
            "get_devices_for_node",
            "get_resources_for_node",
            "update_resource_state",
            "get_sensors_for_node",
            "record_execution_event",
        ]

        # Check that protocol defines these methods
        for method in required_methods:
            assert hasattr(DBAdapter, method), f"DBAdapter missing {method}"


class TestDataTypes:
    """Tests for core data types."""

    def test_node_instance(self):
        """Test NodeInstance dataclass."""
        from execution_node.core.db_adapter import NodeInstance

        instance = NodeInstance(
            instance_id="test-1",
            node_type="centrifuge",
            host_id="host-1",
            enabled=True,
        )

        assert instance.instance_id == "test-1"
        assert instance.node_type == "centrifuge"

    def test_device(self):
        """Test Device dataclass."""
        from execution_node.core.db_adapter import Device

        device = Device(
            device_id="device-1",
            device_type="centrifuge",
            connection_info={"port": "COM3"},
        )

        assert device.device_id == "device-1"
        assert device.connection_info["port"] == "COM3"

    def test_resource(self):
        """Test Resource dataclass."""
        from execution_node.core.db_adapter import Resource

        resource = Resource(
            resource_id="slot-1",
            resource_type="slot",
            location="bucket_1",
        )

        assert resource.resource_id == "slot-1"
        assert resource.location == "bucket_1"

    def test_execution_event_type(self):
        """Test ExecutionEventType enum."""
        from execution_node.core.db_adapter import ExecutionEventType

        assert ExecutionEventType.UO_STARTED.value == "UO_STARTED"
        assert ExecutionEventType.E_STOP_TRIGGERED.value == "E_STOP_TRIGGERED"


class TestRestAdapter:
    """Tests for REST adapter."""

    def test_exnode_router_config_requires_exnode_name(self):
        """ExNodeRouterConfig requires exnode_name."""
        from execution_node.adapters.rest import ExNodeRouterConfig

        config = ExNodeRouterConfig(exnode_name="centrifuge")
        assert config.exnode_name == "centrifuge"


class TestRouterSessionOptions:
    """The router's opt-in connect model, /release_e_stop and /ready.

    Every router-built type used to delete the generated /connect to accept its
    own fields, and hand-mount /release_e_stop and /ready. These options let a
    type declare them instead. They are opt-in: a config that sets none of them
    must build exactly the routes it built before, because the existing types
    mount their own versions and a generated route on the same path would
    shadow theirs.
    """

    @staticmethod
    def _client(**overrides):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from execution_node.adapters.rest import (
            CommandResponse,
            ExNodeRouterConfig,
            create_exnode_router,
        )

        async def ok(*_args, **_kwargs):
            return CommandResponse(success=True, message="ok")

        config = ExNodeRouterConfig(
            exnode_name="demo",
            connect_handler=overrides.pop("connect_handler", ok),
            stop_handler=ok,
            **overrides,
        )
        app = FastAPI()
        app.include_router(create_exnode_router(config), prefix="/demo")
        return app, TestClient(app)

    def test_without_options_no_release_or_ready_route_is_added(self):
        app, _ = self._client()
        paths = {getattr(r, "path", "") for r in app.routes}

        assert "/demo/release_e_stop" not in paths
        assert "/demo/ready" not in paths
        body = app.openapi()["paths"]["/demo/connect"]["post"]["requestBody"]
        assert body["content"]["application/json"]["schema"]["$ref"].endswith("/ConnectRequest")

    def test_a_custom_connect_model_reaches_the_handler(self):
        from pydantic import Field

        from execution_node.adapters.rest import ConnectRequest

        class DemoConnectRequest(ConnectRequest):
            fallback_to_mock: bool = Field(default=False)

        seen = {}

        async def connect(request):
            seen["request"] = request
            return {"success": True, "message": "ok", "driver": request.driver}

        _, client = self._client(connect_handler=connect, connect_request_model=DemoConnectRequest)
        resp = client.post(
            "/demo/connect", json={"driver": "mock", "device_id": 7, "fallback_to_mock": True}
        )

        assert resp.status_code == 200, resp.text
        assert isinstance(seen["request"], DemoConnectRequest)
        assert seen["request"].fallback_to_mock is True
        assert seen["request"].device_id == 7

    def test_release_and_ready_are_generated_when_configured(self):
        calls = []

        async def release(request):
            calls.append(("release", request.simulator))
            return {"success": True, "message": "released"}

        async def ready():
            return {"ready": False, "session_device_id": None}

        _, client = self._client(release_handler=release, ready_handler=ready)

        released = client.post("/demo/release_e_stop", json={"simulator": True})
        assert released.status_code == 200, released.text
        assert released.json()["message"] == "released"
        assert calls == [("release", True)]

        ready_resp = client.get("/demo/ready")
        assert ready_resp.status_code == 200
        assert ready_resp.json() == {"ready": False, "session_device_id": None}

    def test_release_works_with_no_body(self):
        """The header's RELEASE button posts with no body at all."""

        async def release(_request):
            return {"success": True, "message": "released"}

        _, client = self._client(release_handler=release)

        assert client.post("/demo/release_e_stop").status_code == 200


class TestOperationResponse:
    """The shared command response that keeps what an operation returned."""

    def test_it_keeps_fields_the_plain_command_response_drops(self):
        from execution_node.adapters.rest import CommandResponse, OperationResponse

        payload = {"success": True, "message": "ok", "still_open_drawer_ids": [2, 3]}

        assert "still_open_drawer_ids" not in CommandResponse(**payload).model_dump()
        assert OperationResponse(**payload).model_dump()["still_open_drawer_ids"] == [2, 3]

    def test_every_type_that_keeps_payloads_uses_it(self):
        """One shared class, so per-type copies cannot drift apart again."""
        from execution_node.adapters.rest import OperationResponse
        from execution_node.ex_node_types.incubator.models import IncubatorOperationResponse

        assert issubclass(IncubatorOperationResponse, OperationResponse)


class TestManagers:
    """Tests for TaskManager and LogManager helpers."""

    def test_log_manager_logs_event(self, monkeypatch):
        from execution_node.core.log_manager import LogManager

        class DummyDB:
            is_available = True

            def __init__(self):
                self.calls = []

            def log_event(self, **kwargs):
                self.calls.append(kwargs)
                return True

        db = DummyDB()
        monkeypatch.setattr(
            "execution_node.core.log_manager.get_database_manager",
            lambda **kwargs: db,
        )

        manager = LogManager(device_category="centrifuge", source_name="test")
        ok = manager.info("op started", details="{}", task_id=12)

        assert ok is True
        assert len(db.calls) == 1
        assert db.calls[0]["level"] == "INFO"
        assert db.calls[0]["message"] == "op started"
        assert db.calls[0]["task_id"] == 12

    def test_task_manager_create_and_mark_running(self, monkeypatch):
        from execution_node.core.task_manager import TaskManager

        class DummyConn:
            def __init__(self):
                self.executed = []

            def execute(self, sql, params):
                self.executed.append((str(sql), params))

            def commit(self):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        class DummyEngine:
            def __init__(self, conn):
                self._conn = conn

            def connect(self):
                return self._conn

        class DummyDB:
            is_available = True

            def __init__(self):
                self.conn = DummyConn()
                self.engine = DummyEngine(self.conn)

            def create_task(self, **kwargs):
                self.created = kwargs
                return 77

        db = DummyDB()
        monkeypatch.setattr(
            "execution_node.core.task_manager.get_database_manager",
            lambda **kwargs: db,
        )

        manager = TaskManager(device_category="centrifuge", source_name="test")
        task_id = manager.create_task(name="op", task_type="spin", parameters={"rpm": 1000})
        marked = manager.mark_running(task_id)

        assert task_id == 77
        assert db.created["name"] == "op"
        assert db.created["task_type"] == "spin"
        assert marked is True
        assert len(db.conn.executed) == 1

    def test_task_manager_record_result_is_best_effort(self, monkeypatch):
        """A failed result write must not raise: the caller marks the task
        completed next, and an exception here would leave a finished
        operation showing 'running'."""
        import json

        from execution_node.core.task_manager import TaskManager

        class DummyConn:
            def __init__(self, fail):
                self.fail = fail
                self.executed = []

            def execute(self, sql, params):
                if self.fail:
                    raise RuntimeError('column "result" does not exist')
                self.executed.append((str(sql), params))

            def commit(self):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        class DummyDB:
            is_available = True

            def __init__(self, fail):
                self.conn = DummyConn(fail)
                self.engine = self

            def connect(self):
                return self.conn

        manager = TaskManager(device_category="plate_reader", source_name="test")
        result = {"image_folder_paths": [r"\\host\images\run7"]}

        ok_db = DummyDB(fail=False)
        monkeypatch.setattr(
            "execution_node.core.task_manager.get_database_manager", lambda **kw: ok_db
        )
        assert manager.record_result(5, result) is True
        sql, params = ok_db.conn.executed[0]
        assert "SET result" in sql
        assert params["task_id"] == 5
        assert json.loads(params["result"]) == result

        bad_db = DummyDB(fail=True)
        monkeypatch.setattr(
            "execution_node.core.task_manager.get_database_manager", lambda **kw: bad_db
        )
        assert manager.record_result(5, result) is False


# =============================================================================
# H-CORE-WATCHDOG: a wedged executor must stop being silent
# =============================================================================


class TestExecutorStuckTaskWatchdog:
    """A task that never returns wedges the one executor thread.

    `call()` raises TimeoutError to ITS caller and sets `cancelled`, but that
    only skips tasks that have not STARTED -- a running task cannot be reached,
    and Python cannot kill a thread. So every task queued behind it starves while
    each caller sees nothing but its own timeout. Nothing anywhere said "the
    executor is wedged"; the information existed only as a pattern across
    unrelated failures. These tests pin the reporting that fixes that.
    """

    @staticmethod
    def _executor():
        from execution_node.core.executor import Executor

        return Executor()

    def test_health_is_quiet_when_nothing_is_running(self):
        health = self._executor().health()
        assert health["running"] is False
        assert health["stuck"] is False
        assert health["running_for_s"] is None

    def test_a_running_task_is_reported_but_not_stuck(self):
        import threading as _threading

        executor = self._executor()
        executor.start()
        release = _threading.Event()
        try:
            executor.submit(lambda: release.wait(5))
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not executor.health()["running"]:
                time.sleep(0.01)
            health = executor.health()
            assert health["running"] is True
            assert health["stuck"] is False, "a task well inside its limit was called stuck"
        finally:
            release.set()
            executor.stop()

    def test_a_task_past_its_own_timeout_is_stuck(self, monkeypatch):
        """The limit comes from the caller's stated timeout, not a global guess.

        `call(timeout_s=...)` already says what "too long" means for that
        operation, so no separate per-operation threshold has to be invented or
        kept in sync with it.
        """
        from execution_node.core import executor as executor_mod

        monkeypatch.setattr(executor_mod, "_WATCHDOG_GRACE_S", 0.0)
        executor = self._executor()
        task = executor_mod._Task(fn=lambda: None, done=threading.Event(), timeout_s=1.0)
        executor._current = task
        executor._current_started_at = time.monotonic() - 5.0

        health = executor.health()
        assert health["stuck"] is True
        assert health["overdue_by_s"] > 3.5

    def test_a_task_with_no_stated_timeout_uses_the_ceiling(self, monkeypatch):
        """submit() states no expectation, so it gets one rather than none."""
        from execution_node.core import executor as executor_mod

        executor = self._executor()
        task = executor_mod._Task(fn=lambda: None, done=threading.Event())
        assert task.timeout_s is None
        executor._current = task
        executor._current_started_at = time.monotonic() - 10.0
        assert executor.health()["stuck"] is False, "10s is not stuck for an untimed task"

        executor._current_started_at = (
            time.monotonic() - executor_mod._WATCHDOG_DEFAULT_CEILING_S - 1
        )
        assert executor.health()["stuck"] is True

    def test_the_wedge_is_logged_critically_and_only_once(self, monkeypatch, caplog):
        """Once per episode, not once per tick.

        The operator who needs this message is reading a log already filling with
        the timeouts it explains; repeating it every interval would bury them.
        """
        import logging as _logging

        from execution_node.core import executor as executor_mod

        monkeypatch.setattr(executor_mod, "_WATCHDOG_INTERVAL_S", 0.01)
        monkeypatch.setattr(executor_mod, "_WATCHDOG_GRACE_S", 0.0)

        executor = self._executor()
        task = executor_mod._Task(fn=lambda: None, done=threading.Event(), timeout_s=0.01)
        executor._current = task
        executor._current_started_at = time.monotonic() - 5.0

        watchdog = threading.Thread(target=executor._watchdog_loop, daemon=True)
        with caplog.at_level(_logging.CRITICAL):
            watchdog.start()
            time.sleep(0.3)
            executor._stop.set()
            watchdog.join(timeout=2)

        wedged = [r for r in caplog.records if "EXECUTOR WEDGED" in r.message]
        assert wedged, "a wedged executor produced no CRITICAL log line"
        assert len(wedged) == 1, (
            f"reported the same wedge {len(wedged)} times; at one line per interval "
            "this buries the timeouts it is meant to explain"
        )

    def test_the_watchdog_touches_no_hardware(self):
        """ARCHITECTURE.md section 17 forbids hardware access outside the executor
        thread, and the only sanctioned bypass is E_STOP. Breaking a stuck task's
        blocked I/O would mean closing a device handle from this thread -- that is
        recovery, not emergency stop, so it is not covered and is deliberately not
        done. A health check that could itself block on hardware would also be
        worthless exactly when the hardware is what has hung.

        Checked against the AST rather than the raw text: the prose in these
        docstrings necessarily names the very things the code must not call, and a
        substring search cannot tell an explanation from an invocation.
        """
        import ast
        import inspect
        import textwrap

        from execution_node.core import executor as executor_mod

        forbidden = {"disconnect", "close", "interrupt", "connect", "send", "shutdown"}
        for fn in (executor_mod.Executor._watchdog_loop, executor_mod.Executor.health):
            tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
            called = {
                node.func.attr
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            } | {
                node.func.id
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            }
            leaked = called & forbidden
            assert not leaked, (
                f"{fn.__name__} calls {leaked}; the watchdog and health path must "
                "read in-memory state only, never act on a device"
            )

    def test_a_second_start_does_not_spawn_a_second_watchdog(self):
        """Same shape as the second-executor-thread bug fixed in L5.

        The scenario is a restart where the loop thread has exited but the
        watchdog is still inside its interval wait. It has to be built directly:
        a plain second start() returns early because the LOOP thread is alive, so
        it never reaches the watchdog spawn and would pass whether the guard
        existed or not.

        Two watchdogs on one executor would double every wedged-executor
        CRITICAL, which is the opposite of the once-per-episode behaviour the
        message depends on to be readable.
        """
        import threading as _threading

        executor = self._executor()
        keep_alive = _threading.Event()
        survivor = _threading.Thread(target=lambda: keep_alive.wait(5), daemon=True)
        survivor.start()
        try:
            # Loop thread gone, watchdog still running: the restart case.
            executor._thread = None
            executor._watchdog_thread = survivor
            executor.start()
            assert executor._watchdog_thread is survivor, (
                "start() replaced a still-running watchdog; two of them double "
                "every wedged-executor report"
            )
        finally:
            keep_alive.set()
            executor.stop()
            survivor.join(timeout=2)


class TestMainThreadExecutor:
    """Some SDKs only work on the thread that owns the process.

    Some COM/ActiveX controls are like that: a call that works from the thread
    that owns the process hangs from a secondary one. `MainThreadExecutor` is
    how an ExNode gives such a driver the main thread, and these tests pin the
    two things that make it real rather than nominal -- that it runs work on
    the main thread, and that starting it cannot quietly put that work back on
    a background one.
    """

    @staticmethod
    def _executor():
        from execution_node.core.executor import MainThreadExecutor

        return MainThreadExecutor()

    def test_start_does_not_spawn_a_background_executor_thread(self):
        """The regression this class exists to prevent.

        `api.lifespan` calls start() on whatever executor is set. The inherited
        implementation spawns `exnode-executor` and the loop would run there --
        hardware I/O back on a secondary thread, silently, with every check
        still reporting healthy.
        """
        import threading as _threading

        executor = self._executor()
        try:
            executor.start()
            names = [t.name for t in _threading.enumerate()]
            assert "exnode-executor" not in names, (
                "MainThreadExecutor.start() spawned a background executor thread; "
                "COM work would run there instead of on the main thread"
            )
        finally:
            executor.stop()

    def test_start_still_arms_the_stuck_task_watchdog(self):
        """A main-thread task wedged in a vendor call is the failure this mode
        exists to survive, so it must still be reported."""
        import threading as _threading

        executor = self._executor()
        try:
            executor.start()
            assert any(
                t.name == "exnode-executor-watchdog" for t in _threading.enumerate()
            ), "no watchdog: a wedged COM call would be reported by nothing"
        finally:
            executor.stop()

    def test_run_forever_refuses_off_the_main_thread(self):
        """Failing loudly here beats running the loop on the wrong thread,
        which is indistinguishable from working until the device hangs."""
        import threading as _threading

        executor = self._executor()
        error: list[BaseException] = []

        def _try():
            try:
                executor.run_forever()
            except BaseException as exc:
                error.append(exc)

        thread = _threading.Thread(target=_try, name="not-main")
        thread.start()
        thread.join(timeout=5)

        assert error, "run_forever() returned instead of refusing"
        assert isinstance(error[0], RuntimeError)
        assert "main thread" in str(error[0])

    def test_run_forever_runs_queued_work_on_the_main_thread(self):
        """The whole point, end to end: a call from another thread executes on
        the thread that owns the process, and stop() ends the loop."""
        import threading as _threading

        if _threading.current_thread().name != "MainThread":
            pytest.skip("test runner is not on the main thread")

        executor = self._executor()
        executor.start_on_main_thread()
        ran_on: list[str] = []
        failed: list[BaseException] = []

        def _caller():
            try:
                executor.call(
                    lambda: ran_on.append(_threading.current_thread().name), timeout_s=5.0
                )
            except BaseException as exc:
                failed.append(exc)
            finally:
                executor.stop()

        caller = _threading.Thread(target=_caller, name="caller")
        caller.start()
        executor.run_forever()  # blocks HERE, on the main thread, until stop()
        caller.join(timeout=5)

        assert not failed, f"the queued call did not complete: {failed}"
        assert ran_on == ["MainThread"]

    def test_drain_queue_does_not_run_a_task_its_caller_gave_up_on(self):
        """A stale command must not reach the device.

        `call()` raises TimeoutError and marks the task cancelled; the shared
        loop then skips it. `drain_queue` -- the variant for an ExNode whose
        main thread belongs to an event loop -- ran it anyway, so a method
        could start after the operator was told it had timed out.
        """
        import threading as _threading

        from execution_node.core.executor import _Task

        executor = self._executor()
        ran: list[str] = []

        abandoned = _Task(fn=lambda: ran.append("abandoned"), done=_threading.Event())
        abandoned.cancelled = True
        live = _Task(fn=lambda: ran.append("live"), done=_threading.Event())
        executor._queue.put(abandoned)
        executor._queue.put(live)

        executor.drain_queue()

        assert ran == ["live"], "a task whose caller had timed out was executed anyway"
        # Both waiters are released either way; nothing may be left blocked.
        assert abandoned.done.is_set()
        assert live.done.is_set()

    def test_is_executor_thread_is_true_on_the_main_thread(self):
        """@unit_operation asserts on this; if it were False every unit
        operation would be rejected as running on the wrong thread."""
        import threading as _threading

        if _threading.current_thread().name != "MainThread":
            pytest.skip("test runner is not on the main thread")

        assert self._executor().is_executor_thread() is True
