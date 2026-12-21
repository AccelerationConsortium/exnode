"""
Service Layer for Scila (Inheco Scila Incubator)
> ExNodeFactory

Composes primitives into unit operations. All device I/O is routed through
the executor thread via the @unit_operation decorator.
"""

from __future__ import annotations

import contextvars
import logging
import os
import socket
import threading
import time
import types
from concurrent import futures
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from execution_node.core.constants import (
    DB_STATUS_DISCONNECTED,
    DB_STATUS_ERROR,
    DB_STATUS_IDLE,
    DB_STATUS_OPERATIONAL,
    DB_STATUS_READY,
    ERR_NOT_CONNECTED,
    ERR_RESOURCE_MANAGER_NOT_INITIALIZED,
)
from execution_node.core.database import get_database_manager
from execution_node.core.executor import get_executor
from execution_node.core.log_manager import LogManager
from execution_node.core.mqtt_publisher import get_mqtt_sink
from execution_node.core.sensor_manager import SensorHooks, SensorManager, SensorSchedule
from execution_node.core.status_manager import StatusManager
from execution_node.core.task_manager import TaskManager
from execution_node.core.unit_operation import unit_operation

from .constants import (
    ATMOSPHERE_POLL_EVERY,
    AUTO_RECONNECT_ON_CONNECTION_LOSS,
    CLIMATE_CACHE_KEYS,
    CONNECTION_LOSS_THRESHOLD,
    DRAWER_COUNT,
    DRAWER_ID_TO_RESOURCE,
    DRIVER_DEFAULT_PROFILES,
    MQTT_PUBLISH_EVERY,
    RECONNECT_MAX_RETRIES,
    RECONNECT_RETRY_DELAY_S,
    SCILA_SETPOINT_RANGE,
    SENSOR_POLL_INTERVAL_S,
    SENSOR_SOURCE_NAME,
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_READY,
    TASK_TYPE_MAP,
    TIMEOUT_CLOSE_DRAWER,
    TIMEOUT_CLOSE_DRAWER_GUARD,
    TIMEOUT_DISCONNECT,
    TIMEOUT_EMERGENCY,
    TIMEOUT_INITIALIZE,
    TIMEOUT_INITIALIZE_GUARD,
    TIMEOUT_MAINTENANCE,
    TIMEOUT_MAINTENANCE_GUARD,
    TIMEOUT_OPEN_DRAWER,
    TIMEOUT_OPEN_DRAWER_GUARD,
    TIMEOUT_READ_ENVIRONMENT,
    TIMEOUT_READ_ENVIRONMENT_GUARD,
    TIMEOUT_SET_TEMPERATURE,
    TIMEOUT_SET_TEMPERATURE_GUARD,
    TIMEOUT_STOP_TEMPERATURE_CONTROL,
    TIMEOUT_STOP_TEMPERATURE_CONTROL_GUARD,
    SetpointRange,
)
from .drivers import (
    drivers_for_device_type,
    get_driver_class,
    list_drivers,
)
from .errors import DeviceConfigUnreadable, IncubatorOperationalError
from .resource_manager import IncubatorResourceManager
from .telemetry import build_climate_telemetry

if TYPE_CHECKING:
    from collections.abc import Callable

    from .primitives import IncubatorDriverBase

_log = logging.getLogger(__name__)

# =============================================================================
# Global State
# =============================================================================

_DRIVER: IncubatorDriverBase | None = None
_DRIVER_LOCK = threading.Lock()
_READY = threading.Event()
_CURRENT_DRIVER_TYPE: str | None = None
# device_id the driver connected with, so a watchdog reconnect can rebuild the
# same session.
_SESSION_DEVICE_ID: int | None = None

_TASK_MANAGER = TaskManager(device_category="incubator", source_name="incubator_service")
_LOG_MANAGER = LogManager(device_category="incubator", source_name="incubator_service")
_STATUS_MANAGER = StatusManager(device_category="incubator", source_name="incubator_service")

_RESOURCE_MANAGER: IncubatorResourceManager | None = None

# Sensor stream. The polling, the busy-vs-broken distinction and the failure
# counting now live in core.SensorManager; this module supplies the read, the
# extras and the recovery handler. See docs/SENSOR_PIPELINE.md.
_SENSOR_MANAGER: SensorManager | None = None
# Guards against stacking reconnect threads while one is already working.
_WATCHDOG_RECONNECTING = threading.Event()
_SENSOR_LOG_MANAGER = LogManager(device_category="incubator", source_name=SENSOR_SOURCE_NAME)

# Cached climate readings for poll-friendly endpoints (status / access_state).
# Live SiLA queries are serialized on the driver; hammering them from UI polls
# would starve unit operations such as set_temperature.
_CLIMATE_CACHE: dict[str, Any] = {}
_CLIMATE_CACHE_LOCK = threading.Lock()

# Door position read back from the device (SiLA GetDoorStatus on the PyLabRobot
# driver), keyed by drawer id. None means this session has not had a reading yet
# — distinct from "all closed", which is a dict of Falses. The UI poll reads
# this cache; it must not issue its own SiLA command.
_DOOR_POSITIONS: dict[int, bool] | None = None
_DOOR_POSITIONS_LOCK = threading.Lock()

# The task _run_tracked is running ``fn`` for, so a line an operation logs part
# way through lands under that task in the Tasks page's log view instead of
# only in the device's. A ContextVar, so a P0 call running on a request thread
# mid-operation sees its own task, not the running one's.
_CURRENT_TASK_ID: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "incubator_current_task_id", default=None
)


# =============================================================================
# Tracked Execution Helper
# =============================================================================


def _session_device_id() -> int | None:
    if _RESOURCE_MANAGER is None:
        return None
    return _RESOURCE_MANAGER._device_id


def _publish_open_drawer(drawer_id: int | None) -> None:
    """Publish open-drawer state to device_live_state (observability for peers)."""
    did = _session_device_id()
    if did is None:
        return
    db = get_database_manager(device_category="incubator")
    if db is not None and db.is_available:
        try:
            db.set_live_state({"open_drawer_id": drawer_id}, device_id=did)
        except Exception as exc:  # best-effort publish
            _log.debug("_publish_open_drawer failed: %s", exc)


def _push_db_status(status: str, device_id: int | None) -> None:
    did = device_id if device_id is not None else _session_device_id()
    if did is None:
        _STATUS_MANAGER.set(status)
    else:
        _STATUS_MANAGER.set(status, device_id=did)


def _mark_driver_error(message: str) -> None:
    if _DRIVER is None:
        return
    _DRIVER.state = STATE_ERROR
    _DRIVER.last_error = message


def _mark_driver_ready() -> None:
    if _DRIVER is None:
        return
    # E_STOP is a latch cleared only by release_e_stop — don't let a routine op
    # completion silently clear it back to READY.
    if _DRIVER.state == STATE_E_STOP:
        return
    _DRIVER.state = STATE_READY
    _DRIVER.last_error = None


def _reads_door_positions(driver: Any) -> bool:
    """True when ``driver.read_door_positions`` actually asks the device.

    The base method returns None. A MagicMock grows a fake method on access, so
    the check is "this is a real override", not "the attribute exists".
    """
    read = getattr(driver, "read_door_positions", None)
    func = getattr(read, "__func__", None)
    if not isinstance(func, types.FunctionType):
        return False
    from .primitives import IncubatorDriverBase

    return func is not IncubatorDriverBase.read_door_positions


def _door_positions_snapshot() -> dict[int, bool] | None:
    with _DOOR_POSITIONS_LOCK:
        return None if _DOOR_POSITIONS is None else dict(_DOOR_POSITIONS)


def _clear_door_positions() -> None:
    global _DOOR_POSITIONS
    with _DOOR_POSITIONS_LOCK:
        _DOOR_POSITIONS = None


def _live_door_positions() -> dict[int, bool] | None:
    """Device door map for a live session, or None when it would be a guess.

    A leftover map from a session that has already ended must not answer
    ``get_access_state``: that endpoint falls back to ``device_live_state``
    precisely so a drawer left open before this session is still visible.
    """
    driver = _DRIVER
    if driver is None or not _READY.is_set() or not _reads_door_positions(driver):
        return None
    return _door_positions_snapshot()


def _apply_door_positions(positions: dict[Any, Any]) -> None:
    """Store a device door reading and publish it when it changed.

    ``open_drawer_id`` stays a single id (the lowest open drawer) because
    ``device_live_state`` is single-open. The per-drawer map is what the
    controls page draws, so a second open door is still shown.
    """
    global _DOOR_POSITIONS
    normalized: dict[int, bool] = {}
    for did, raw in positions.items():
        # "Opened"/"Closed" is the SiLA string; anything else is already a flag.
        open_flag = raw.strip().lower() == "opened" if isinstance(raw, str) else bool(raw)
        normalized[int(did)] = open_flag
    if not normalized:
        return
    open_ids = [did for did, is_open in sorted(normalized.items()) if is_open]
    reported = open_ids[0] if open_ids else None
    with _DOOR_POSITIONS_LOCK:
        previous = None if _DOOR_POSITIONS is None else dict(_DOOR_POSITIONS)
        changed = previous != normalized
        _DOOR_POSITIONS = normalized
    if changed:
        _log.debug("[incubator] door positions %s (open=%s)", normalized, reported)
        _publish_open_drawer(reported)


def _driver_verifies_drawer_state() -> bool:
    """Whether the CONNECTED driver reads drawer state back from the device.

    Asks the driver what it can do rather than which one it is: the previous
    test here was ``_CURRENT_DRIVER_TYPE == "PLR_inheco"``, which a third
    verifying driver would have silently failed. (M-IN7)
    """
    return bool(getattr(_DRIVER, "VERIFIES_DRAWER_STATE", False))


def _drawer_already_open(drawer_id: int) -> bool:
    """True when the requested drawer is already open (best-effort per driver)."""
    if _DRIVER is None:
        return False
    tracked = getattr(_DRIVER, "_open_drawer_id", None)
    if tracked == drawer_id:
        return True
    # Only worth asking a driver that actually asks the device. On a driver that
    # tracks in memory, find_open_drawer returns the same value just read from
    # ``tracked``, so calling it would dress a guess up as a second opinion.
    if _driver_verifies_drawer_state():
        find_open = getattr(_DRIVER, "find_open_drawer", None)
        if callable(find_open):
            try:
                return find_open() == drawer_id
            except Exception:
                pass
    return False


def _current_open_drawer() -> int | None:
    """Best-effort id of the drawer currently open, for pre-close validation."""
    if _DRIVER is None:
        return None
    tracked = getattr(_DRIVER, "_open_drawer_id", None)
    if tracked is not None:
        return tracked
    find_open = getattr(_DRIVER, "find_open_drawer", None)
    if callable(find_open):
        try:
            return find_open()
        except Exception:
            return None
    return None


def _should_fault_driver_on_failure(task_type: str) -> bool:
    """Only connection/init failures fault the driver; drawer ops stay retryable."""
    return task_type == "initialize"


def _capability_error(task_type: str) -> str | None:
    """Message rejecting a Unit Operation the connected driver does not advertise.

    Makes ``supported_operations`` authoritative for EVERY caller -- REST, MCP,
    Prefect, UI -- not just the UI dropdown, so what the node claims it can do
    and what it will actually accept can never diverge. It matters here more
    for a driver whose machine lacks part of ``UNIT_OPERATIONS``.

    Only genuine UO names are gated. P0/recovery task types such as
    ``emergency_stop`` are not ``UNIT_OPERATIONS`` keys and pass through
    untouched -- an emergency stop must never be refused on a capability check.

    Returns ``None`` when the operation is allowed (including when no driver is
    connected: the operation impl raises its own "Not connected" error, which is
    the more useful message).
    """
    driver = _DRIVER
    if driver is None:
        return None

    from . import UNIT_OPERATIONS

    if task_type not in UNIT_OPERATIONS:
        return None
    getter = getattr(driver, "supported_operations", None)
    if not callable(getter):
        return None
    try:
        supported = getter()
    except Exception:  # a broken capability report must not block the operation
        return None
    if supported is None or task_type in supported:
        return None
    return (
        f"Operation '{task_type}' is not supported by the connected "
        f"'{_CURRENT_DRIVER_TYPE}' driver. Supported operations: "
        f"{', '.join(sorted(supported))}."
    )


def _drawer_list(ids: list[int]) -> str:
    if len(ids) == 1:
        return f"drawer {ids[0]}"
    return "drawers " + ", ".join(str(did) for did in ids)


def _format_close_drawer_message(
    drawer_id: int, closed_id: int | None, still_open: list[int] | None
) -> str:
    if closed_id is not None:
        message = f"Drawer {closed_id} closed"
    elif _driver_verifies_drawer_state():
        message = f"Drawer {drawer_id} was already closed"
    else:
        message = f"Close sent for drawer {drawer_id}"
    if still_open:
        message += f"; {_drawer_list(still_open)} still open"
    return message


def _known_open_drawers() -> list[int] | None:
    """Every drawer known to be open, lowest first, or None when it cannot be known.

    More than one drawer can be open: Maintenance opens all four, and the
    operator then closes them in any order. A driver that reads the doors back
    answers from the device, so each open drawer is listed rather than only the
    lowest. A driver that only remembers its own commands can name at most the
    drawer it opened, and None when it opened none (it cannot tell "all
    closed" from "opened by someone else").
    """
    if _DRIVER is None:
        return None
    if _driver_verifies_drawer_state() and _reads_door_positions(_DRIVER):
        positions = _read_door_map()
        if positions is None:
            return None
        return sorted(did for did, is_open in positions.items() if is_open)
    tracked = _current_open_drawer()
    return None if tracked is None else [tracked]


def _cache_door_map() -> dict[int, bool] | None:
    """Read the doors now and cache the reading, on a driver that verifies them.

    Called by open_drawer and close_drawer right after they move a drawer, so
    the cache holds what the device says now rather than the last sensor tick.
    """
    door_map = _read_door_map() if _driver_verifies_drawer_state() else None
    if door_map is not None:
        _apply_door_positions(door_map)
    return door_map


def _read_door_map() -> dict[int, bool] | None:
    """Door map read from the device now, or None when it cannot be read."""
    if _DRIVER is None or not _reads_door_positions(_DRIVER):
        return None
    try:
        positions = _DRIVER.read_door_positions()
    except Exception as exc:
        _log.warning("[incubator] door read for close_drawer failed: %s", exc)
        return None
    if positions is None:
        return None
    return {int(did): bool(is_open) for did, is_open in positions.items()}


def _reconcile_db_with_driver() -> None:
    """Clear stale DB error when the driver session is healthy."""
    if not is_ready() or _DRIVER is None or _DRIVER.state != STATE_READY:
        return
    did = _session_device_id()
    if did is None:
        return
    db = get_database_manager(device_category="incubator")
    if not db.is_available:
        return
    if db.get_device_status(device_id=did) == DB_STATUS_ERROR:
        _push_db_status(DB_STATUS_READY, did)


def _reject(
    task_id: Any, log_label: str, msg: str, log_device_id: int | None, *, fault: bool
) -> dict[str, Any]:
    """Mark a task failed, log + set DB status, and return the standard error dict.

    ``fault=True`` faults the driver (ERROR state); otherwise the failure is
    recoverable (IDLE state). Extracted from _run_tracked to cut its complexity.
    """
    _TASK_MANAGER.mark_failed(task_id, msg)
    if fault:
        _LOG_MANAGER.error(log_label, details=msg, task_id=task_id, device_id=log_device_id)
        _push_db_status(DB_STATUS_ERROR, log_device_id)
        _mark_driver_error(msg)
        return {"success": False, "message": msg, "error": msg}
    _LOG_MANAGER.warning(log_label, details=msg, task_id=task_id, device_id=log_device_id)
    _push_db_status(DB_STATUS_IDLE, log_device_id)
    return {"success": False, "message": msg, "error": msg, "recoverable": True}


def _push_success_status(task_type: str, log_device_id: int | None) -> None:
    """DB status transition after a successful op (by task type)."""
    if task_type in ("disconnect", "stop", "emergency_stop", "release_e_stop", "maintenance"):
        _push_db_status(DB_STATUS_DISCONNECTED, log_device_id)
    elif task_type == "initialize":
        _push_db_status(DB_STATUS_READY, log_device_id)
        _mark_driver_ready()
    else:
        _push_db_status(DB_STATUS_IDLE, log_device_id)
        _mark_driver_ready()


def _as_result_dict(result: Any) -> dict[str, Any]:
    return result if isinstance(result, dict) else {"success": True, "message": str(result)}


def _finalize(
    result: Any, task_id: Any, name: str, task_type: str, log_device_id: int | None
) -> dict[str, Any]:
    """Task/log/status bookkeeping after ``fn`` returns; returns the final dict.

    Extracted from _run_tracked to cut complexity — behavior is unchanged:
    success → complete + status push; a returned failure → recoverable (IDLE,
    result annotated) or driver fault (ERROR).
    """
    success = result.get("success", True) if isinstance(result, dict) else True
    if success:
        _TASK_MANAGER.mark_completed(task_id)
        _LOG_MANAGER.info(f"{name} completed", task_id=task_id, device_id=log_device_id)
        _push_success_status(task_type, log_device_id)
        return _as_result_dict(result)

    fail_msg = str(result)
    _TASK_MANAGER.mark_failed(task_id, fail_msg)
    if not _should_fault_driver_on_failure(task_type):
        _LOG_MANAGER.warning(
            f"{name} failed", details=fail_msg, task_id=task_id, device_id=log_device_id
        )
        _push_db_status(DB_STATUS_IDLE, log_device_id)
        if isinstance(result, dict):
            return {**result, "recoverable": True}
        return {"success": False, "message": fail_msg, "recoverable": True}
    _LOG_MANAGER.error(f"{name} failed", details=fail_msg, task_id=task_id, device_id=log_device_id)
    _push_db_status(DB_STATUS_ERROR, log_device_id)
    _mark_driver_error(fail_msg)
    return _as_result_dict(result)


def _run_tracked(
    *,
    name: str,
    task_type: str,
    parameters: dict[str, Any] | None,
    simulator: bool = False,
    session_device_id: int | None = None,
    fn: Callable[[], Any],
) -> dict[str, Any]:
    db_task_type = TASK_TYPE_MAP.get(task_type, "manual_command")
    log_device_id = session_device_id if session_device_id is not None else _session_device_id()

    _push_db_status(DB_STATUS_OPERATIONAL, log_device_id)

    task_id = _TASK_MANAGER.create_task(
        name=name,
        task_type=db_task_type,
        parameters=parameters or {},
        source="manual",
        device_id=log_device_id,
    )
    _TASK_MANAGER.mark_running(task_id)
    _LOG_MANAGER.info(
        f"{name} started",
        details=str(parameters or {}),
        task_id=task_id,
        device_id=log_device_id,
    )
    try:
        # Capability guard. Runs inside the try (unlike centrifuge, which raises
        # before the task row exists) so an unsupported operation flows through
        # the standard rejection path: the caller gets the structured
        # {"success": False, "recoverable": True} dict instead of an unhandled
        # 500 from the REST adapter, and the refusal is recorded in tasks/logs
        # rather than vanishing. Checked before the simulator branch -- there is
        # nothing honest to simulate for an operation the device cannot perform.
        capability_error = _capability_error(task_type)
        if capability_error is not None:
            raise IncubatorOperationalError(capability_error)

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
                device_id=log_device_id,
            )
        else:
            token = _CURRENT_TASK_ID.set(task_id)
            try:
                result = fn()
            finally:
                _CURRENT_TASK_ID.reset(token)
    except (IncubatorOperationalError, DeviceConfigUnreadable) as exc:
        # Both are user-correctable and neither is a driver fault: show the
        # reason and let them retry. A database that cannot be read belongs
        # here rather than in the catch-all, so connect says what went wrong
        # instead of returning a 500 with a stack trace.
        msg = str(exc) or type(exc).__name__
        return _reject(task_id, f"{name} rejected", msg, log_device_id, fault=False)
    except (TimeoutError, futures.TimeoutError) as exc:
        msg = f"Operation timed out: {exc}"
        return _reject(task_id, f"{name} timed out", msg, log_device_id, fault=False)
    except Exception as exc:
        msg = str(exc) or type(exc).__name__
        fault = _should_fault_driver_on_failure(task_type)
        return _reject(task_id, f"{name} failed", msg, log_device_id, fault=fault)

    return _finalize(result, task_id, name, task_type, log_device_id)


# =============================================================================
# DB helpers
# =============================================================================


def _guess_client_ip_on_scila_subnet(scila_ip: str) -> str | None:
    """Pick a local IPv4 on the same /24 as the Scila (avoids VPN/Tailscale for SiLA callbacks)."""
    parts = scila_ip.split(".")
    if len(parts) != 4:
        return None
    prefix = ".".join(parts[:3]) + "."
    candidates: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith(prefix) and not ip.startswith("127."):
                candidates.append(ip)
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect((scila_ip, 1))
            routed = probe.getsockname()[0]
            if (
                routed
                and routed.startswith(prefix)
                and not routed.startswith("127.")
                and routed not in candidates
            ):
                candidates.append(routed)
        finally:
            probe.close()
    except OSError:
        pass
    return candidates[0] if candidates else None


def _resolve_client_ip(
    device_config: dict[str, Any],
    scila_ip: str,
    *,
    explicit: str | None = None,
) -> str | None:
    """Host IP the Scila must reach for SiLA event callbacks (eventReceiverURI)."""
    for candidate in (
        explicit,
        device_config.get("client_ip"),
        device_config.get("scila_client_ip"),
        os.environ.get("SCILA_CLIENT_IP"),
        _guess_client_ip_on_scila_subnet(scila_ip),
    ):
        if candidate:
            return str(candidate).strip()
    return None


def _resolve_scila_ip(
    device_config: dict[str, Any],
    *,
    explicit: str | None = None,
) -> str:
    """Resolve Scila TCP address for the pylabrobot ``PLR_inheco`` driver."""
    for candidate in (
        explicit,
        device_config.get("scila_ip"),
        device_config.get("host"),
        device_config.get("ip"),
        os.environ.get("SCILA_IP"),
    ):
        if candidate:
            return str(candidate).strip()
    raise ValueError(
        "Scila IP is required for the PLR_inheco driver. Set devices.configuration.scila_ip "
        "(or host/ip), SCILA_IP in .env, or connect with a device_id whose configuration includes "
        "the IP."
    )


def _get_device_config(device_id: int) -> dict[str, Any]:
    """Read configuration JSONB for a device row — used to resolve default driver.

    Three outcomes, kept apart. The database cannot be asked, or the row is not
    there, or the row is there and configures nothing. Only the last is a fact
    about the device, so the first two raise instead of returning an empty
    configuration that reads exactly like "this device configures nothing".
    """
    db = get_database_manager()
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


def _get_device_type_name(device_id: int) -> str | None:
    """``device_types.name`` for a device row (e.g. 'Scila').

    Separate from :func:`_get_device_config` because the config JSONB names the
    default driver while the device TYPE decides which drivers are valid at all.
    Returns None when unknown, which callers treat as "do not restrict".
    """
    db = get_database_manager()
    if db is None or not db.is_available:
        return None
    try:
        with db.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT dt.name FROM devices d "
                    "JOIN device_types dt ON dt.id = d.device_type_id "
                    "WHERE d.id = :id"
                ),
                {"id": device_id},
            ).fetchone()
            if row and row[0]:
                return str(row[0])
    except Exception as exc:
        _log.debug("_get_device_type_name(%s) failed: %s", device_id, exc)
    return None


def available_drivers_for_device(device_id: int | None = None) -> list[str]:
    """Drivers an operator may choose for this device.

    Every registered driver when no device is given (nothing to scope by).
    """
    if device_id is None:
        return list_drivers()
    return drivers_for_device_type(_get_device_type_name(device_id))


def supported_operations_for_device(device_id: int | None = None) -> list[str] | None:
    """Unit Operations this DEVICE's machine has -- without connecting to it.

    ``get_status()`` can only answer for the driver currently connected, which
    leaves a client with nothing to build a page from before the operator presses
    Connect, so it would have to offer every operation, including ones the
    machine does not have.

    The answer needs no hardware and no session: every driver declares
    ``UNSUPPORTED_OPERATIONS`` on the class, and the device row already says which
    machine it is. Resolution follows the same order as connecting, so the preview
    cannot claim one thing and Connect do another:

      1. ``devices.configuration.driver``: the driver this deployment runs, the
         one an Auto connect would pick. Its class declares what it supports.
      2. nothing else. A row with no configured driver connects the mock, so
         nothing is known about the machine; the type is not used to guess.

    Returns ``None`` when nothing identifies the machine: no device, a row with
    no configured driver, a database that could not be read, or a configured
    driver that is not registered. ``None`` is UNKNOWN and must not be read
    as "supports nothing": callers should keep showing the full operation set, as
    they did before this existed, rather than hide controls from an operator whose
    hardware is simply not in the map.
    """
    from . import UNIT_OPERATIONS

    if device_id is None:
        return None

    try:
        configured = _get_device_config(device_id).get("driver")
    except DeviceConfigUnreadable as exc:
        # Drawing the panel must not depend on the database: report unknown, and
        # say why, so a database outage does not look like a row nobody filled in.
        _log.warning("[Incubator] capabilities for device %s: %s", device_id, exc)
        configured = None
    if not configured:
        # Connect would use the mock (see _resolve_driver_and_profile), so the
        # machine's capabilities are unknown. None, not a guess from the type.
        return None
    candidates: list[str] = [str(configured)]

    supported: set[str] | None = None
    for name in candidates:
        try:
            cls = get_driver_class(name)
        except ValueError:
            # A configured driver that is not registered (renamed, or an optional
            # extra that failed to import). Connecting will report that clearly;
            # here it just means this candidate says nothing.
            continue
        supported = (supported or set()) | set(cls.supported_operations())

    if supported is None:
        return None
    # Canonical UNIT_OPERATIONS order, so the payload reads the same as /status.
    return [op for op in UNIT_OPERATIONS if op in supported]


# =============================================================================
# Driver Management
# =============================================================================


def get_or_create_driver(
    driver_type: str = "mock",
    timeout_s: float = TIMEOUT_INITIALIZE,
) -> IncubatorDriverBase:
    global _DRIVER, _CURRENT_DRIVER_TYPE
    with _DRIVER_LOCK:
        if _DRIVER is None:
            cls = get_driver_class(driver_type)
            _DRIVER = cls(default_timeout_s=timeout_s)
            _CURRENT_DRIVER_TYPE = driver_type
        return _DRIVER


def get_driver() -> IncubatorDriverBase | None:
    return _DRIVER


def get_driver_type() -> str | None:
    """Which driver this session connected with, e.g. ``"PLR_inheco"``.

    Part of the interface ``api.py`` calls on whichever ExNode Type is live, so
    its absence here was not a missing convenience but a broken ``/status``: the
    call raised ``AttributeError``, the handler swallowed it, and every poll
    logged "Could not read incubator state" while reporting nothing about the
    node. Every other type defines it; this one did not.
    """
    return _CURRENT_DRIVER_TYPE


def is_ready() -> bool:
    return _READY.is_set()


def get_resource_manager() -> IncubatorResourceManager | None:
    return _RESOURCE_MANAGER


def get_ready_status() -> dict[str, Any]:
    _reconcile_db_with_driver()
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
        "driver_initialized": _DRIVER is not None,
        # Every registered driver, NOT scoped to a device: this payload is
        # per-session, and the UI's dropdown must reflect the device currently
        # selected on the page, which changes without reconnecting. The UI scopes
        # it via GET /incubator/drivers?device_id=... instead.
        "available_drivers": list_drivers(),
        "session_device_id": session_device_id,
    }


# =============================================================================
# Status (non-blocking, no decorator)
# =============================================================================


def _update_climate_cache(data: dict[str, Any] | None) -> None:
    """Merge environment/climate fields into the poll cache."""
    if not data:
        return
    with _CLIMATE_CACHE_LOCK:
        for key in CLIMATE_CACHE_KEYS:
            if key in data and data[key] is not None:
                _CLIMATE_CACHE[key] = data[key]


def _climate_snapshot() -> dict[str, Any]:
    with _CLIMATE_CACHE_LOCK:
        return dict(_CLIMATE_CACHE)


def _clear_climate_cache() -> None:
    with _CLIMATE_CACHE_LOCK:
        _CLIMATE_CACHE.clear()


def _refresh_climate_cache(timeout_s: float = TIMEOUT_READ_ENVIRONMENT) -> None:
    """Read environment on the executor and refresh the cache (best-effort)."""
    if _DRIVER is None or not is_ready():
        return
    driver = _DRIVER
    env = get_executor().call(
        lambda: driver.read_environment(timeout_s=timeout_s),
        timeout_s=TIMEOUT_READ_ENVIRONMENT_GUARD,
    )
    _update_climate_cache(env)


def get_status() -> dict[str, Any]:
    if _DRIVER is None:
        status = {
            "state": STATE_DISCONNECTED,
            "state_text": "DISCONNECTED",
            "profile": None,
            "last_error": None,
            "driver": None,
        }
    else:
        status = _DRIVER.get_status()
        status["driver"] = _CURRENT_DRIVER_TYPE
        # Set centrally rather than in each driver's get_status(): every driver
        # inherits the same base implementation, so there is nothing per-driver
        # to say here beyond its UNSUPPORTED_OPERATIONS declaration.
        status["supported_operations"] = _DRIVER.supported_operations()
        status.update(_climate_snapshot())
    return status


def get_access_state() -> dict[str, Any]:
    """Coarse, read-only state for simple operator panels.

    Reports connection readiness and which drawer (if any) is currently open.
    When the connected driver can read door position (PyLabRobot ``GetDoorStatus``),
    that cached reading wins over the last command we sent. Otherwise the value
    comes from device_live_state, published on every open/close. Hardware-free
    and safe to poll; the device itself is read on the sensor thread. Climate
    fields come from the same kind of cache.
    """
    did = _session_device_id()
    positions = _live_door_positions()
    door_positions_known = positions is not None
    open_drawer_id: int | None = None
    if door_positions_known:
        open_ids = [drawer_id for drawer_id, is_open in sorted(positions.items()) if is_open]
        open_drawer_id = open_ids[0] if open_ids else None
    # Skipped once a device reading is in hand: that reading is the answer.
    elif did is not None:
        db = get_database_manager(device_category="incubator")
        if db is not None and db.is_available:
            try:
                open_drawer_id = db.get_live_state(device_id=did).get("open_drawer_id")
            except Exception as exc:  # best-effort read
                _log.debug("get_access_state live-state read failed: %s", exc)

    # Per-drawer reservation/occupancy so the Controls UI can reflect a drawer's
    # standing reservation (otherwise re-opening with the toggle off would clear it).
    drawers: list[dict[str, Any]] = []
    if _RESOURCE_MANAGER is not None:
        states = _RESOURCE_MANAGER.get_all()
        for drawer_id, resource_name in sorted(DRAWER_ID_TO_RESOURCE.items()):
            st = states.get(resource_name, {})
            if positions is not None:
                door_open: bool | None = bool(positions.get(drawer_id, False))
            elif open_drawer_id is not None:
                door_open = open_drawer_id == drawer_id
            else:
                door_open = None
            drawers.append(
                {
                    "drawer_id": drawer_id,
                    "status": st.get("status"),
                    "reserved_plate_id": st.get("reserved_for"),
                    "occupied": bool(st.get("is_occupied")),
                    "plate_id": st.get("occupied_by"),
                    # None: nobody has read this door. False is a real "closed".
                    "door_open": door_open,
                }
            )

    return {
        "connected": is_ready(),
        "open_drawer_id": open_drawer_id,
        "door_positions_known": door_positions_known,
        "drawer_count": DRAWER_COUNT,
        "drawers": drawers,
        # How much open_drawer_id is worth: read back from the device, or only
        # what this session last commanded. (M-IN7)
        "drawer_state_verified": _driver_verifies_drawer_state(),
        **_climate_snapshot(),
    }


# =============================================================================
# P1 Unit Operations
# =============================================================================


def _resolve_driver_and_profile(
    driver: str | None, profile: str, device_id: int | None, device_config: dict[str, Any]
) -> tuple[str, str]:
    """Resolve the driver name (explicit → device config → mock, warned) and profile.

    An explicit driver is validated against the device's type rather than
    trusted: a driver not declared for that machine would drive it with another
    machine's expectations. Hiding the option in the UI is not enough -- the API
    is reachable directly, and this is the layer that must refuse.
    """
    resolved_driver = driver
    if not resolved_driver and device_id is not None:
        resolved_driver = device_config.get("driver")
    if not resolved_driver:
        # No driver named by the request or the device row. Never guess one from
        # the device type: the choice would be the code's, not the deployment's,
        # and a row missing its driver would go unnoticed. Fall back to the mock,
        # loudly, the way every ExNode Type does.
        _log.warning(
            "[Incubator] Device %s has no configuration.driver and none was requested; "
            "falling back to 'mock'. Real hardware will NOT be driven. Set "
            "configuration -> 'driver' on the device row.",
            device_id,
        )
    resolved_driver = resolved_driver or "mock"
    if driver and device_id is not None:
        allowed = drivers_for_device_type(_get_device_type_name(device_id))
        if allowed and resolved_driver not in allowed:
            raise IncubatorOperationalError(
                f"Driver '{resolved_driver}' is not valid for device {device_id} "
                f"({_get_device_type_name(device_id) or 'unknown type'}). "
                f"Valid drivers: {', '.join(allowed)}."
            )
    resolved_profile = profile
    if resolved_profile == "default":
        resolved_profile = DRIVER_DEFAULT_PROFILES.get(resolved_driver, resolved_profile)
    return resolved_driver, resolved_profile


def _build_incubator_driver_kwargs(
    resolved_driver: str, device_config: dict[str, Any], timeout_s: float
) -> dict[str, Any]:
    """Driver constructor kwargs; the Scila driver also needs its TCP addresses."""
    drv_kwargs: dict[str, Any] = {"default_timeout_s": timeout_s}
    if resolved_driver == "PLR_inheco":
        scila_ip = _resolve_scila_ip(device_config)
        drv_kwargs["scila_ip"] = scila_ip
        client_ip = _resolve_client_ip(device_config, scila_ip)
        if client_ip:
            drv_kwargs["client_ip"] = client_ip
    return drv_kwargs


@unit_operation(timeout_s=TIMEOUT_INITIALIZE_GUARD)
def initialize(
    driver: str | None = None,
    profile: str = "default",
    timeout_s: float = TIMEOUT_INITIALIZE,
    device_id: int | None = None,
    simulator: bool = False,
) -> dict[str, Any]:
    """Initialize and connect to the Scila incubator."""

    def _op() -> dict[str, Any]:
        global _DRIVER, _CURRENT_DRIVER_TYPE, _RESOURCE_MANAGER, _SESSION_DEVICE_ID

        if _DRIVER is not None:
            _stop_sensor_stream()
            try:
                _DRIVER.disconnect()
            except Exception as exc:
                _log.warning("Disconnect before re-initialize: %s", exc)
            _DRIVER = None
            _READY.clear()
            _RESOURCE_MANAGER = None

        device_config: dict[str, Any] = (
            _get_device_config(device_id) if device_id is not None else {}
        )
        resolved_driver, resolved_profile = _resolve_driver_and_profile(
            driver, profile, device_id, device_config
        )
        # An "Auto" connect sends no driver, so the task row's `parameters`
        # records driver=None. Accurate, but it reads as "connected to nothing"
        # when the log trail is reviewed later, so record what None resolved to
        # and where it came from.
        if driver is None:
            _log.info(
                "[Incubator] Auto-connect resolved driver=%s (from device_id=%s configuration)",
                resolved_driver,
                device_id,
            )

        cls = get_driver_class(resolved_driver)
        drv = cls(**_build_incubator_driver_kwargs(resolved_driver, device_config, timeout_s))
        drv.initialize(profile=resolved_profile, timeout_s=timeout_s)

        _DRIVER = drv
        _CURRENT_DRIVER_TYPE = resolved_driver
        _SESSION_DEVICE_ID = device_id
        _READY.set()
        _mark_driver_ready()

        # Resource manager is DB-backed; instantiate only now that device_id is known.
        _RESOURCE_MANAGER = IncubatorResourceManager(device_id=device_id)

        # Seed the climate cache (reentrant executor.call runs inline here).
        try:
            _refresh_climate_cache(timeout_s=timeout_s)
        except Exception as exc:
            _log.debug("initialize: initial climate read failed: %s", exc)

        # Same idea for the doors: the first controls-page paint should show
        # what GetDoorStatus says, not whatever the previous session commanded.
        _clear_door_positions()
        try:
            _refresh_door_positions(timeout_s=timeout_s)
        except Exception as exc:
            _log.debug("initialize: initial door-position read failed: %s", exc)

        # Background climate polling for every connected driver (including the mock).
        _start_sensor_stream()

        return {
            "success": True,
            "message": f"Connected ({resolved_driver}, profile={resolved_profile})",
            "driver": resolved_driver,
            "profile": resolved_profile,
            "device_id": device_id,
            # What was actually asked for, kept alongside what it resolved to.
            # The task row's `parameters` records the REQUEST, which is None on
            # an "Auto" connect -- accurate but useless when reading back which
            # driver drove the machine, so the resolution is reported here.
            "requested_driver": driver,
        }

    return _run_tracked(
        name="incubator.initialize",
        task_type="initialize",
        parameters={
            "driver": driver,
            "profile": profile,
            "timeout_s": timeout_s,
            "device_id": device_id,
        },
        simulator=simulator,
        session_device_id=device_id,
        fn=_op,
    )


def _end_session() -> None:
    """Drop the live session: stream, open-drawer and climate caches, driver."""
    _stop_sensor_stream()
    _publish_open_drawer(None)
    _clear_climate_cache()
    _clear_door_positions()
    if _DRIVER is not None:
        _DRIVER.disconnect()
    _READY.clear()


@unit_operation(timeout_s=TIMEOUT_DISCONNECT)
def disconnect(simulator: bool = False) -> dict[str, Any]:
    """Disconnect from the incubator."""

    def _op() -> dict[str, Any]:
        _end_session()
        return {"success": True, "message": "Disconnected"}

    return _run_tracked(
        name="incubator.disconnect",
        task_type="disconnect",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


def _setpoint_range() -> SetpointRange:
    """The range the CONNECTED machine can hold.

    Falls back to the Scila's when nothing is connected: with no driver there is
    no device-specific answer, and the impl raises "Not connected" moments later
    anyway, so the conservative range is the right placeholder.
    """
    allowed = getattr(_DRIVER, "SETPOINT_RANGE_C", None)
    # Type-checked, not merely present. ``getattr`` with a default does not help
    # here: any object that is not a SetpointRange still answers ``.contains()``
    # -- a MagicMock returns a truthy mock -- and a truthy answer means EVERY
    # setpoint passes, silently reopening the M-IN1 hole this check exists to
    # close. A driver declaring something else falls back to the conservative
    # range instead of to no bound at all.
    if isinstance(allowed, SetpointRange):
        return allowed
    return SCILA_SETPOINT_RANGE


def _validate_setpoint(celsius: float) -> None:
    """Reject a setpoint the connected machine cannot hold (M-IN1).

    Per-driver, not per-type: a Scila holds 20-45 C because it heats only, and
    a driver for a machine with different physics declares its own range, so a
    setpoint is never judged against, or refused citing, another device.

    Raises:
        ValueError: outside the connected driver's ``SETPOINT_RANGE_C``.
    """
    allowed = _setpoint_range()
    if allowed.contains(celsius):
        return
    driver = (
        f" for the connected '{_CURRENT_DRIVER_TYPE}' incubator" if _CURRENT_DRIVER_TYPE else ""
    )
    reason = f" {allowed.reason}" if allowed.reason else ""
    raise ValueError(
        f"Temperature setpoint {celsius} C is outside the safe range "
        f"{allowed.min_c}-{allowed.max_c} C{driver}.{reason}"
    )


def set_temperature(
    celsius: float,
    timeout_s: float = TIMEOUT_SET_TEMPERATURE,
    simulator: bool = False,
) -> dict[str, Any]:
    """Set incubator temperature setpoint.

    Bounds are enforced HERE rather than only on the REST model, because
    ``adapters/mcp.py`` calls this function directly and never constructs
    ``SetTemperatureRequest`` -- so the Pydantic bound was unreachable for MCP
    callers (M-IN1). Rejects instead of clamping: see ``constants.MIN_SETPOINT_C``.

    Undecorated on purpose, delegating to the ``@unit_operation`` below (the
    ``stop`` / ``_stop_impl`` split the centrifuge already uses). Checking the
    argument is pure computation, so it must not be queued behind hardware: on
    the executor a bad setpoint would wait out the guard timeout and come back
    as TimeoutError instead of a straight ValueError, and would sit behind an
    incubation that has hours left to run.
    """
    _validate_setpoint(celsius)
    return _set_temperature_uo(celsius=celsius, timeout_s=timeout_s, simulator=simulator)


@unit_operation(timeout_s=TIMEOUT_SET_TEMPERATURE_GUARD)
def _set_temperature_uo(
    celsius: float,
    timeout_s: float = TIMEOUT_SET_TEMPERATURE,
    simulator: bool = False,
) -> dict[str, Any]:
    """Apply an already-validated setpoint on the executor thread."""

    def _op() -> dict[str, Any]:
        if _DRIVER is None:
            raise RuntimeError(ERR_NOT_CONNECTED)
        _DRIVER.set_temperature(celsius=celsius, timeout_s=timeout_s)
        env = _DRIVER.read_environment(timeout_s=timeout_s)
        _update_climate_cache(env)
        return {
            "success": True,
            "message": f"Temperature setpoint: {celsius} C",
            "celsius": celsius,
            **env,
        }

    return _run_tracked(
        name="incubator.set_temperature",
        task_type="set_temperature",
        parameters={"celsius": celsius, "timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_STOP_TEMPERATURE_CONTROL_GUARD)
def stop_temperature_control(
    timeout_s: float = TIMEOUT_STOP_TEMPERATURE_CONTROL,
    simulator: bool = False,
) -> dict[str, Any]:
    """Disable incubator heating/cooling while keeping the connection."""

    def _op() -> dict[str, Any]:
        if _DRIVER is None:
            raise RuntimeError(ERR_NOT_CONNECTED)
        _DRIVER.stop_temperature_control(timeout_s=timeout_s)
        env = _DRIVER.read_environment(timeout_s=timeout_s)
        _update_climate_cache(env)
        return {
            "success": True,
            "message": "Temperature control disabled",
            **env,
        }

    return _run_tracked(
        name="incubator.stop_temperature_control",
        task_type="stop_temperature_control",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_MAINTENANCE_GUARD)
def maintenance(
    timeout_s: float = TIMEOUT_MAINTENANCE,
    simulator: bool = False,
) -> dict[str, Any]:
    """Open every drawer, then power the Scila off, ending the session whatever the outcome.

    The session is ended even when the command fails or times out: the device
    may already be opening drawers or powering off, and a session left looking
    connected to a machine that is off is worse than one that has to reconnect.
    Plate and reservation records are untouched; opening a drawer moves no plate.
    """

    def _op() -> dict[str, Any]:
        if _DRIVER is None:
            raise RuntimeError(ERR_NOT_CONNECTED)
        try:
            _DRIVER.maintenance(timeout_s=timeout_s)
        except Exception as exc:
            _end_session()
            raise IncubatorOperationalError(
                f"Maintenance was not confirmed by the Scila ({exc}). It may already be "
                "opening drawers or powering off: check the device in person, then power "
                "it on and reconnect."
            ) from exc
        _end_session()
        return {
            "success": True,
            "message": "Maintenance sent: all drawers open and the Scila is powering off. "
            "Power it on and reconnect to continue.",
        }

    return _run_tracked(
        name="incubator.maintenance",
        task_type="maintenance",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_OPEN_DRAWER_GUARD)
def open_drawer(
    drawer_id: int,
    timeout_s: float = TIMEOUT_OPEN_DRAWER,
    reserved: bool = False,
    plate_id: int | None = None,
    simulator: bool = False,
) -> dict[str, Any]:
    """Open a drawer by 1-based id.

    ``reserved=True`` reserves the drawer for ``plate_id`` (status → Reserved);
    ``reserved=False`` clears any reservation (occupancy is left untouched).
    """

    def _op() -> dict[str, Any]:
        if _DRIVER is None:
            raise RuntimeError(ERR_NOT_CONNECTED)
        # Single-open invariant: the Scila can have only one drawer open at a
        # time, so refuse opening a *different* drawer while one is already open.
        # Checked before any reservation side effect and authoritative for all
        # clients (API/Prefect/UI); the driver keeps its own rejection as a
        # backstop. (A None probe means "unknown" — defer to the driver.)
        open_now = _current_open_drawer()
        if open_now is not None and open_now != drawer_id:
            raise IncubatorOperationalError(
                f"Drawer {open_now} is already open; close it before opening drawer {drawer_id}."
            )
        if open_now is None and not _driver_verifies_drawer_state():
            # "Nothing open" here is session memory, not an answer from the
            # Scila. A drawer left open by a previous process or opened through
            # the vendor UI reads as None, so the single-open invariant above
            # cannot see it and this open may command a second drawer. Say so
            # once per open instead of leaving it to a comment nobody reads at
            # 2am. (M-IN7)
            _log.warning(
                "Opening drawer %s on a driver that does not read drawer state back "
                "(%s): the single-open check is based on this session's memory only. "
                "A drawer already open from a previous process will not be detected.",
                drawer_id,
                _CURRENT_DRIVER_TYPE,
            )
        # Validate + apply the reservation first, so it takes effect regardless
        # of whether the drawer is already physically open. The prior value is
        # kept so a failed open can put it back: committing before the hardware
        # moves is deliberate (the already-open branch below depends on it), but
        # leaving the commit standing after the drawer never opened would record
        # a reservation for a drawer in a state nobody asked for. (M-IN3)
        prior_reservation: Any | None = None
        reservation_committed = False
        if _RESOURCE_MANAGER is not None:
            _RESOURCE_MANAGER.validate_open_drawer(drawer_id, reserved, plate_id)
            prior_reservation = _RESOURCE_MANAGER.reservation_of_drawer(drawer_id)
            _RESOURCE_MANAGER.apply_open_drawer(drawer_id, reserved, plate_id)
            reservation_committed = True
        if _drawer_already_open(drawer_id):
            _publish_open_drawer(drawer_id)
            return {
                "success": True,
                "message": f"Drawer {drawer_id} is already open",
                "drawer_id": drawer_id,
                "already_open": True,
                "reserved_for": plate_id if reserved else None,
            }
        try:
            _DRIVER.open_drawer(drawer_id=drawer_id, timeout_s=timeout_s)
        except BaseException:
            # The drawer did not open. Roll the reservation back rather than
            # leave committed state describing a drawer that never moved. The
            # rollback is best-effort: the open's own failure is the one worth
            # raising, and masking it with a rollback error would hide what
            # actually went wrong on the hardware. (M-IN3)
            if reservation_committed:
                try:
                    _RESOURCE_MANAGER.restore_drawer_reservation(drawer_id, prior_reservation)
                except Exception:  # pragma: no cover - defensive
                    _log.exception(
                        "open_drawer(%s) failed AND its reservation rollback failed; "
                        "drawer %s may be recorded as reserved for %r while shut",
                        drawer_id,
                        drawer_id,
                        plate_id if reserved else None,
                    )
            raise
        # Show the open drawer at once, not after the next sensor tick.
        _cache_door_map()
        _publish_open_drawer(drawer_id)
        return {
            "success": True,
            "message": f"Drawer {drawer_id} opened",
            "drawer_id": drawer_id,
            "reserved_for": plate_id if reserved else None,
        }

    return _run_tracked(
        name="incubator.open_drawer",
        task_type="open_drawer",
        parameters={
            "drawer_id": drawer_id,
            "timeout_s": timeout_s,
            "reserved": reserved,
            "plate_id": plate_id,
            "simulator": simulator,
        },
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_CLOSE_DRAWER_GUARD)
def close_drawer(
    drawer_id: int,
    timeout_s: float = TIMEOUT_CLOSE_DRAWER,
    plate_id: int | None = None,
    simulator: bool = False,
) -> dict[str, Any]:
    """Close drawer ``drawer_id`` by 1-based id.

    The caller names the drawer it means to close. Any open drawer may be
    closed, including one of several left open by Maintenance. If the named
    drawer is known to be shut while others are open, the close is refused
    before anything moves: recording a plate against a drawer nobody loaded is
    the mistake this guards.

    ``plate_id`` declares the drawer's contents after closing:
      * a plate id → the drawer is marked occupied by that plate (load) — allowed
        only if the drawer isn't already occupied by a different plate (unload
        first to swap) and doesn't conflict with a reservation (Req 6);
      * ``None`` → the drawer is empty: unload it if it was occupied, else leave
        it empty.
    """

    def _op() -> dict[str, Any]:
        if _DRIVER is None:
            raise RuntimeError(ERR_NOT_CONNECTED)
        # Validate the load against the drawer that's open BEFORE committing the
        # close, so a wrong/reserved-mismatch plate is rejected up front.
        open_ids = _known_open_drawers()
        if open_ids and drawer_id not in open_ids:
            raise IncubatorOperationalError(
                f"Drawer {drawer_id} is not open; {_drawer_list(open_ids)} "
                f"{'is' if len(open_ids) == 1 else 'are'} open."
            )
        # The drawer the load is validated against: the named one, once it is
        # known to be open. Unknown stays None so a plate load fails closed.
        open_id = drawer_id if open_ids else None
        if _RESOURCE_MANAGER is not None:
            _RESOURCE_MANAGER.validate_close_drawer(open_id, plate_id)
        closed_id = _DRIVER.close_drawer(drawer_id=drawer_id, timeout_s=timeout_s)
        if _RESOURCE_MANAGER is not None and closed_id is not None:
            # Only commit occupancy to the drawer we actually validated. If the
            # driver closed a different drawer than the one probed/validated,
            # committing plate_id there would record unvalidated occupancy — fail
            # instead (the physical close already happened; occupancy is left
            # untouched for the operator to reconcile).
            if plate_id is not None and closed_id != open_id:
                raise IncubatorOperationalError(
                    f"Closed drawer {closed_id} differs from the validated open "
                    f"drawer {open_id}; not committing plate_id={plate_id} occupancy."
                )
            _RESOURCE_MANAGER.apply_close_drawer(closed_id, plate_id)
        # Publish what is still open, not "all closed": with several drawers
        # open, observers must keep seeing one until the last is shut.
        still_open: list[int] | None = None
        door_map = _cache_door_map()
        if door_map is not None:
            still_open = sorted(did for did, is_open in door_map.items() if is_open)
        _publish_open_drawer(still_open[0] if still_open else None)
        return {
            "success": True,
            "message": _format_close_drawer_message(drawer_id, closed_id, still_open),
            "drawer_id": drawer_id,
            "closed_drawer_id": closed_id,
            "still_open_drawer_ids": still_open or [],
            "loaded_plate_id": plate_id,
        }

    return _run_tracked(
        name="incubator.close_drawer",
        task_type="close_drawer",
        parameters={
            "drawer_id": drawer_id,
            "timeout_s": timeout_s,
            "plate_id": plate_id,
            "simulator": simulator,
        },
        simulator=simulator,
        fn=_op,
    )


@unit_operation(timeout_s=TIMEOUT_READ_ENVIRONMENT_GUARD)
def read_environment(
    timeout_s: float = TIMEOUT_READ_ENVIRONMENT,
    simulator: bool = False,
) -> dict[str, Any]:
    """Read current environmental readings (on-demand P1 call)."""

    def _op() -> dict[str, Any]:
        if _DRIVER is None:
            raise RuntimeError(ERR_NOT_CONNECTED)
        env = _DRIVER.read_environment(timeout_s=timeout_s)
        _update_climate_cache(env)
        return {
            "success": True,
            "message": "Environment read",
            **env,
        }

    return _run_tracked(
        name="incubator.read_environment",
        task_type="read_environment",
        parameters={"timeout_s": timeout_s, "simulator": simulator},
        simulator=simulator,
        fn=_op,
    )


# =============================================================================
# P0 Emergency (no decorator — bypasses executor queue)
# =============================================================================


def stop(simulator: bool = False) -> dict[str, Any]:
    """Emergency stop (P0 — bypasses executor queue)."""
    return _run_tracked(
        name="incubator.stop",
        task_type="emergency_stop",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=lambda: _stop_impl(),
    )


def _stop_impl() -> dict[str, Any]:
    driver = get_driver()
    if driver is not None:
        driver.emergency_stop()
    _READY.clear()
    _stop_sensor_stream()
    _TASK_MANAGER.fail_running_tasks("Interrupted by emergency stop")
    return {"success": True, "message": "Emergency stop executed"}


# =============================================================================
# Error recovery
# =============================================================================


@unit_operation(timeout_s=TIMEOUT_EMERGENCY)
def abort() -> dict[str, Any]:
    if _DRIVER is None:
        return {"success": True, "message": "No driver to abort"}
    if hasattr(_DRIVER, "abort"):
        _DRIVER.abort()
    # The driver is now IDLE, so readiness is lost (STATE_MODEL.md: READY -> IDLE,
    # "preconditions lost"). Clearing the latch keeps /status honest -- leaving it
    # set advertised ready/connected while every UO was refused with "not ready".
    # Recovery is unchanged and stays explicit: abort -> initialize -> READY.
    _READY.clear()
    return {"success": True, "message": "Aborted; re-initialize before running operations"}


@unit_operation(timeout_s=TIMEOUT_EMERGENCY)
def acknowledge_error() -> dict[str, Any]:
    if _DRIVER is None:
        return {"success": True, "message": "No driver"}
    if hasattr(_DRIVER, "abort"):
        _DRIVER.abort()
    # Same as abort(): ERROR -> IDLE on acknowledgement, never straight to READY.
    _READY.clear()
    return {
        "success": True,
        "message": "Error acknowledged; re-initialize before running operations",
    }


def _release_e_stop_impl() -> dict[str, Any]:
    """After P0 stop: tear down driver and sensor stream so initialize can run cleanly."""
    global _DRIVER, _CURRENT_DRIVER_TYPE, _RESOURCE_MANAGER

    _stop_sensor_stream()
    driver = get_driver()
    if driver is not None:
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

    with _DRIVER_LOCK:
        _DRIVER = None
        _CURRENT_DRIVER_TYPE = None

    _RESOURCE_MANAGER = None
    _READY.clear()
    return {
        "success": True,
        "message": (
            "E-stop / emergency latch cleared and driver session dropped. "
            "Use Connect again or switch driver."
        ),
    }


@unit_operation(timeout_s=TIMEOUT_EMERGENCY)
def release_e_stop(simulator: bool = False) -> dict[str, Any]:
    return _run_tracked(
        name="incubator.release_e_stop",
        task_type="release_e_stop",
        parameters={"simulator": simulator},
        simulator=simulator,
        fn=_release_e_stop_impl,
    )


# =============================================================================
# Resource Management Operations
# =============================================================================


def get_resources() -> dict[str, Any]:
    if _RESOURCE_MANAGER is None:
        return {"success": False, "message": ERR_RESOURCE_MANAGER_NOT_INITIALIZED}
    return {"success": True, "resources": _RESOURCE_MANAGER.get_all()}


def occupy_resource(resource_name: str, occupied_by: str | None = None) -> dict[str, Any]:
    if _RESOURCE_MANAGER is None:
        return {"success": False, "message": ERR_RESOURCE_MANAGER_NOT_INITIALIZED}
    _RESOURCE_MANAGER.occupy(resource_name, occupied_by=occupied_by)
    return {"success": True, "message": f"{resource_name} occupied"}


def release_resource(resource_name: str) -> dict[str, Any]:
    if _RESOURCE_MANAGER is None:
        return {"success": False, "message": ERR_RESOURCE_MANAGER_NOT_INITIALIZED}
    _RESOURCE_MANAGER.release(resource_name)
    return {"success": True, "message": f"{resource_name} released"}


def force_set_resource(
    resource_name: str,
    is_occupied: bool,
    occupied_by: int | str | None = None,
    plate_barcode: str | None = None,
) -> dict[str, Any]:
    if _RESOURCE_MANAGER is None:
        return {"success": False, "message": ERR_RESOURCE_MANAGER_NOT_INITIALIZED}
    try:
        persisted = _RESOURCE_MANAGER.force_set(
            resource_name,
            is_occupied=is_occupied,
            occupied_by=occupied_by,
            plate_barcode=plate_barcode,
        )
    except ValueError:
        # An operator naming a resource this incubator does not have. That is a
        # client error; reported the way every other refusal here is (success
        # False and a message) rather than reaching FastAPI as a 500.
        known = sorted(_RESOURCE_MANAGER.get_all())
        preview = ", ".join(known[:6])
        more = f" (+{len(known) - 6} more)" if len(known) > 6 else ""
        return {
            "success": False,
            "message": (
                f"This incubator has no resource named {resource_name!r}. "
                f"Known resources: {preview}{more}."
            ),
        }
    if not persisted:
        return {
            "success": False,
            "message": (
                f"{resource_name} was set in this session but NOT saved to the database: "
                "no storage_locations row matches both its name and its location_number. "
                "Until the row is corrected the Resources page will keep showing the old "
                "status."
            ),
        }
    return {"success": True, "message": f"{resource_name} force-set"}


def reset_resources() -> dict[str, Any]:
    if _RESOURCE_MANAGER is None:
        return {"success": False, "message": ERR_RESOURCE_MANAGER_NOT_INITIALIZED}
    _RESOURCE_MANAGER.reset()
    return {"success": True, "message": "Resources reset"}


# =============================================================================
# P3 Sensor Stream
#
# Polls read_environment() every SENSOR_POLL_INTERVAL_S via the executor.
# Non-blocking w.r.t. higher-priority work: executor calls use a short
# timeout and failures are swallowed so a busy executor never stalls the
# loop or accumulates pending reads.
# =============================================================================


def _sensor_schedule() -> SensorSchedule:
    """Cadences for the climate stream.

    ``publish_every`` turns the poll interval into the publish interval, so
    telemetry goes out on its own schedule without a second thread -- the
    "separate poll and publish schedules" the incubator has always been
    described as having but could not previously express.
    """
    return SensorSchedule(
        poll_interval_s=SENSOR_POLL_INTERVAL_S,
        read_timeout_s=TIMEOUT_READ_ENVIRONMENT,
        failure_threshold=CONNECTION_LOSS_THRESHOLD,
        publish_every=MQTT_PUBLISH_EVERY,
    )


def _sensor_gate() -> bool:
    """Only poll a live, READY session.

    The stream outlives individual sessions: a watchdog reconnect clears
    ``_READY`` and then runs ``initialize`` repeatedly, tearing the driver down
    and building a new one. Polling through that would send sensor reads over a
    connection that is being closed and reopened -- and every one of those reads
    would fail, so the failure count would keep declaring the connection lost
    while the reconnect was still working on it.
    """
    return _DRIVER is not None and _READY.is_set()


def _read_environment_for_sensor() -> dict[str, Any]:
    """The sensor stream's read. Runs ON the executor.

    The driver can still go away between the gate and here -- disconnect runs on
    another thread -- so this re-checks rather than trusting the gate.
    """
    driver = _DRIVER
    if driver is None:
        raise RuntimeError(ERR_NOT_CONNECTED)
    return driver.read_environment()


def _on_sensor_reading(reading: dict[str, Any], tick: int) -> None:
    """Cache the reading, then run the slower secondary poll when it is due.

    Door position rides this same tick as temperature. It changes while an
    operator is watching the panel, unlike the gas subsystem, so it does not
    wait for the atmosphere cadence.
    """
    _update_climate_cache(reading)
    if _DRIVER is not None:
        _poll_door_positions(get_executor(), _DRIVER)
    if tick % ATMOSPHERE_POLL_EVERY == 0 and _DRIVER is not None:
        _poll_atmosphere(get_executor(), _DRIVER)


def _refresh_door_positions(timeout_s: float = TIMEOUT_READ_ENVIRONMENT) -> None:
    """Read door position on the executor and cache it. No-op if unsupported."""
    if _DRIVER is None or not is_ready() or not _reads_door_positions(_DRIVER):
        return
    driver = _DRIVER
    positions = get_executor().call(
        lambda: driver.read_door_positions(timeout_s=timeout_s),
        timeout_s=TIMEOUT_READ_ENVIRONMENT_GUARD,
    )
    if isinstance(positions, dict) and positions:
        _apply_door_positions(positions)


def _poll_door_positions(executor: Any, driver: Any) -> None:
    """Read ``GetDoorStatus`` and cache it. A miss must not stall the sensor loop.

    Drivers that cannot read the door (they only remember the last command)
    are not asked, so a poll never publishes a guess as a device reading.
    """
    if not _reads_door_positions(driver):
        return

    def _read_and_cache(drv: Any = driver) -> None:
        # Cached in the same executor job that read it. Cached after the job
        # returns, a reading taken just before an open_drawer could land after
        # it and show the drawer closed until the next tick.
        positions = drv.read_door_positions()
        if isinstance(positions, dict) and positions:
            _apply_door_positions(positions)

    try:
        executor.call(_read_and_cache, timeout_s=TIMEOUT_READ_ENVIRONMENT)
    except Exception as exc:
        _SENSOR_LOG_MANAGER.warning(
            "incubator.sensor.door_positions failed",
            details=str(exc),
        )


def _device_name() -> str | None:
    """The device row's name -- the telemetry ``client_id``."""
    did = _session_device_id()
    if did is None:
        return None
    return _device_field(did, "name")


def _device_location() -> str | None:
    """The device row's location, for the telemetry ``location`` field."""
    did = _session_device_id()
    if did is None:
        return None
    return _device_field(did, "location")


def _device_field(device_id: int, column: str) -> str | None:
    """Read one whitelisted column from the device row (best-effort).

    ``column`` is checked against a fixed set rather than interpolated blindly:
    this builds SQL by concatenation, so accepting a caller-supplied name would
    be an injection point even with only internal callers today.
    """
    if column not in ("name", "location"):
        raise ValueError(f"Unsupported device column: {column}")
    db = get_database_manager(device_category="incubator")
    if db is None or not db.is_available:
        return None
    try:
        with db.engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT {column} FROM devices WHERE id = :id"),  # noqa: S608 — whitelisted
                {"id": device_id},
            ).fetchone()
    except Exception as exc:
        _log.debug("Could not read devices.%s for %s: %s", column, device_id, exc)
        return None
    return str(row[0]) if row and row[0] else None


def _drawer_occupancy_snapshot() -> dict[str, str] | None:
    """Per-resource occupancy for the telemetry message.

    Read from the Resource Manager's IN-MEMORY state, never from the device.
    Building a telemetry message must not become a hardware round trip: this runs
    on the sensor thread, and a device read here would contend with the very unit
    operations the sensor stream is required never to disturb.
    """
    manager = _RESOURCE_MANAGER
    if manager is None:
        return None
    try:
        return {name: str(info["status"]) for name, info in manager.get_all().items()}
    except Exception as exc:  # telemetry is best-effort; never break the stream
        _log.debug("Could not read resource occupancy for telemetry: %s", exc)
        return None


def _publish_sensor_reading(_reading: dict[str, Any]) -> None:
    """Publish the FULL climate snapshot, not just this reading.

    The cache is the better source: it carries the atmosphere fields, which are
    polled on a slower cadence and so are usually absent from the reading that
    happens to trigger a publish. Publishing the reading alone would drop the
    gas and water state from most messages.
    """
    sink = get_mqtt_sink()
    if not sink.is_enabled:
        return
    interval = _sensor_schedule().publish_interval_s or SENSOR_POLL_INTERVAL_S
    snapshot = _climate_snapshot()
    drawers = _drawer_occupancy_snapshot()
    if drawers:
        snapshot["drawers"] = drawers
    telemetry = build_climate_telemetry(
        snapshot,
        device_name=_device_name() or "incubator",
        driver_type=_CURRENT_DRIVER_TYPE,
        location=_device_location(),
        interval_s=int(interval),
    )
    if telemetry is not None:
        sink.publish(telemetry)


def _start_sensor_stream() -> None:
    global _SENSOR_MANAGER
    if _SENSOR_MANAGER is not None and _SENSOR_MANAGER.is_running:
        return
    _SENSOR_MANAGER = SensorManager(
        name=f"{SENSOR_SOURCE_NAME}.read_environment",
        read=_read_environment_for_sensor,
        schedule=_sensor_schedule(),
        log_manager=_SENSOR_LOG_MANAGER,
        hooks=SensorHooks(
            should_read=_sensor_gate,
            on_reading=_on_sensor_reading,
            on_connection_lost=_trigger_watchdog_reconnect,
            publish=_publish_sensor_reading,
        ),
    )
    _SENSOR_MANAGER.start()


def _stop_sensor_stream() -> None:
    global _SENSOR_MANAGER
    if _SENSOR_MANAGER is not None:
        _SENSOR_MANAGER.stop()
    _SENSOR_MANAGER = None


def _trigger_watchdog_reconnect() -> None:
    """React to the sensor stream reporting that reads are not getting through.

    Two halves, deliberately separated, because only the second is an ACTION on
    the device and docs/SENSOR_PIPELINE.md draws the line there.
    """
    if _WATCHDOG_RECONNECTING.is_set():
        return
    _WATCHDOG_RECONNECTING.set()
    try:
        _report_connection_lost()
        if AUTO_RECONNECT_ON_CONNECTION_LOSS:
            _recover_connection()
            return  # the reconnect thread now owns the latch and clears it
    except Exception:
        _log.exception("Incubator connection-loss handling raised")
    # Nothing is in flight -- recovery is disabled, or reporting failed before it
    # started. Release the latch, or a wedged watchdog swallows every later loss.
    _WATCHDOG_RECONNECTING.clear()


def _report_connection_lost() -> None:
    """Stop advertising a device we cannot reach, and say WHY it is unreachable.

    A lost link is reported as DISCONNECTED, not ERROR. That is not cosmetic:
    docs/STATE_MODEL.md routes into ERROR only on "fault during execution", so
    READY -> ERROR is not a transition the model has, while READY -> DISCONNECTED
    is listed outright. It also forbids automatic recovery FROM error -- so calling
    a dead cable an error would make the reconnect that follows an illegal
    self-heal, where reconnecting from DISCONNECTED is just connecting, the same
    ordinary path taken at startup.

    ``last_error`` carries the reason because DISCONNECTED alone reads identically
    to "nobody ever connected this". The distinction between "never started" and
    "was working and the link died" is the whole point of reporting it.

    Clearing ``_READY`` is the half of H-IN5 that matters even when recovery fails
    or is disabled: while it is set, /status and callers' preconditions both say
    the device is usable, so a scheduler dispatches work into a dead socket.
    """
    _log.critical(
        "Incubator connection loss detected after %d consecutive failed sensor "
        "reads — reporting DISCONNECTED",
        CONNECTION_LOSS_THRESHOLD,
    )
    _READY.clear()
    _STATUS_MANAGER.disconnected()
    driver = _DRIVER
    if driver is not None:
        driver.state = STATE_DISCONNECTED
        driver.last_error = "Connection to the incubator was lost"


def _recover_connection() -> None:
    """Re-establish the session in the background. THIS is the action.

    The one sensor-triggered action this ExNode takes on itself, gated by
    ``AUTO_RECONNECT_ON_CONNECTION_LOSS`` so the deviation is a switch rather than
    something buried in a watchdog.
    """

    def _do_reconnect() -> None:
        try:
            reconnect_incubator()
        except Exception:  # a watchdog thread must never die silently
            _log.exception("Incubator watchdog reconnect raised")
        finally:
            _WATCHDOG_RECONNECTING.clear()

    threading.Thread(target=_do_reconnect, name="incubator-watchdog", daemon=True).start()


def _report_recovery_exhausted(last_error: Exception | None) -> None:
    """Re-assert DISCONNECTED once recovery has been abandoned.

    The state was already DISCONNECTED when the loss was reported, but each
    reconnect attempt runs ``initialize``, which moves the state on as it goes and
    may leave it part-way when it fails. So this settles it rather than assuming.

    The session parameters are left intact: ``_CURRENT_DRIVER_TYPE`` and the device
    id are what a later manual reconnect needs, and dropping them would turn a
    recoverable outage into a re-configuration.
    """
    _READY.clear()
    _STATUS_MANAGER.disconnected()
    driver = _DRIVER
    if driver is not None:
        driver.state = STATE_DISCONNECTED
        driver.last_error = f"Connection lost and reconnect failed: {last_error}"


def reconnect_incubator(
    max_retries: int | None = None,
    retry_delay_sec: float | None = None,
) -> dict[str, Any]:
    """Re-establish the session after a detected loss of connection.

    Re-runs ``initialize`` with the parameters the current session was built
    from, which already tears the old driver down before building a new one. No
    separate teardown path is needed, and reusing it means the reconnect cannot
    drift from the connect.

    Deliberately NOT a unit operation: it is called from the watchdog thread, and
    routing it through the executor would queue it behind whatever is running --
    including, in the worst case, the very operation wedged on the dead socket.
    """
    retries = max_retries if max_retries is not None else RECONNECT_MAX_RETRIES
    delay = retry_delay_sec if retry_delay_sec is not None else RECONNECT_RETRY_DELAY_S

    if _CURRENT_DRIVER_TYPE is None:
        return {"success": False, "message": "No session to reconnect"}

    profile = getattr(_DRIVER, "profile", "default") or "default"
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        _log.warning("Incubator reconnect attempt %d/%d", attempt, retries)
        try:
            initialize(
                driver=_CURRENT_DRIVER_TYPE,
                profile=profile,
                device_id=_SESSION_DEVICE_ID,
            )
        except Exception as exc:
            last_error = exc
            _log.exception("Incubator reconnect attempt %d failed", attempt)
            if attempt < retries:
                time.sleep(delay)
            continue
        _log.warning("Incubator reconnected on attempt %d", attempt)
        return {"success": True, "message": "Reconnected", "attempts": attempt}

    # Recovery has given up, so the device is not in ERROR-pending-recovery any
    # more -- there is no session at all, and the sensor gate is now closed, so
    # nothing will retry. Reporting ERROR here would advertise a recovery that is
    # never coming; DISCONNECTED says what is true and points at `initialize`.
    _report_recovery_exhausted(last_error)
    _log.critical(
        "Incubator reconnect FAILED after %d attempts (%s). The node is DISCONNECTED.",
        retries,
        last_error,
    )
    return {
        "success": False,
        "message": f"reconnect failed after {retries} attempts: {last_error}",
        "attempts": retries,
    }


def _poll_atmosphere(executor: Any, driver: Any) -> None:
    """Read the gas/water subsystem and shout about anything a human must fix.

    Deliberately swallowing its own failures: this is P3 telemetry sharing the
    executor with drawer operations, and a failed atmosphere read must not count
    toward connection loss (the temperature read already covers that) nor stall
    the loop. What it must not do is fail SILENTLY, hence the warning.

    A driver returning None cannot read the subsystem at all; that is recorded as
    absence of monitoring, never as absence of problems.
    """
    try:
        atmosphere = executor.call(
            lambda drv=driver: drv.read_atmosphere(),
            timeout_s=TIMEOUT_READ_ENVIRONMENT,
        )
    except Exception as exc:
        _SENSOR_LOG_MANAGER.warning(
            "incubator.sensor.read_atmosphere failed",
            details=str(exc),
        )
        return

    if atmosphere is None:
        return  # driver cannot report it — not the same as nothing being wrong

    _update_climate_cache(
        {
            "co2_flow": atmosphere.get("co2_flow"),
            "co2_flow_state": atmosphere.get("co2_flow_state"),
            "liquid_level": atmosphere.get("liquid_level"),
            "liquid_level_state": atmosphere.get("liquid_level_state"),
            "valves": atmosphere.get("valves"),
            "atmosphere_alarms": atmosphere.get("alarms"),
        }
    )

    for alarm in atmosphere.get("alarms") or []:
        _log.warning("INCUBATOR ATMOSPHERE ALARM: %s", alarm)
        _SENSOR_LOG_MANAGER.warning("incubator.atmosphere.alarm", details=alarm)

    # Values the classifier does not recognise are the only way its vocabulary
    # ever gets corrected, so they are reported rather than swallowed.
    for value in atmosphere.get("unrecognised") or []:
        _log.warning(
            "Unrecognised incubator atmosphere value %s — extend "
            "ex_node_types/incubator/atmosphere.py so it can be classified",
            value,
        )
