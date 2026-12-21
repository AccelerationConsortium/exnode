"""
Centrifuge Service Layer
> ExNodeFactory - Unit operations for Centrifuge ExNode Type

Composes primitives into higher-level unit operations with
executor thread integration and database logging.

All unit operations are routed through the executor thread
to ensure thread-safe hardware access.

Driver Selection:
  The driver is selected at connect time based on:
  1. Explicit 'driver' parameter passed to initialize()
  2. Device configuration in database (configuration.driver)
  3. Default: 'mock' (for testing without hardware)
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from execution_node.core.constants import ERR_NOT_CONNECTED
from execution_node.core.database import get_database_manager
from execution_node.core.errors import OperationRejected
from execution_node.core.executor import get_executor
from execution_node.core.log_manager import LogManager
from execution_node.core.status_manager import StatusManager
from execution_node.core.task_manager import TaskManager
from execution_node.core.unit_operation import unit_operation

from .constants import (
    DRIVER_DEFAULT_PROFILES,
    SPIN_TIME_MARGIN,
    STATE_DISCONNECTED,
    TASK_TYPE_MAP,
    TIMEOUT_DISCONNECT,
    TIMEOUT_DOOR,
    TIMEOUT_DOOR_GUARD,
    TIMEOUT_EMERGENCY,
    TIMEOUT_HOME,
    TIMEOUT_HOME_GUARD,
    TIMEOUT_INITIALIZE,
    TIMEOUT_INITIALIZE_GUARD,
    TIMEOUT_PARK,
    TIMEOUT_PARK_GUARD,
    TIMEOUT_PLATE_TRANSFER,
    TIMEOUT_PLATE_TRANSFER_GUARD,
    TIMEOUT_SPIN,
    TIMEOUT_SPIN_GUARD,
)
from .drivers import get_driver_class, list_drivers, resolve_driver
from .resource_manager import (
    CentrifugeResourceManager,
)

if TYPE_CHECKING:
    from .primitives import CentrifugeDriverBase

_log = logging.getLogger(__name__)

# =============================================================================
# Global State
# =============================================================================

_DRIVER: CentrifugeDriverBase | None = None
_DRIVER_LOCK = threading.Lock()
_READY = threading.Event()
_CURRENT_DRIVER_TYPE: str | None = None
_TASK_MANAGER = TaskManager(device_category="centrifuge", source_name="centrifuge_service")
_LOG_MANAGER = LogManager(device_category="centrifuge", source_name="centrifuge_service")
_STATUS_MANAGER = StatusManager(device_category="centrifuge", source_name="centrifuge_service")
_RESOURCE_MANAGER: CentrifugeResourceManager | None = None


def _restore_status_after_rejection() -> None:
    """Put ``devices.status`` back where it was before an inadmissible request.

    ``_run_tracked`` optimistically moves the row to operational/ready *before*
    running, so a rejection has to undo that rather than leave it mid-flight. A
    node with no driver is disconnected; one with a driver is idle and waiting.
    Neither is an error -- nothing was asked of the hardware.
    """
    if _DRIVER is None:
        _STATUS_MANAGER.disconnected()
    else:
        _STATUS_MANAGER.idle()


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
        a rejection : → idle (or disconnected) — the hardware was never touched
    """
    # Capability guard: reject a real Unit Operation the connected driver does not
    # advertise (e.g. the reserved standalone "spin" on the mock driver). This makes
    # ``supported_operations`` authoritative for EVERY caller — REST, MCP, Prefect —
    # not just the UI dropdown, so the label and the behavior can never disagree.
    # Only genuine UO names are gated (via UNIT_OPERATIONS); P0/recovery task types
    # such as ``stop_spin`` are not UO keys and pass through untouched, as does the
    # disconnected case (the impl raises its own "Not connected" error).
    driver = _DRIVER
    if driver is not None:
        from . import UNIT_OPERATIONS

        getter = getattr(driver, "supported_operations", None)
        if task_type in UNIT_OPERATIONS and callable(getter):
            try:
                supported = getter()
            except Exception:
                supported = None
            if supported is not None and task_type not in supported:
                raise OperationRejected(
                    f"Operation '{task_type}' is not supported by the connected "
                    f"'{_CURRENT_DRIVER_TYPE}' driver. Supported operations: "
                    f"{', '.join(sorted(supported))}."
                )

    db_task_type = TASK_TYPE_MAP.get(task_type, "manual_command")

    # Status before the operation starts
    if task_type == "initialize":
        _STATUS_MANAGER.ready()  # connecting phase
    else:
        _STATUS_MANAGER.operational()  # executing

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
                "message": f"{name}: simulator mode acknowledged by executor; physical command "
                "skipped",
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
        # The request was inadmissible and the hardware was never touched, so the
        # device is still whatever it was -- latching ``error`` here is what put
        # devices.status and /status into disagreement (M-CF3). The task is still
        # recorded as failed: the caller did not get what they asked for.
        _TASK_MANAGER.mark_failed(task_id, str(exc))
        _LOG_MANAGER.warning(f"{name} rejected", details=str(exc), task_id=task_id)
        _restore_status_after_rejection()
        raise
    except Exception as exc:
        _TASK_MANAGER.mark_failed(task_id, str(exc))
        _LOG_MANAGER.error(f"{name} failed", details=str(exc), task_id=task_id)
        _STATUS_MANAGER.error()
        raise

    success = result.get("success", True) if isinstance(result, dict) else True
    if success:
        _TASK_MANAGER.mark_completed(task_id)
        _LOG_MANAGER.info(f"{name} completed", task_id=task_id)
        if task_type in ("disconnect", "stop", "emergency_stop", "release_e_stop"):
            _STATUS_MANAGER.disconnected()
        else:
            _STATUS_MANAGER.idle()  # initialized / op done — waiting for next command
    else:
        _TASK_MANAGER.mark_failed(task_id, str(result))
        _LOG_MANAGER.error(f"{name} failed", details=str(result), task_id=task_id)
        _STATUS_MANAGER.error()
    return result if isinstance(result, dict) else {"success": True, "message": str(result)}


def _detach_session() -> CentrifugeDriverBase | None:
    """Clear the module's session state and return the driver that held it.

    Every path that ends a session -- ``disconnect``, ``drop_session``,
    ``release_e_stop`` -- has to leave these globals in the same place, because
    ``get_or_create_driver`` reuses ``_DRIVER`` whenever the requested type still
    matches ``_CURRENT_DRIVER_TYPE``. A path that closes the hardware but keeps
    the globals set hands that closed instance to the next Connect, which then
    re-enters ``initialize()`` on it -- which is exactly what made a *successful*
    disconnect unreconnectable while a failed one recovered fine.

    Only the in-memory part lives here. Hardware teardown differs per path
    (inline on the executor thread, a background thread, or an executor
    submission), so the caller gets the driver back and closes it however its
    own threading rules require.
    """
    global _DRIVER, _CURRENT_DRIVER_TYPE, _RESOURCE_MANAGER

    with _DRIVER_LOCK:
        driver = _DRIVER
        _DRIVER = None
        _CURRENT_DRIVER_TYPE = None

    _RESOURCE_MANAGER = None
    _READY.clear()
    return driver


def _break_wait_loops(driver: CentrifugeDriverBase) -> None:
    """Release any in-flight wait loop. In-memory flags only, no hardware I/O.

    ``_init_state = 0`` is the universal kill switch: EVERY unit operation
    (home / door_open / door_close / load_plate / unload_plate / spin /
    initialize) blocks in ``_wait_status``, which returns as soon as
    ``_init_state < 2`` -- so this one assignment covers a recovery applied
    during *any* operation. The spin flag is the driver's ONLY additional sticky
    wait-state (it suppresses the intermediate hardware completion events fired during
    a spin cycle); clear it so a spin interrupted by an E-stop does not leave that
    "ignore events" mode latched.

    Safe from any thread, which is the point: the callers are recovery paths that
    must not block on the executor thread they are trying to free.
    """
    try:
        driver._init_state = 0  # type: ignore[attr-defined]
        if hasattr(driver, "_spin_cycle_waiting"):
            driver._spin_cycle_waiting = False  # type: ignore[attr-defined]
    except Exception:
        pass


def get_or_create_driver(
    driver_type: str = "mock",
    timeout_s: float = 30.0,
) -> CentrifugeDriverBase:
    """
    Get or create the global driver instance.

    Args:
        driver_type: Driver to use (e.g. 'mock')
        timeout_s: Default timeout for the driver

    Returns:
        CentrifugeDriverBase instance
    """
    global _DRIVER, _CURRENT_DRIVER_TYPE

    with _DRIVER_LOCK:
        # If driver exists and matches type, return it
        if _DRIVER is not None and driver_type == _CURRENT_DRIVER_TYPE:
            return _DRIVER

        # If different driver type requested, disconnect existing
        if _DRIVER is not None and driver_type != _CURRENT_DRIVER_TYPE:
            _log.info(f"Switching driver from {_CURRENT_DRIVER_TYPE} to {driver_type}")
            try:
                _DRIVER.disconnect()
            except Exception as e:
                _log.warning(f"Error disconnecting old driver: {e}")
            _DRIVER = None

        # Create new driver
        driver_class = get_driver_class(driver_type)
        _DRIVER = driver_class(default_timeout_s=timeout_s)
        _CURRENT_DRIVER_TYPE = driver_type
        _log.info(f"Created {driver_type} driver")
        return _DRIVER


def get_driver() -> CentrifugeDriverBase | None:
    """Get the current driver instance (may be None)."""
    return _DRIVER


def get_resource_manager() -> CentrifugeResourceManager | None:
    """Get the resource manager instance (may be None before connect)."""
    return _RESOURCE_MANAGER


def get_driver_type() -> str | None:
    """Get the current driver type name."""
    return _CURRENT_DRIVER_TYPE


def is_ready() -> bool:
    """Check if service is ready for operations."""
    return _READY.is_set()


def get_ready_status() -> dict[str, Any]:
    """Get detailed ready status."""
    try:
        db = get_database_manager(device_category="centrifuge", source_name="centrifuge_agent")
        db_connected = db.is_available
        device_id = db.device_id
        pc_id = db.pc_id
    except Exception as e:
        _log.warning(f"Database not available: {e}")
        db_connected = False
        device_id = None
        pc_id = None

    # Read the public device_id, not the private attribute, and bind the global
    # to a local first (M-CORE1). The expression this replaces read
    # _RESOURCE_MANAGER twice -- once to test for None, once to dereference --
    # while release_e_stop/disconnect set it to None from another thread.
    #
    # Under the GIL that gap is not actually reachable: the two reads compile to
    # adjacent LOAD_GLOBALs with no eval-breaker check between them, and a probe
    # at 2M iterations with a 1ns switch interval never triggered it. So this is
    # not a bug fix for today's interpreter -- it is correctness that does not
    # depend on that guarantee. A free-threaded build (PEP 703) removes it, and
    # a single read is clearer regardless.
    rm = _RESOURCE_MANAGER
    session_device_id = rm.device_id if rm is not None else None
    return {
        "ready": is_ready(),
        "driver_type": _CURRENT_DRIVER_TYPE,
        "driver_initialized": _DRIVER is not None and _DRIVER.state > 0,
        "available_drivers": list_drivers(),
        "db_connected": db_connected,
        "device_id": device_id,
        "session_device_id": session_device_id,
        "pc_id": pc_id,
    }


# =============================================================================
# Connection Unit Operations
# =============================================================================


def get_status() -> dict[str, Any]:
    """
    Get current centrifuge status.

    Intentionally **not** wrapped with ``@unit_operation``: status is read from
    in-memory driver fields and the resource manager (no hardware I/O). Queuing
    it on the single hardware executor would block every ``/centrifuge/status``
    call behind long moves (e.g. ``load_plate``), making the UI look frozen.

    Returns:
        Status dictionary
    """
    if _DRIVER is None:
        return {
            "state": STATE_DISCONNECTED,
            "state_text": "DISCONNECTED",
            "driver": None,
            "profile": None,
            "last_error": None,
            "is_ready": False,
            "buckets": {"1": False, "2": False},
            "resources": {},
            "message": "Not initialized. Call connect to initialize.",
        }
    status = _DRIVER.get_status()
    status["driver"] = _CURRENT_DRIVER_TYPE
    if _RESOURCE_MANAGER is not None:
        status["resources"] = _RESOURCE_MANAGER.get_all()
    return status


@unit_operation(timeout_s=TIMEOUT_INITIALIZE_GUARD)
def initialize(
    driver: str | None = None,
    profile: str = "default",
    timeout_s: float = TIMEOUT_INITIALIZE,
    device_id: int | None = None,
    fallback_to_mock: bool = False,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Initialize and connect to a centrifuge.

    This is a P1 (manual) priority operation.

    Driver Selection (priority order):
      1. Explicit 'driver' parameter
      2. Device configuration from database (if device_id provided)
      3. Device type name mapping (if device_id provided)
      4. Default to 'mock'

    Fallback Behavior:
      fallback_to_mock defaults to False: a failed real-driver connection returns
      success=False rather than silently substituting a mock and reporting success
      (which would let an orchestrator believe a spin ran that never did). To run
      against a simulator, request it explicitly (driver='mock' or simulator=True),
      or opt in with fallback_to_mock=True.

    Args:
        driver: Driver to use (e.g. 'mock') - optional if device_id provided
        profile: Device profile name (driver-specific)
        timeout_s: Timeout in seconds
        device_id: Device ID from database for auto-driver selection
        fallback_to_mock: If True, fall back to mock on connection failure (default False)

    Returns:
        Result dictionary with success status
    """

    def _op() -> dict[str, Any]:
        _log.info(
            "initialize: driver=%s, profile=%s, device_id=%s, fallback_to_mock=%s",
            driver,
            profile,
            device_id,
            fallback_to_mock,
        )
        executor = get_executor()

        # Resolve driver from database if device_id provided and no explicit driver
        resolved_driver = driver
        resolved_profile = profile

        if device_id is not None and driver is None:
            try:
                db = get_database_manager(
                    device_category="centrifuge", source_name="centrifuge_service"
                )
                if db.is_available:
                    with db.engine.connect() as conn:
                        result = conn.execute(
                            text("""
                            SELECT dt.name as device_type, d.configuration
                            FROM devices d
                            JOIN device_types dt ON d.device_type_id = dt.id
                            WHERE d.id = :device_id
                        """),
                            {"device_id": device_id},
                        )
                        row = result.fetchone()
                        if row:
                            device_type = row[0]
                            device_config = row[1] or {}
                            resolved_driver = resolve_driver(
                                device_type_name=device_type,
                                device_config=device_config,
                                explicit_driver=driver,
                            )
                            if profile == "default" and "profile" in device_config:
                                resolved_profile = device_config["profile"]
                            _log.info(
                                "Auto-selected driver '%s' for device_id=%s (type=%s)",
                                resolved_driver,
                                device_id,
                                device_type,
                            )
            except Exception as e:
                _log.warning(f"Could not resolve driver from database: {e}")

        if resolved_driver is None:
            resolved_driver = "mock"

        # Auto-select driver-specific default profile if 'default' doesn't exist
        def _get_profile_for_driver(drv_name: str, requested_profile: str) -> str:
            if requested_profile != "default":
                return requested_profile
            return DRIVER_DEFAULT_PROFILES.get(drv_name, requested_profile)

        def _try_driver(drv_name: str) -> dict[str, Any]:
            global _RESOURCE_MANAGER
            actual_profile = _get_profile_for_driver(drv_name, resolved_profile)
            _log.info(f"Trying driver '{drv_name}' with profile '{actual_profile}'")
            drv = get_or_create_driver(driver_type=drv_name, timeout_s=timeout_s)
            drv.initialize(actual_profile, timeout_s=timeout_s)
            _READY.set()

            # Initialise resource manager (DB-backed if device_id available)
            _RESOURCE_MANAGER = CentrifugeResourceManager(device_id=device_id)
            _log.info("Resource manager initialised for device_id=%s", device_id)

            return {
                "success": True,
                "message": f"Initialized {drv_name} driver with profile '{actual_profile}'",
                "driver": drv_name,
                "profile": actual_profile,
                "device_id": device_id,
            }

        def _do():
            try:
                return _try_driver(resolved_driver)
            except Exception as e:
                _log.warning(f"Driver '{resolved_driver}' failed: {e}")
                if fallback_to_mock and resolved_driver != "mock":
                    _log.info("Falling back to mock driver")
                    try:
                        result = _try_driver("mock")
                        result["message"] = (
                            f"Connected to mock driver ('{resolved_driver}' failed: {e})"
                        )
                        result["fallback"] = True
                        result["original_driver"] = resolved_driver
                        result["original_error"] = str(e)
                        return result
                    except Exception as e2:
                        _log.error(f"Mock driver also failed: {e2}")
                        raise e from e2
                raise

        try:
            return executor.call(_do, timeout_s=timeout_s + 10.0)
        except Exception as e:
            _log.error(f"Initialize failed: {e}")
            return {
                "success": False,
                "message": str(e),
                "driver": resolved_driver,
                "profile": resolved_profile,
                "device_id": device_id,
            }

    return _run_tracked(
        name="centrifuge.initialize",
        task_type="initialize",
        parameters={
            "driver": driver,
            "profile": profile,
            "timeout_s": timeout_s,
            "device_id": device_id,
            "fallback_to_mock": fallback_to_mock,
            "simulator": simulator,
        },
        simulator=simulator,
        fn=_op,
    )


def switch_driver(
    driver: str,
    profile: str = "default",
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """
    Switch to a different driver (disconnect current and connect new).

    This is a P1 (manual) priority operation.

    Args:
        driver: Driver to switch to (e.g. 'mock')
        profile: Device profile name
        timeout_s: Timeout in seconds

    Returns:
        Result dictionary with success status
    """
    # Disconnect current driver
    disconnect()

    # Connect with new driver (no fallback when explicitly switching)
    return initialize(
        driver=driver,
        profile=profile,
        timeout_s=timeout_s,
        fallback_to_mock=False,
    )


@unit_operation(timeout_s=TIMEOUT_DISCONNECT)
def disconnect(simulator: bool = False) -> dict[str, Any]:
    """
    Disconnect from the centrifuge.

    This is a P1 (manual) priority operation.

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.disconnect",
        task_type="disconnect",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=lambda: _disconnect_impl(),
    )


def _disconnect_impl() -> dict[str, Any]:
    # Detach first, then close. This runs on the executor thread that owns the
    # hardware handle (the REST handler dispatches it via ``ex.call``), so the close is safe
    # to do inline -- but the session must be detached whether or not the close
    # succeeds, or Connect reuses a driver whose hardware is gone. See
    # ``_detach_session``.
    driver = _detach_session()
    if driver is not None:
        driver.disconnect()
    return {"success": True, "message": "Disconnected"}


def drop_session(simulator: bool = False) -> dict[str, Any]:
    """Drop the in-process driver session without blocking on the executor queue.

    Use when ``disconnect()`` times out because the executor thread is stuck in a
    long hardware wait. Clears software state so Connect can run again; may leave the
    hardware session open until the next Connect or API restart.
    """
    driver = _detach_session()

    if driver is not None:
        _break_wait_loops(driver)

        def _close_in_background() -> None:
            try:
                driver.disconnect()
            except Exception as exc:
                _log.warning("drop_session: driver.disconnect in background: %s", exc)

        threading.Thread(
            target=_close_in_background, daemon=True, name="centrifuge-disconnect"
        ).start()

    _LOG_MANAGER.info("Centrifuge session dropped (software disconnect)")
    return {
        "success": True,
        "message": "Disconnected (session dropped)",
        "simulator": simulator,
    }


def stop(simulator: bool = False) -> dict[str, Any]:
    """
    Emergency stop (P0 - bypasses executor queue).

    This immediately stops all motion and places
    the device in E_STOP state.

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.stop",
        task_type="emergency_stop",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=lambda: _stop_impl(),
    )


def _stop_impl() -> dict[str, Any]:
    # P0 operations bypass the executor queue
    driver = get_driver()
    if driver is not None:
        driver.emergency_stop()
    _READY.clear()
    # Safety net: mark any in-flight tasks as failed so they don't stay "running" in the DB
    _TASK_MANAGER.fail_running_tasks("Interrupted by emergency stop")
    return {"success": True, "message": "Emergency stop executed"}


# =============================================================================
# Standard Unit Operations
# =============================================================================


@unit_operation(timeout_s=TIMEOUT_HOME_GUARD)
def home(timeout_s: float = TIMEOUT_HOME, simulator: bool = False) -> dict[str, Any]:
    """
    Home all axes.

    Args:
        timeout_s: Timeout in seconds

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.home",
        task_type="home",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=lambda: _home_impl(timeout_s),
    )


def _home_impl(timeout_s: float) -> dict[str, Any]:
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)
    _DRIVER.home(timeout_s=timeout_s)
    return {"success": True, "message": "Home complete"}


@unit_operation(timeout_s=TIMEOUT_PARK_GUARD)
def park(timeout_s: float = TIMEOUT_PARK, simulator: bool = False) -> dict[str, Any]:
    """
    Move to parking position.

    Args:
        timeout_s: Timeout in seconds

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.park",
        task_type="park",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=lambda: _park_impl(timeout_s),
    )


def _park_impl(timeout_s: float) -> dict[str, Any]:
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)
    _DRIVER.park(timeout_s=timeout_s)
    return {"success": True, "message": "Park complete"}


# =============================================================================
# Door Unit Operations
# =============================================================================


@unit_operation(timeout_s=TIMEOUT_DOOR_GUARD)
def door_open(
    bucket_number: int = 1, timeout_s: float = TIMEOUT_DOOR, simulator: bool = False
) -> dict[str, Any]:
    """
    Open door to access specified bucket.

    Args:
        bucket_number: Bucket to access (1 or 2)
        timeout_s: Timeout in seconds

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.door_open",
        task_type="door_open",
        parameters={"bucket_number": bucket_number, "timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=lambda: _door_open_impl(bucket_number, timeout_s),
    )


def _door_open_impl(bucket_number: int, timeout_s: float) -> dict[str, Any]:
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)
    _DRIVER.open_door(bucket_number, timeout_s=timeout_s)
    return {
        "success": True,
        "message": f"Door opened (bucket {bucket_number})",
        "bucket_number": bucket_number,
    }


@unit_operation(timeout_s=TIMEOUT_DOOR_GUARD)
def door_close(timeout_s: float = TIMEOUT_DOOR, simulator: bool = False) -> dict[str, Any]:
    """
    Close the centrifuge door.

    Args:
        timeout_s: Timeout in seconds

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.door_close",
        task_type="door_close",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=lambda: _door_close_impl(timeout_s),
    )


def _door_close_impl(timeout_s: float) -> dict[str, Any]:
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)
    _DRIVER.close_door(timeout_s=timeout_s)
    return {"success": True, "message": "Door closed"}


# =============================================================================
# Plate Unit Operations
# =============================================================================


# A plate-loading driver runs open door → transfer → close door; the executor
# limit must cover those 3 substeps plus grace.
@unit_operation(timeout_s=TIMEOUT_PLATE_TRANSFER_GUARD)
def load_plate(
    bucket_number: int = 1,
    gripper_offset: float = 8.0,
    plate_height: float = 15.0,
    speed: int = 0,
    options: int = 0,
    timeout_s: float = TIMEOUT_PLATE_TRANSFER,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Load a plate into the specified bucket.

    A plate-loading driver typically opens the door to the bucket, transfers the plate,
    then closes the door. ``timeout_s`` is split across those phases (each gets at least 45 s).

    Args:
        bucket_number: Target bucket (1 or 2)
        gripper_offset: Gripper offset in mm (2.6-21.1)
        plate_height: Plate height in mm (2.6-48.3)
        speed: Loading speed (0=slow, 1=medium, 2=fast)
        options: Loading options bitmask
        timeout_s: Total budget in seconds for the full door/load/close sequence

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.load_plate",
        task_type="load_plate",
        parameters={
            "bucket_number": bucket_number,
            "gripper_offset": gripper_offset,
            "plate_height": plate_height,
            "speed": speed,
            "options": options,
            "timeout_s": timeout_s,
            "simulator": simulator,
        },
        simulator=simulator,
        fn=lambda: _load_plate_impl(
            bucket_number, gripper_offset, plate_height, speed, options, timeout_s
        ),
    )


def _load_plate_impl(
    bucket_number: int,
    gripper_offset: float,
    plate_height: float,
    speed: int,
    options: int,
    timeout_s: float,
) -> dict[str, Any]:
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)

    # Validate resource preconditions
    if _RESOURCE_MANAGER is not None:
        _RESOURCE_MANAGER.validate_load(bucket_number)

    _DRIVER.load_plate(
        bucket_number=bucket_number,
        gripper_offset=gripper_offset,
        plate_height=plate_height,
        speed=speed,
        options=options,
        timeout_s=timeout_s,
    )

    # Apply state transition on success
    if _RESOURCE_MANAGER is not None:
        _RESOURCE_MANAGER.apply_load(bucket_number)

    return {
        "success": True,
        "message": f"Plate loaded (bucket {bucket_number})",
        "bucket_number": bucket_number,
    }


@unit_operation(timeout_s=TIMEOUT_PLATE_TRANSFER_GUARD)
def unload_plate(
    bucket_number: int = 1,
    gripper_offset: float = 8.0,
    plate_height: float = 15.0,
    speed: int = 0,
    options: int = 0,
    timeout_s: float = TIMEOUT_PLATE_TRANSFER,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Unload a plate from the specified bucket.

    A plate-loading driver typically opens the door, transfers the plate, then closes the door;
    ``timeout_s`` is split across those phases (each gets at least 45 s).

    Args:
        bucket_number: Source bucket (1 or 2)
        gripper_offset: Gripper offset in mm (2.6-21.1)
        plate_height: Plate height in mm (2.6-48.3)
        speed: Unloading speed (0=slow, 1=medium, 2=fast)
        options: Unloading options bitmask
        timeout_s: Total budget in seconds for the full sequence

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.unload_plate",
        task_type="unload_plate",
        parameters={
            "bucket_number": bucket_number,
            "gripper_offset": gripper_offset,
            "plate_height": plate_height,
            "speed": speed,
            "options": options,
            "timeout_s": timeout_s,
            "simulator": simulator,
        },
        simulator=simulator,
        fn=lambda: _unload_plate_impl(
            bucket_number, gripper_offset, plate_height, speed, options, timeout_s
        ),
    )


def _unload_plate_impl(
    bucket_number: int,
    gripper_offset: float,
    plate_height: float,
    speed: int,
    options: int,
    timeout_s: float,
) -> dict[str, Any]:
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)

    # Validate resource preconditions
    if _RESOURCE_MANAGER is not None:
        _RESOURCE_MANAGER.validate_unload(bucket_number)

    _DRIVER.unload_plate(
        bucket_number=bucket_number,
        gripper_offset=gripper_offset,
        plate_height=plate_height,
        speed=speed,
        options=options,
        timeout_s=timeout_s,
    )

    # Apply state transition on success
    if _RESOURCE_MANAGER is not None:
        _RESOURCE_MANAGER.apply_unload(bucket_number)

    return {
        "success": True,
        "message": f"Plate unloaded (bucket {bucket_number})",
        "bucket_number": bucket_number,
    }


# =============================================================================
# Spin Unit Operations
# =============================================================================


@unit_operation(timeout_s=TIMEOUT_SPIN_GUARD)
def spin(
    velocity_percent: int,
    time_seconds: int,
    accel_percent: int = 50,
    decel_percent: int = 50,
    timeout_s: float = TIMEOUT_SPIN,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Standalone rotor spin (no plate load/unload), via the driver's ``spin`` method.

    Reserved for hardware that exposes a *simple* spin distinct from the compound
    :func:`spin_cycle`. The mock driver declares ``spin`` in its
    ``UNSUPPORTED_OPERATIONS``, so the capability guard in :func:`_run_tracked`
    rejects this before any hardware call; only a driver that advertises ``spin``
    reaches :func:`_simple_spin_impl`. Such drivers use :func:`spin_cycle`.

    Args:
        velocity_percent: Spin velocity 0-100%
        time_seconds: Spin duration in seconds
        accel_percent: Acceleration 0-100%
        decel_percent: Deceleration 0-100%
        timeout_s: Timeout in seconds

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.spin",
        task_type="spin",
        parameters={
            "velocity_percent": velocity_percent,
            "time_seconds": time_seconds,
            "accel_percent": accel_percent,
            "decel_percent": decel_percent,
            "timeout_s": timeout_s,
            "simulator": simulator,
        },
        simulator=simulator,
        fn=lambda: _simple_spin_impl(
            velocity_percent,
            time_seconds,
            accel_percent,
            decel_percent,
            timeout_s,
        ),
    )


def _simple_spin_impl(
    velocity_percent: int,
    time_seconds: int,
    accel_percent: int,
    decel_percent: int,
    timeout_s: float,
) -> dict[str, Any]:
    """Standalone rotor spin (no plate load/unload) via the driver's ``spin``.

    Distinct from :func:`_spin_impl` (the compound SpinCycle): there is no transfer-
    station load step, so the ``spin_cycle`` load precondition does not apply here.
    Only drivers that advertise ``spin`` (via ``supported_operations``) reach this —
    the capability guard in ``_run_tracked`` rejects it for the mock driver — so the base
    class's default ``spin`` (which raises NotImplementedError) is never hit in
    practice; a supporting driver overrides it.
    """
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)

    # Keep the guard timeout above the requested rotor time (+ ramps margin).
    min_timeout = float(time_seconds) + SPIN_TIME_MARGIN
    effective_timeout = max(float(timeout_s), min_timeout)
    effective_timeout = min(effective_timeout, TIMEOUT_SPIN_GUARD)

    _DRIVER.spin(
        velocity_percent=float(velocity_percent),
        time_seconds=time_seconds,
        accel_percent=float(accel_percent),
        decel_percent=float(decel_percent),
        timeout_s=effective_timeout,
    )
    return {
        "success": True,
        "message": f"Spin complete ({velocity_percent}% for {time_seconds}s)",
        "velocity_percent": velocity_percent,
        "time_seconds": time_seconds,
    }


@unit_operation(timeout_s=TIMEOUT_SPIN_GUARD)
def spin_cycle(
    velocity_percent: int,
    time_seconds: int,
    accel_percent: int = 50,
    decel_percent: int = 50,
    timeout_s: float = TIMEOUT_SPIN,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Execute a full spin cycle (load plate 1 from transfer, spin, then unload).

    This is the compound operation plate-loading centrifuges typically perform and is
    the spin the UI exposes. It drives the driver's ``spin_cycle`` (via
    :func:`_spin_impl`), whereas the reserved standalone :func:`spin` drives the
    driver's ``spin``. The two names exist so a future device can offer a distinct
    simple ``spin`` alongside this cycle, gated per driver via ``supported_operations``.

    Args:
        velocity_percent: Spin velocity 0-100%
        time_seconds: Spin duration in seconds
        accel_percent: Acceleration 0-100%
        decel_percent: Deceleration 0-100%
        timeout_s: Timeout in seconds

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.spin_cycle",
        task_type="spin_cycle",
        parameters={
            "velocity_percent": velocity_percent,
            "time_seconds": time_seconds,
            "accel_percent": accel_percent,
            "decel_percent": decel_percent,
            "timeout_s": timeout_s,
            "simulator": simulator,
        },
        simulator=simulator,
        fn=lambda: _spin_impl(
            velocity_percent,
            time_seconds,
            accel_percent,
            decel_percent,
            timeout_s,
        ),
    )


def _spin_impl(
    velocity_percent: int,
    time_seconds: int,
    accel_percent: int,
    decel_percent: int,
    timeout_s: float,
) -> dict[str, Any]:
    if _DRIVER is None:
        raise OperationRejected(ERR_NOT_CONNECTED)

    # Validate resource preconditions
    if _RESOURCE_MANAGER is not None:
        _RESOURCE_MANAGER.validate_spin()

    # SpinCycle can exceed time_seconds (loader phases); keep margin vs rotor time.
    min_timeout = float(time_seconds) + SPIN_TIME_MARGIN
    effective_timeout = max(float(timeout_s), min_timeout)
    effective_timeout = min(effective_timeout, TIMEOUT_SPIN_GUARD)
    _DRIVER.spin_cycle(
        velocity_percent=float(velocity_percent),
        time_seconds=time_seconds,
        accel_percent=float(accel_percent),
        decel_percent=float(decel_percent),
        timeout_s=effective_timeout,
    )

    return {
        "success": True,
        "message": f"Spin complete ({velocity_percent}% for {time_seconds}s)",
        "velocity_percent": velocity_percent,
        "time_seconds": time_seconds,
    }


def stop_spin(bucket_number: int = 1, simulator: bool = False) -> dict[str, Any]:
    """
    Stop current spin cycle (P0 - Emergency).

    This bypasses the executor queue for immediate response.

    Args:
        bucket_number: Bucket to open after stopping

    Returns:
        Result dictionary
    """
    return _run_tracked(
        name="centrifuge.stop_spin",
        task_type="stop_spin",
        parameters={"bucket_number": bucket_number, "simulator": simulator},
        simulator=simulator,
        fn=lambda: _stop_spin_impl(bucket_number),
    )


def _stop_spin_impl(bucket_number: int) -> dict[str, Any]:
    # P0 operations bypass the executor queue
    driver = get_driver()
    if driver is not None:
        driver.stop_spin(bucket_number)
    # Safety net: mark any in-flight tasks as failed so they don't stay "running" in the DB
    _TASK_MANAGER.fail_running_tasks("Interrupted by stop_spin")
    return {
        "success": True,
        "message": f"Spin stopped (bucket {bucket_number})",
        "bucket_number": bucket_number,
    }


# =============================================================================
# Error Recovery Unit Operations
# =============================================================================


@unit_operation(timeout_s=TIMEOUT_EMERGENCY)
def abort() -> dict[str, Any]:
    """
    Abort current task and clear error state.

    Returns:
        Result dictionary
    """
    if _DRIVER is None:
        return {"success": True, "message": "No driver to abort"}
    if hasattr(_DRIVER, "abort"):
        _DRIVER.abort()
    return {"success": True, "message": "Aborted"}


@unit_operation(timeout_s=TIMEOUT_EMERGENCY)
def acknowledge_error() -> dict[str, Any]:
    """
    Acknowledge and clear error state.

    Transitions from ERROR → IDLE state.

    Returns:
        Result dictionary
    """
    if _DRIVER is None:
        return {"success": True, "message": "No driver"}
    if hasattr(_DRIVER, "abort"):
        _DRIVER.abort()  # Clear error state
    return {"success": True, "message": "Error acknowledged"}


def _release_e_stop_impl() -> dict[str, Any]:
    """Clear the latched emergency state without waiting on the executor.

    Release is a recovery action, so it must NOT block on the executor thread
    (@unit_operation) — that thread is often exactly what is wedged when an operator
    hits E-stop + release (e.g. the driver blocked mid spin cycle on an imbalance
    fault). Split by concern:

      * Software session drop (in-memory only, no hardware I/O) bypasses the
        executor entirely so release ALWAYS returns promptly and Connect can re-run.
      * Hardware teardown (latch release, abort, close) still touches the
        hardware handle, which may be thread-affine (a COM/ActiveX control is),
        so it is enqueued on the executor thread via non-blocking ``submit()``
        rather than run on a foreign thread. If the executor is free it runs at once
        on the owning thread; if it is wedged it stays queued until recovery, and an
        API restart clears it.
    """
    driver = _detach_session()

    executor_unavailable = False
    if driver is not None:
        _break_wait_loops(driver)

        def _hw_teardown() -> None:
            # Runs on the executor thread that owns the hardware handle, keeping access
            # single-threaded (vendor COM/ActiveX controls are thread-affine).
            try:
                hook = getattr(driver, "release_emergency_stop", None)
                if callable(hook):
                    hook()
            except Exception as exc:
                _log.warning("release_e_stop: release_emergency_stop failed: %s", exc)
            try:
                if hasattr(driver, "abort"):
                    driver.abort()
            except Exception as exc:
                _log.warning("release_e_stop: abort failed: %s", exc)
            try:
                driver.disconnect()
            except Exception as exc:
                _log.warning("release_e_stop: disconnect failed: %s", exc)

        # Bypass the executor's *wait*, not its *thread*: enqueue the hardware
        # teardown non-blocking so it runs on the thread that owns the hardware. If the executor
        # is free it runs at once; if it is wedged it stays queued until recovery /
        # restart. Either way this request returns immediately.
        try:
            ex = get_executor()
            if ex.is_running:
                ex.submit(_hw_teardown)
            else:
                executor_unavailable = True
        except Exception as exc:
            _log.warning("release_e_stop: could not enqueue hardware teardown: %s", exc)
            executor_unavailable = True

    _LOG_MANAGER.info("Centrifuge e-stop released (software session dropped)")
    message = (
        "E-stop / emergency latch cleared and driver session dropped. "
        "Use Connect again to re-establish the session."
    )
    if executor_unavailable:
        message = (
            "E-stop / emergency latch cleared and driver session dropped, but the "
            "executor is unavailable to close the hardware cleanly — an API restart "
            "is recommended before reconnecting."
        )
    return {"success": True, "message": message}


def release_e_stop(simulator: bool = False) -> dict[str, Any]:
    """Clear latched emergency state and drop the driver so Connect can re-run.

    P0 recovery: intentionally NOT wrapped with ``@unit_operation`` so it never
    blocks on the (possibly wedged) executor queue — mirrors ``stop`` / ``stop_spin``.
    """
    return _run_tracked(
        name="centrifuge.release_e_stop",
        task_type="release_e_stop",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=_release_e_stop_impl,
    )


# =============================================================================
# Resource Management Operations
# =============================================================================


def get_resources() -> dict[str, Any]:
    """Get current state of all centrifuge resources."""
    if _RESOURCE_MANAGER is None:
        return {"resources": {}, "message": "Resource manager not initialised (call connect first)"}
    return {"resources": _RESOURCE_MANAGER.get_all()}


def occupy_resource(resource_name: str, occupied_by: int | None = None) -> dict[str, Any]:
    """Mark a resource as occupied (e.g. robot placed plate on transfer station).

    Args:
        resource_name: Resource to occupy ('Transfer-Station', 'plate_1', 'plate_2')
        occupied_by: Optional plate identifier / barcode

    Returns:
        Result dictionary with updated resource state
    """
    if _RESOURCE_MANAGER is None:
        raise RuntimeError("Resource manager not initialised. Call connect first.")
    state = _RESOURCE_MANAGER.occupy(resource_name, occupied_by)
    _LOG_MANAGER.info(
        f"Resource '{resource_name}' occupied",
        details=f"occupied_by={occupied_by}",
    )
    return {"success": True, "resource": resource_name, "state": state}


def release_resource(resource_name: str) -> dict[str, Any]:
    """Mark a resource as empty (e.g. robot picked plate from transfer station).

    Args:
        resource_name: Resource to release ('Transfer-Station', 'plate_1', 'plate_2')

    Returns:
        Result dictionary with updated resource state
    """
    if _RESOURCE_MANAGER is None:
        raise RuntimeError("Resource manager not initialised. Call connect first.")
    state = _RESOURCE_MANAGER.release(resource_name)
    _LOG_MANAGER.info(f"Resource '{resource_name}' released")
    return {"success": True, "resource": resource_name, "state": state}


def force_set_resource(
    resource_name: str,
    is_occupied: bool,
    # A plate id, as storage_locations.plate_id stores it and this type's REST
    # models already declare it. The annotation said str, which was never true
    # of anything that reached it.
    occupied_by: int | None = None,
    plate_barcode: str | None = None,
) -> dict[str, Any]:
    """Force-set resource state (for recovery / manual override).

    Args:
        resource_name: Resource to update
        is_occupied: New occupancy state
        occupied_by: Optional plate identifier
        plate_barcode: Optional plate barcode

    Returns:
        Result dictionary with updated resource state
    """
    if _RESOURCE_MANAGER is None:
        raise RuntimeError("Resource manager not initialised. Call connect first.")
    state = _RESOURCE_MANAGER.force_set(resource_name, is_occupied, occupied_by, plate_barcode)
    _LOG_MANAGER.info(
        f"Resource '{resource_name}' force-set",
        details=f"is_occupied={is_occupied}, occupied_by={occupied_by}, barcode={plate_barcode}",
    )
    return {"success": True, "resource": resource_name, "state": state}


def reset_resources() -> dict[str, Any]:
    """Reset all resources to empty (for recovery).

    Returns:
        Result dictionary with all resource states
    """
    if _RESOURCE_MANAGER is None:
        raise RuntimeError("Resource manager not initialised. Call connect first.")
    resources = _RESOURCE_MANAGER.reset_all()
    _LOG_MANAGER.info("All resources reset to empty")
    return {"success": True, "resources": resources}
