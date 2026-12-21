"""
Service Layer for {EXNODE_NAME}
> ExNodeFactory Template

Composes primitives into higher-level unit operations with
executor thread integration, database logging, and task tracking.

All unit operations are routed through the executor thread
to ensure thread-safe hardware access.

TODO: Replace {EXNODE_NAME} / {exnode_name} with your device name.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from execution_node.core.database import get_database_manager
from execution_node.core.errors import OperationRejected
from execution_node.core.log_manager import LogManager
from execution_node.core.status_manager import StatusManager
from execution_node.core.task_manager import TaskManager
from execution_node.core.unit_operation import unit_operation

from .constants import (
    DEVICE_CATEGORY,
    DRIVER_DEFAULT_PROFILES,
    STATE_DISCONNECTED,
    TASK_TYPE_MAP,
    TIMEOUT_DISCONNECT,
    TIMEOUT_EMERGENCY,
    TIMEOUT_HOME,
    TIMEOUT_HOME_GUARD,
    TIMEOUT_INITIALIZE,
    TIMEOUT_INITIALIZE_GUARD,
    TIMEOUT_PARK,
    TIMEOUT_PARK_GUARD,
)
from .drivers import get_driver_class, resolve_driver

if TYPE_CHECKING:
    from .primitives import DeviceDriverBase

_log = logging.getLogger(__name__)

# =============================================================================
# Global State
# =============================================================================

_DRIVER: DeviceDriverBase | None = None
_DRIVER_LOCK = threading.Lock()
_READY = threading.Event()
_CURRENT_DRIVER_TYPE: str | None = None
#: The device row this session is bound to. Set in initialize() once device_id
#: is resolved, cleared on disconnect. get_ready_status() publishes it as
#: ``session_device_id``, which is how the UI scopes listings to this device.
_SESSION_DEVICE_ID: int | None = None
_SERVICE_SOURCE = "{exnode_name}_service"
_TASK_MANAGER = TaskManager(device_category=DEVICE_CATEGORY, source_name=_SERVICE_SOURCE)
_LOG_MANAGER = LogManager(device_category=DEVICE_CATEGORY, source_name=_SERVICE_SOURCE)
_STATUS_MANAGER = StatusManager(device_category=DEVICE_CATEGORY, source_name=_SERVICE_SOURCE)

#: Raised (as OperationRejected) by every unit operation that needs a session.
ERR_NOT_CONNECTED = "Not connected. Connect first."
#: Returned by abort and acknowledge_error: the device is IDLE, not READY.
ERR_RECONNECT_AFTER_ERROR = (
    "Error acknowledged. Disconnect and connect again before running operations."
)


# =============================================================================
# Tracked Execution Helper
# =============================================================================


def _run_tracked(
    *,
    name: str,
    task_type: str,
    parameters: dict[str, Any] | None,
    simulator: bool = False,
    fn,
) -> dict[str, Any]:
    """Run an operation with best-effort task/log/status persistence.

    Status lifecycle per operation:
        initialize  : ready → (run) → idle
        disconnect/stop/emergency_stop : operational → (run) → disconnected
        all others  : operational → (run) → idle
        a fault     : → error
        a rejection : → idle (or disconnected); the hardware was never asked

    Raise ``OperationRejected`` for a request the node declines before touching
    the device (not connected, already connected, a precondition failed). Any
    other exception is a fault and latches the row to error, which is right
    only when the device may have done something.
    """
    db_task_type = TASK_TYPE_MAP.get(task_type, "manual_command")

    if task_type == "initialize":
        _STATUS_MANAGER.ready()
    else:
        _STATUS_MANAGER.operational()

    task_id = _TASK_MANAGER.create_task(
        name=name,
        task_type=db_task_type,
        parameters=parameters or {},
        source="manual",
    )
    _TASK_MANAGER.mark_running(task_id)
    _LOG_MANAGER.info(f"{name} started", details=str(parameters or {}), task_id=task_id)
    try:
        if simulator:
            result = {
                "success": True,
                "message": f"{name}: simulator mode acknowledged; physical command skipped",
                "simulator": True,
                "simulator_status": "executor_acknowledged",
                "driver": _CURRENT_DRIVER_TYPE,
            }
            _LOG_MANAGER.info(
                f"{name} simulated (physical command skipped)",
                details=str(parameters or {}),
                task_id=task_id,
            )
        else:
            result = fn()
    except OperationRejected as exc:
        _TASK_MANAGER.mark_failed(task_id, str(exc))
        _LOG_MANAGER.warning(f"{name} rejected", details=str(exc), task_id=task_id)
        _restore_status_after_rejection()
        raise
    except Exception as exc:
        _TASK_MANAGER.mark_failed(task_id, str(exc))
        _LOG_MANAGER.error(f"{name} failed", details=str(exc), task_id=task_id)
        _STATUS_MANAGER.error()
        raise

    if not isinstance(result, dict):
        result = {"success": True, "message": str(result)}
    _record_outcome(name, task_type, task_id, result)
    return result


def _record_outcome(name: str, task_type: str, task_id: Any, result: dict[str, Any]) -> None:
    """Close the task row and set the device status from an operation's result."""
    if result.get("success", True):
        _TASK_MANAGER.mark_completed(task_id)
        _LOG_MANAGER.info(f"{name} completed", task_id=task_id)
        if task_type in ("disconnect", "stop", "emergency_stop"):
            _STATUS_MANAGER.disconnected()
        else:
            _STATUS_MANAGER.idle()
        return
    _TASK_MANAGER.mark_failed(task_id, str(result))
    _LOG_MANAGER.error(f"{name} failed", details=str(result), task_id=task_id)
    _STATUS_MANAGER.error()


def _restore_status_after_rejection() -> None:
    """Put ``devices.status`` back after a refused request.

    ``_run_tracked`` moved the row to operational before running, so a
    rejection has to undo that. Nothing was asked of the hardware, so the device
    is offline or idle, never error.
    """
    if _DRIVER is None:
        _STATUS_MANAGER.disconnected()
    else:
        _STATUS_MANAGER.idle()


def _require_driver(*, ready: bool = True) -> DeviceDriverBase:
    """The connected driver, or a rejection naming what to do.

    ``ready=True`` (operations) also refuses a session that has not been
    re-established since a fault was acknowledged, before the driver is asked,
    so the refusal does not count as a fault. Recovery operations (abort,
    acknowledge_error) pass ``ready=False``: they are how a faulted session is
    acknowledged in the first place.
    """
    driver = _DRIVER
    if driver is None:
        raise OperationRejected(ERR_NOT_CONNECTED)
    if ready and not _READY.is_set():
        raise OperationRejected(ERR_RECONNECT_AFTER_ERROR)
    return driver


# =============================================================================
# Device Row: which driver, which device
# =============================================================================


class DeviceConfigUnreadable(OperationRejected):
    """The device row could not be read, so nothing is known about the device.

    Not the same as a row that configures nothing. That is an answer; this is
    the absence of one. Returning an empty configuration here would make a
    database that refused the query look exactly like a device with no driver,
    and the connect would quietly fall back to the mock.
    """


def _load_device_config(device_id: int) -> dict[str, Any]:
    """``devices.configuration`` for one row.

    Three outcomes, kept apart: the database cannot be asked, the row is not
    there, or the row is there and configures nothing. Only the last is a fact
    about the device, so the first two raise.

    Uses the shared connection pool through ``get_database_manager``. Never
    build an engine in an ExNode: the lab database's server has a fixed
    connection limit shared with other applications.
    """
    db = get_database_manager(device_category=DEVICE_CATEGORY, source_name=_SERVICE_SOURCE)
    if db is None or not db.is_available:
        raise DeviceConfigUnreadable(
            f"no database is configured, so device {device_id} cannot be read"
        )
    try:
        with db.engine.connect() as conn:
            row = conn.execute(
                text("SELECT configuration FROM devices WHERE id = :id"),
                {"id": device_id},
            ).fetchone()
    except Exception as exc:
        raise DeviceConfigUnreadable(
            f"the database did not answer for device {device_id}: {exc}"
        ) from exc
    if row is None:
        raise DeviceConfigUnreadable(f"there is no device {device_id} in this database")
    return row[0] if isinstance(row[0], dict) else {}


def _discovered_device_id() -> int | None:
    """The device row this host owns, or None when it cannot be identified.

    Lets a connect with no ``device_id`` still bind the session and read the
    row's driver. Discovery matches ``DEVICE_CATEGORY`` through the lab's
    category vocabulary; see the note on ``DEVICE_CATEGORY``.
    """
    try:
        db = get_database_manager(device_category=DEVICE_CATEGORY, source_name=_SERVICE_SOURCE)
        return db.device_id if db is not None and db.is_available else None
    except Exception as exc:  # discovery is best-effort; an explicit id still works
        _log.debug("Device discovery failed: %s", exc)
        return None


# =============================================================================
# Driver Access
# =============================================================================


def get_driver() -> DeviceDriverBase | None:
    """Get the current driver instance (may be None)."""
    return _DRIVER


def is_ready() -> bool:
    """Check if the device is ready for operations."""
    return _READY.is_set()


def get_ready_status() -> dict[str, Any]:
    """Get detailed ready status for diagnostics.

    THE UI SCOPES ON THIS. It polls every ExNode Type's ``/ready`` to work out
    which device each open session holds, then narrows the Resources, Tasks and
    Logs pages to those devices. Three keys carry that:

        ready               is there a usable session
        driver_initialized  is a driver object built
        session_device_id   WHICH device row this session is bound to

    Omit ``session_device_id`` and nothing raises. The ExNode is simply never
    recognised as connected, so the listing pages' "auto" scope WIDENS to every
    device on the PC instead of narrowing to this one. It looks like a filter
    that does not work rather than an ExNode that did not answer, so it gets
    debugged in the wrong place. ``tests/test_api.py::TestReadyStatusContract``
    enforces this across every registered type.

    Bind the module global to a local before returning it: disconnect clears it
    from another thread, and a test-then-read could see two different values.
    """
    session_device_id = _SESSION_DEVICE_ID
    return {
        "ready": is_ready(),
        # Both names: "driver" is what this package's own UI reads, "driver_type"
        # is what the generic Controls page reads. They are the same value.
        "driver": _CURRENT_DRIVER_TYPE,
        "driver_type": _CURRENT_DRIVER_TYPE,
        "driver_initialized": _DRIVER is not None,
        "session_device_id": session_device_id,
        "device_id": session_device_id,
    }


# =============================================================================
# Status (non-blocking, no decorator)
# =============================================================================


def get_status() -> dict[str, Any]:
    """Get current device status.

    Intentionally NOT wrapped with @unit_operation: status is read from
    in-memory driver fields (no hardware I/O), so it must remain non-blocking
    for the UI polling loop.
    """
    if _DRIVER is None:
        return {
            "state": STATE_DISCONNECTED,
            "state_text": "DISCONNECTED",
            "profile": None,
            "last_error": None,
            "driver": None,
        }
    status = _DRIVER.get_status()
    status["driver"] = _CURRENT_DRIVER_TYPE
    return status


def get_driver_type() -> str | None:
    """Name of the currently connected driver, or None when disconnected.

    Read from in-memory state (no hardware I/O) so it stays non-blocking, like
    ``get_status``. Adapters and the SKILL's generated tests rely on this.
    """
    return _CURRENT_DRIVER_TYPE


# =============================================================================
# P1 Unit Operations (use @unit_operation decorator)
# =============================================================================


def _resolve_connection(device_id: int | None, driver: str | None, profile: str) -> tuple[str, str]:
    """``(driver name, profile)`` for a connect. Pure resolution, no hardware.

    An explicit ``driver`` wins and needs no database. Otherwise the device row
    answers, and a row that cannot be read REFUSES the connect instead of
    becoming "configures nothing", which would quietly mean the mock. A
    ``profile`` of ``"default"`` means whatever the row or the driver prefers.
    """
    device_config: dict[str, Any] = {}
    if driver is None and device_id is not None:
        device_config = _load_device_config(device_id)
    resolved_driver = resolve_driver(device_config=device_config, explicit_driver=driver)
    resolved_profile = profile
    if profile == "default":
        resolved_profile = device_config.get(
            "profile", DRIVER_DEFAULT_PROFILES.get(resolved_driver, profile)
        )
    return resolved_driver, resolved_profile


@unit_operation(timeout_s=TIMEOUT_INITIALIZE_GUARD)
def initialize(
    driver: str | None = None,
    profile: str = "default",
    timeout_s: float = TIMEOUT_INITIALIZE,
    device_id: int | None = None,
    fallback_to_mock: bool = False,
    simulator: bool = False,
) -> dict[str, Any]:
    """Open a session with the device.

    With no ``driver``, the device row's ``configuration.driver`` decides; with
    no ``device_id`` either, discovery names the device this host owns. The
    session is bound to that row, which is what ``/ready`` publishes as
    ``session_device_id``.

    ``fallback_to_mock`` defaults to False: a real driver that fails to connect
    is a failure, not a reason to substitute a mock that reports success while
    the instrument does nothing.
    """

    def _op() -> dict[str, Any]:
        # A second connect over a live session would build a second driver and
        # orphan the first, still holding its port or vendor lock. Refuse; the
        # caller disconnects first.
        if _DRIVER is not None:
            raise OperationRejected(
                f"Already connected ({_CURRENT_DRIVER_TYPE}). Disconnect before connecting again."
            )

        bound_device_id = device_id if device_id is not None else _discovered_device_id()
        resolved_driver, resolved_profile = _resolve_connection(bound_device_id, driver, profile)

        try:
            connected = _connect_driver(resolved_driver, resolved_profile, timeout_s)
            fallback = False
        except Exception as exc:
            if not fallback_to_mock or resolved_driver == "mock":
                raise
            _log.warning(
                "Driver '%s' failed (%s); falling back to the mock because the caller "
                "asked for it. Real hardware will NOT be driven.",
                resolved_driver,
                exc,
            )
            connected = _connect_driver("mock", resolved_profile, timeout_s)
            fallback = True

        _publish_session(connected, bound_device_id)
        return {
            "success": True,
            "message": f"Connected ({connected[1]}, profile={resolved_profile})",
            "driver": connected[1],
            "fallback": fallback,
            "profile": resolved_profile,
            "device_id": bound_device_id,
        }

    return _run_tracked(
        name="{exnode_name}.initialize",
        task_type="initialize",
        parameters={
            "driver": driver,
            "profile": profile,
            "timeout_s": timeout_s,
            "device_id": device_id,
            "fallback_to_mock": fallback_to_mock,
        },
        simulator=simulator,
        fn=_op,
    )


def _connect_driver(
    driver_name: str, profile: str, timeout_s: float
) -> tuple[DeviceDriverBase, str]:
    """Build and connect one driver. Publishes nothing until it has connected."""
    cls = get_driver_class(driver_name)
    drv = cls(default_timeout_s=timeout_s)
    drv.initialize(profile=profile, timeout_s=timeout_s)
    return drv, driver_name


def _publish_session(connected: tuple[DeviceDriverBase, str], device_id: int | None) -> None:
    """Make a connected driver the session's, bound to its device row."""
    global _DRIVER, _CURRENT_DRIVER_TYPE, _SESSION_DEVICE_ID
    with _DRIVER_LOCK:
        _DRIVER, _CURRENT_DRIVER_TYPE = connected
        _SESSION_DEVICE_ID = device_id
    _READY.set()


def _clear_session() -> None:
    """Forget the session entirely, so ``/ready`` stops reporting a held device."""
    global _DRIVER, _CURRENT_DRIVER_TYPE, _SESSION_DEVICE_ID
    with _DRIVER_LOCK:
        _DRIVER = None
        _CURRENT_DRIVER_TYPE = None
        _SESSION_DEVICE_ID = None
    _READY.clear()


@unit_operation(timeout_s=TIMEOUT_DISCONNECT)
def disconnect(simulator: bool = False) -> dict[str, Any]:
    """Disconnect from the device."""

    def _op() -> dict[str, Any]:
        driver = _DRIVER
        try:
            if driver is not None:
                driver.disconnect()
        finally:
            # Cleared even if the driver raised: a session whose link is gone
            # must not keep claiming the device in /ready.
            _clear_session()
        return {"success": True, "message": "Disconnected"}

    return _run_tracked(
        name="{exnode_name}.disconnect",
        task_type="disconnect",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_HOME_GUARD)
def home(timeout_s: float = TIMEOUT_HOME, simulator: bool = False) -> dict[str, Any]:
    """Home all axes."""

    def _op() -> dict[str, Any]:
        _require_driver().home(timeout_s=timeout_s)
        return {"success": True, "message": "Home complete"}

    return _run_tracked(
        name="{exnode_name}.home",
        task_type="home",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_PARK_GUARD)
def park(timeout_s: float = TIMEOUT_PARK, simulator: bool = False) -> dict[str, Any]:
    """Move to parking position."""

    def _op() -> dict[str, Any]:
        _require_driver().park(timeout_s=timeout_s)
        return {"success": True, "message": "Park complete"}

    return _run_tracked(
        name="{exnode_name}.park",
        task_type="park",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


# =============================================================================
# P0 Emergency Operations (NO @unit_operation — bypass executor queue)
#
# P0 operations MUST NOT use @unit_operation because the executor thread
# may be blocked by the operation being interrupted. They run on the
# caller's thread and signal the executor thread via shared state.
#
# P0 operations MUST:
#   - call fail_running_tasks() to mark in-flight DB tasks as failed
#   - set the driver state to E_STOP or READY as appropriate
# =============================================================================


def stop(simulator: bool = False) -> dict[str, Any]:
    """Emergency stop (P0 — bypasses executor queue).

    Immediately stops all motion and places the device in E_STOP state.
    """
    return _run_tracked(
        name="{exnode_name}.stop",
        task_type="emergency_stop",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=lambda: _stop_impl(),
    )


def _stop_impl() -> dict[str, Any]:
    # If you kept the sensor stream, stop it here with emergency=True. It must
    # NOT wait for the sensor thread: a read in flight can take as long as its
    # budget, and that delay would land in front of stopping the device.
    #     _stop_sensor_stream(emergency=True)
    driver = get_driver()
    if driver is not None:
        driver.emergency_stop()
    _READY.clear()
    # Safety net: mark any in-flight tasks as failed so they don't stay "running" in the DB
    _TASK_MANAGER.fail_running_tasks("Interrupted by emergency stop")
    return {"success": True, "message": "Emergency stop executed"}


def release_e_stop(simulator: bool = False) -> dict[str, Any]:
    """Clear the E_STOP latch (P0 — must NOT queue on the executor).

    REQUIRED, not optional. The shared header shows a RELEASE button for every
    ExNode once it has been latched, without asking whether the node supports
    it. A node that answers ``/stop`` and not ``/release_e_stop`` answers 404 --
    the operator sees "Release not found" and is latched with no way out of the
    UI at all.

    NOT a ``@unit_operation``, for the same reason ``stop`` is not: an
    emergency stop interrupts whatever the executor was doing, so it may still
    be inside that operation. Queueing the recovery behind the thing it is
    recovering from turns a latched node into an unrecoverable one.

    Tear the session DOWN rather than resetting a flag. The latch lives on the
    driver, whose connection to the instrument was abandoned mid-operation, so
    the honest recovery is to drop it and let ``connect`` build a clean one.

    Do not assert anything the emergency stop made unknowable. If a resource's
    occupancy became ``unknown`` when the device stopped, it stays unknown --
    clearing a latch does not make anyone more certain where a plate is.
    """
    # _stop_sensor_stream(emergency=True)   # if you kept the sensor stream
    driver = get_driver()
    if driver is not None:
        try:
            driver.disconnect()
        except Exception as exc:
            # Recovery must not fail: a release that raises leaves the latch on.
            _log.warning("release_e_stop: disconnect failed: %s", exc)

    # The bound device id goes too: left set, /ready would go on telling the UI
    # this node holds the device after its session is gone.
    _clear_session()
    _STATUS_MANAGER.disconnected()
    return {
        "success": True,
        "simulator": simulator,
        "message": "E_STOP latch cleared and the session dropped. Connect to start a new one.",
    }


# =============================================================================
# Sensor Stream (P3 background) — OPTIONAL, DELETE IF NOT NEEDED
#
# Only keep this if the device produces readings that must STREAM CONTINUOUSLY.
# An on-demand read_* UO is enough for most devices, and costs no thread.
#
# NEVER hand-roll a polling loop. core.SensorManager already carries the parts
# that are easy to get wrong and silent when wrong: telling a BUSY executor from
# a BROKEN link, counting only real failures, and caching the last good reading
# so /status never touches hardware. See docs/SENSOR_PIPELINE.md.
#
# Uncomment the imports at the top of this file:
#     from execution_node.core.sensor_manager import (
#         ReadDecision, SensorHooks, SensorLogging, SensorManager, SensorSchedule,
#     )
# =============================================================================

# _SENSOR_LOG_MANAGER = LogManager(
#     device_category="{exnode_name}", source_name="{exnode_name}_sensor"
# )
#
# # Reused across stop/start, never rebuilt: only the manager that owns the old
# # thread can wait it out on the next start instead of running two loops.
# _SENSOR_MANAGER: SensorManager | None = None
#
#
# def _sensor_gate() -> ReadDecision:
#     """Whether to poll right now. Runs OFF the executor, so keep it cheap.
#
#     A closed gate skips the tick WITHOUT counting a failure -- the failure count
#     means "the driver was asked and it raised", and knowing there is no session
#     teaches you nothing about the link. Without this, a reconnect (which tears
#     the driver down by design) keeps re-declaring the loss it is fixing.
#
#     Return SKIP_AND_RESET instead of SKIP only when you know exactly why a read
#     would fail and it is NOT the link -- e.g. a motion holds the hardware. It
#     discards evidence, so do it deliberately. A plain bool is fine when a device
#     has only one kind of skip.
#     """
#     if _DRIVER is None or not _READY.is_set():
#         return ReadDecision.SKIP
#     return ReadDecision.READ
#
#
# def _read_sensors() -> dict[str, Any]:
#     """Runs ON the executor thread. Put EVERY round trip for one reading here,
#     so the values describe a single instant and share one timeout budget."""
#     driver = _DRIVER
#     if driver is None:
#         raise RuntimeError("Device is not connected")
#     return driver.get_environment()
#
#
# def _start_sensor_stream() -> None:
#     global _SENSOR_MANAGER
#     if _SENSOR_MANAGER is None:
#         _SENSOR_MANAGER = SensorManager(
#             name="{exnode_name}_sensor",
#             read=_read_sensors,
#             schedule=SensorSchedule(
#                 poll_interval_s=SENSOR_POLL_INTERVAL_S,
#                 # Short on purpose: exceeding it means the executor is busy,
#                 # which is a SKIP, not an error.
#                 read_timeout_s=SENSOR_READ_TIMEOUT_S,
#                 failure_threshold=CONNECTION_LOSS_THRESHOLD,
#                 # True re-arms after a declared loss (quieter). False retries on
#                 # the very next failure -- pick that only if recovery has to
#                 # fight for the connection.
#                 reset_failures_on_loss=True,
#             ),
#             log_manager=_SENSOR_LOG_MANAGER,
#             # Set log_failures=False for a fast poll: at 1 s, an hour of
#             # downtime is thousands of near-identical rows in /db/logs.
#             logging_policy=SensorLogging(log_failures=True),
#             hooks=SensorHooks(
#                 should_read=_sensor_gate,
#                 on_connection_lost=_trigger_watchdog_reconnect,
#             ),
#         )
#     _SENSOR_MANAGER.start()
#
#
# def _stop_sensor_stream(*, emergency: bool = False) -> None:
#     """Stop the stream. Pass emergency=True from any P0 path.
#
#     A P0 operation bypasses the executor queue precisely so it waits on nothing,
#     and a read in flight can take as long as its budget -- so an E-stop must
#     never join a sensor thread on its way to stopping the device.
#     """
#     if _SENSOR_MANAGER is not None:
#         _SENSOR_MANAGER.stop(join=not emergency)
#
#
# def _trigger_watchdog_reconnect() -> None:
#     """Called after CONNECTION_LOSS_THRESHOLD consecutive REAL failures.
#
#     Clearing _READY is the half that matters even if the reconnect fails: while
#     it is set, /status and callers' preconditions both claim the device is
#     usable, so a scheduler dispatches work into a dead link.
#     """
#     _READY.clear()
#     _STATUS_MANAGER.error()
#     # ...then attempt recovery on a daemon thread. See incubator/service.py.


# =============================================================================
# Error Recovery Operations
# =============================================================================


@unit_operation(timeout_s=TIMEOUT_EMERGENCY)
def abort(simulator: bool = False) -> dict[str, Any]:
    """Abort the current task and acknowledge an error: ERROR -> IDLE.

    Operations are refused until the session is re-established with a
    disconnect and a connect. An E_STOP stays latched; only ``release_e_stop``
    clears it. See ``DeviceDriverBase.abort`` for what the default sends.
    """

    def _op() -> dict[str, Any]:
        _require_driver(ready=False).abort()
        _READY.clear()
        return {"success": True, "message": ERR_RECONNECT_AFTER_ERROR}

    return _run_tracked(
        name="{exnode_name}.abort",
        task_type="abort",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_EMERGENCY)
def acknowledge_error(simulator: bool = False) -> dict[str, Any]:
    """Acknowledge an error: ERROR -> IDLE, then disconnect and connect to run again."""

    def _op() -> dict[str, Any]:
        _require_driver(ready=False).abort()
        _READY.clear()
        return {"success": True, "message": ERR_RECONNECT_AFTER_ERROR}

    return _run_tracked(
        name="{exnode_name}.acknowledge_error",
        task_type="acknowledge_error",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


# =============================================================================
# Device-Specific Unit Operations
# =============================================================================

# TODO: Add your device-specific unit operations here.
# Follow this pattern:
#
# @unit_operation(timeout_s=TIMEOUT_YOUR_OP_GUARD)
# def your_operation(param: type = default, simulator: bool = False) -> Dict[str, Any]:
#     """Docstring."""
#     def _op() -> Dict[str, Any]:
#         driver = _require_driver()  # refused (not a fault) when not connected
#         # Validate resource preconditions (if using resource manager)
#         # if _RESOURCE_MANAGER is not None:
#         #     _RESOURCE_MANAGER.validate_your_op()
#         driver.your_primitive(param=param)
#         # Apply state transition on success (if using resource manager)
#         # if _RESOURCE_MANAGER is not None:
#         #     _RESOURCE_MANAGER.apply_your_op()
#         return {"success": True, "message": "Operation complete"}
#
#     return _run_tracked(
#         name="{exnode_name}.your_operation",
#         task_type="your_task_type",  # must be in TASK_TYPE_MAP
#         parameters={"param": param, "simulator": simulator},
#         simulator=simulator,
#         fn=_op,
#     )


# =============================================================================
# Resource Management Operations (optional)
# =============================================================================

# TODO: If your device has named positions/slots, create resource_manager.py
# and add these operations. See centrifuge/resource_manager.py for reference.
#
# _RESOURCE_MANAGER: Optional[YourResourceManager] = None
#
# def get_resources() -> Dict[str, Any]: ...
# def occupy_resource(resource_name: str, occupied_by: str = None) -> Dict[str, Any]: ...
# def release_resource(resource_name: str) -> Dict[str, Any]: ...
# def force_set_resource(resource_name: str, is_occupied: bool, ...) -> Dict[str, Any]: ...
# def reset_resources() -> Dict[str, Any]: ...
