"""
ExNodeFactory FastAPI Application

This is the main entry point for the REST API that serves the UI.
It automatically discovers and mounts ExNode Type routers.

Usage:
    uvicorn execution_node.api:app --host 0.0.0.0 --port 8000

Or via Docker:
    docker-compose up api
"""

import importlib
import json
import logging
import os
import platform
import socket
import sys
import threading
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import bindparam, text

from execution_node.core.constants import (
    DB_STATUS_DISCONNECTED,
    DB_STATUS_READY,
    EXECUTION_STATE_TO_DB_STATUS,
    VALID_TASK_STATUSES,
)
from execution_node.core.database import (
    DatabaseManager,
    get_catalogue_database,
    get_database_manager,
    get_local_ip_addresses,
)
from execution_node.core.driver_sessions import (
    resolve_listing_device_filter,
)
from execution_node.core.executor import get_executor


# Load .env from project root so DATABASE_URL is found regardless of cwd
def _project_root() -> str:
    d = os.path.dirname(os.path.abspath(__file__))
    while d and d != os.path.dirname(d):
        if os.path.isfile(os.path.join(d, "pyproject.toml")):
            return d
        d = os.path.dirname(d)
    return os.getcwd()


try:
    from dotenv import load_dotenv

    _env_path = os.path.join(_project_root(), ".env")
    load_dotenv(_env_path, override=True)
    # Fallback: load .env from current working directory (e.g. when run from repo root)
    load_dotenv(override=True)
except ImportError:
    pass

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
if os.getenv("DATABASE_URL"):
    logger.info("DATABASE_URL loaded from environment")
else:
    logger.warning("DATABASE_URL not set; database will be disabled")

# Database manager (initialized on startup)
_db_manager = None


def get_db():
    """Get the database manager instance."""
    global _db_manager
    if _db_manager is None:
        _db_manager = DatabaseManager()
    return _db_manager


# Numeric in-memory execution state (driver.state) → ExecutionState name.
# Mirrors the map used by GET /status; kept local so this is an in-memory read
# only (STATE_MODEL: status queries MUST NEVER touch hardware).
_DRIVER_STATE_NUM_TO_NAME = {
    0: "DISCONNECTED",
    1: "IDLE",
    2: "READY",
    3: "RUNNING",
    4: "ERROR",
    5: "E_STOP",
}

# Same numeric state, in the (code, text) shape GET /status returns.
_DRIVER_STATE_TO_STATUS = {
    num: (num, name.lower()) for num, name in _DRIVER_STATE_NUM_TO_NAME.items()
}

# Signals the background status-reconcile retry thread to stop (set on shutdown).
_status_reconcile_stop = threading.Event()


def _live_exnode_service() -> tuple[str, Any, Any] | None:
    """Return ``(type_name, service_module, driver)`` for the connected ExNode Type.

    Both GET /status and the ``devices.status`` reconcile used to import the
    centrifuge service by name, so a node running only an incubator reported
    ``not_initialized`` however healthy it was, and its persisted status mirror
    never tracked the live driver. Neither caller has any
    reason to care which type is present.

    One device per process (ARCHITECTURE.md §5), so at most one type holds a live
    driver — but the package ships several, and the registry discovers all of
    them. Names are sorted so that a node which somehow has two connected reports
    the same one every time rather than depending on directory order.

    The service modules are already imported (``mount_exnode_routers`` loads every
    adapter at startup), so this resolves from ``sys.modules`` and performs no
    hardware I/O — only an in-memory ``get_driver()`` read.
    """
    try:
        from execution_node.ex_node_types import registry
    except ImportError:  # pragma: no cover - registry ships with the package
        logger.warning("ExNode Type registry not available")
        return None

    for name in sorted(registry.list_names()):
        try:
            service = importlib.import_module(f"execution_node.ex_node_types.{name}.service")
            driver = service.get_driver()
        except Exception as exc:
            # A type without a service module, or one that cannot report a driver,
            # must not stop the others from being found.
            logger.debug("ExNode Type %s has no readable driver: %s", name, exc)
            continue
        if driver is not None:
            return name, service, driver
    return None


def _live_db_status_by_device_id(fallback_device_id: int | None) -> dict[int, str | None]:
    """Map ``device_id`` → mirrored ``devices.status`` for every live driver session.

    A value of ``None`` means that session's state could not be read, and the
    caller MUST leave that row alone rather than guess: overwriting a real fault
    is the one outcome worse than a stale mirror.

    ``_live_exnode_service`` deliberately returns only the FIRST live type, which
    is right for GET /status. It is not enough here — the reconcile writes several
    rows and has to know which of them are backed by a session, so it asks every
    ExNode Type instead of stopping at one.

    ``fallback_device_id`` attributes a live driver that cannot name its own row.
    That happens when connect was called without a ``device_id``, i.e. the
    single-device case, and the discovered row is the right answer — which is what
    this function did before it had to distinguish devices at all.
    """
    try:
        from execution_node.ex_node_types import registry
    except ImportError:  # pragma: no cover - registry ships with the package
        return {}

    out: dict[int, str | None] = {}
    for name in sorted(registry.list_names()):
        try:
            service = importlib.import_module(f"execution_node.ex_node_types.{name}.service")
            driver = service.get_driver()
            if driver is None:
                continue
            session_device_id = service.get_ready_status().get("session_device_id")
        except Exception as exc:
            logger.debug("Status reconcile: no readable session for %s: %s", name, exc)
            continue
        if session_device_id is None:
            session_device_id = fallback_device_id
        if session_device_id is None:
            continue
        state_name = _DRIVER_STATE_NUM_TO_NAME.get(getattr(driver, "state", None))
        try:
            out[int(session_device_id)] = (
                None
                if state_name is None
                else EXECUTION_STATE_TO_DB_STATUS.get(state_name, DB_STATUS_READY)
            )
        except (TypeError, ValueError):
            logger.debug("Status reconcile: %s reported a bad device id", name)
    return out


def _reconcile_target_device_ids(db) -> list[int]:
    """Every device row this PC is responsible for, for the status mirror.

    Falls back to the single auto-discovered device when no PC row matches a local
    IP, which is the pre-existing behaviour and still correct for a one-device node
    whose ``pc_device_connections`` are not seeded.
    """
    try:
        ids = [int(d) for d in _connected_device_ids(db)]
    except Exception as exc:
        logger.debug("Status reconcile: could not list this PC's devices: %s", exc)
        ids = []
    if ids:
        return ids
    return [db.device_id] if db.device_id is not None else []


def _reconcile_device_status() -> bool:
    """Cold-start reconciliation of the persisted ``devices.status`` mirror.

    Fixes the case where the external DB is briefly unreachable at boot so the
    normal startup reset is skipped, leaving a STALE value (e.g. ``error`` from a
    previous process) that never gets corrected once the DB returns.

    Covers EVERY device row this PC owns, not just the auto-discovered one. A node
    runs several devices (docs/MULTI_DEVICE_NODE.md) while discovery resolves a
    single row, so resetting only that one left every other device advertising
    whatever status the previous process died holding — an arm still reading as
    connected on the Devices page after a restart, with no session behind it. The
    status column is what that page renders, so a stale value there is not a
    cosmetic problem: it says hardware is in hand when nothing is.

    This ONLY mirrors the authoritative in-memory execution state onto the DB
    display column. It never changes the in-memory state machine and never clears
    a LIVE fault: if a driver is currently ERROR/E_STOP its mirror stays ``error``
    (STATE_MODEL forbids automatic ERROR recovery).

    A device with no session is written ``disconnected``, not ``ready``. The
    baseline used to be ``ready`` on the reasoning that the device is registered
    even when its driver is not up — but STATE_MODEL defines READY as *all
    physical and logical preconditions satisfied*, which is exactly what a device
    with no driver session does not have. The UI agrees: HeaderStatus maps
    ``ready`` to a green indicator, so the old baseline made every device look
    connected after a restart, which is the symptom this reconcile exists to
    prevent rather than cause.

    Reads ``driver.state`` (an in-memory property, same as GET /status) — it does
    NOT query hardware.

    Returns:
        True when at least one status was written (the retry loop may stop);
        False if the DB is unavailable or no device row could be resolved.
    """
    db = get_database_manager()
    db.discover_device()
    if not db.is_available:
        return False

    targets = _reconcile_target_device_ids(db)
    if not targets:
        return False

    live = _live_db_status_by_device_id(db.device_id)
    wrote = False
    for device_id in targets:
        target = live.get(device_id, DB_STATUS_DISCONNECTED)
        if target is None:
            # Indeterminate live state — leave this row as it is.
            continue
        if db.update_device_status(target, device_id=device_id):
            wrote = True
    return wrote


def _status_reconcile_retry_loop(interval_s: float = 10.0, max_attempts: int = 180) -> None:
    """Retry the cold-start status reconcile until the DB becomes reachable.

    Runs on a daemon thread only when the initial startup reconcile was skipped
    because the DB was unavailable. Stops on the first success, on shutdown, or
    after ``max_attempts`` (~30 min at the default interval).
    """
    attempts = 0
    while attempts < max_attempts:
        # Interruptible sleep so shutdown returns promptly.
        if _status_reconcile_stop.wait(interval_s):
            return
        attempts += 1
        try:
            if _reconcile_device_status():
                logger.info(
                    "Device status reconciled to live state after delayed DB "
                    "availability (attempt %s)",
                    attempts,
                )
                return
        except Exception as exc:
            logger.debug("Device status reconcile retry failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    logger.info("ExNodeFactory API starting up...")

    # Start the executor thread for hardware operations
    executor = get_executor()
    executor.start()
    logger.info("Executor thread started")

    # Reset the persisted device status mirror on startup (hardware not yet
    # connected), regardless of what the DB has from a previous session.
    # This mirrors the authoritative in-memory state: a device with no live
    # session is written disconnected ('offline'); it never clears a LIVE fault.
    # If the DB is briefly unreachable at boot (so the reset would be skipped), a
    # background thread retries until the DB returns, so a stale 'error' from a
    # prior process can't get stuck.
    try:
        if _reconcile_device_status():
            logger.info(
                "Device status reset on startup (device_id=%s)", get_database_manager().device_id
            )
        else:
            logger.info(
                "Device status reset skipped (DB unavailable or device not discovered); "
                "starting background retry"
            )
            _status_reconcile_stop.clear()
            threading.Thread(
                target=_status_reconcile_retry_loop,
                name="status-reconcile",
                daemon=True,
            ).start()
    except Exception as exc:
        logger.warning("Could not reset device status on startup: %s", exc)

    yield

    # Stop the background status-reconcile retry thread (if it is still running).
    _status_reconcile_stop.set()

    # On shutdown every driver is going away, so every device this PC owns is
    # disconnected -- not just the auto-discovered one, and not 'ready'. Resetting
    # a single row was why a restart left other devices advertising a session that
    # died with the previous process.
    try:
        db = get_database_manager()
        if db.is_available:
            device_ids = _reconcile_target_device_ids(db)
            for device_id in device_ids:
                db.update_device_status(DB_STATUS_DISCONNECTED, device_id=device_id)
            if device_ids:
                logger.info(
                    "Device status set to '%s' on shutdown for device(s) %s",
                    DB_STATUS_DISCONNECTED,
                    device_ids,
                )
    except Exception:
        pass

    logger.info("ExNodeFactory API shutting down...")
    executor.stop()
    logger.info("Executor thread stopped")


# Create FastAPI application
app = FastAPI(
    title="ExNodeFactory API",
    description="REST API for ExNodeFactory Execution Nodes",
    version="1.0.0",
    lifespan=lifespan,
)


def resolve_cors_origins(raw: str | None) -> list[str]:
    """Parse EXNODE_CORS_ORIGINS into an allow-list, defaulting to a wildcard.

    Unset, empty, or all-blank input means ``["*"]`` so remote access keeps working
    out of the box. Note the UI's Docker deployment calls the API through the nginx
    ``/api`` proxy (same-origin), so CORS only governs browsers that reach the API
    directly -- e.g. a dev server, or a build with an absolute ``VITE_API_URL``.
    """
    origins = [o.strip() for o in (raw or "").split(",") if o.strip()]
    return origins or ["*"]


_cors_origins = resolve_cors_origins(os.getenv("EXNODE_CORS_ORIGINS"))
# Browsers reject credentialed requests against a wildcard origin, so only advertise
# credential support once the origins are pinned down.
_cors_allow_credentials = "*" not in _cors_origins

# Logged because a CORS rejection is invisible server-side: the request succeeds and the
# browser discards the response. Seeing the effective allow-list makes that diagnosable.
logger.info(
    "CORS allow_origins=%s allow_credentials=%s",
    _cors_origins,
    _cors_allow_credentials,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =============================================================================
# Core Endpoints (required by UI)
# =============================================================================


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy"}


@app.get("/ready")
def ready():
    """Readiness check - are we ready to serve requests?"""
    db = get_db()
    db_status = db.status()
    db_connected = db_status.get("connected", False)
    return {
        "ready": True,
        "db_connected": db_connected,
        "exnode_count": 0,  # TODO: Implement when ExNode registry is used
    }


@app.get("/info")
async def info():
    """System information."""
    return {
        "python_version": sys.version,
        "python_bits": 64 if sys.maxsize > 2**32 else 32,
        "platform": platform.platform(),
    }


@app.get("/status")
async def status():
    """Overall system status — reflects whichever ExNode Type is live on this node."""
    live = _live_exnode_service()
    if live is not None:
        name, service, driver = live
        try:
            is_ready = service.is_ready()
            driver_type = service.get_driver_type()
            # A driver instance exists, so report its FSM. The internal _READY event
            # is cleared on emergency stop and disconnect while the driver is still
            # connected (E_STOP / re-homing), so gating on is_ready here would
            # incorrectly show "not_initialized".
            init_state, init_text = _DRIVER_STATE_TO_STATUS.get(
                getattr(driver, "state", None), (2, "ready")
            )
            # Error and message attribute names differ across drivers.
            last_error = getattr(driver, "last_error", None)
            last_msg = getattr(driver, "_last_controller_message", None) or getattr(
                driver, "last_message", None
            )
            return {
                "init_state": init_state,
                "init_state_text": init_text,
                "exnode_type": name,
                "driver_type": driver_type,
                "service_ready": is_ready,
                "current_operation": None,
                "last_error": last_error,
                "last_message": [str(last_msg)] if last_msg else [],
            }
        except Exception as exc:
            logger.warning("Could not read %s state: %s", name, exc)

    # Default: not initialized
    return {
        "init_state": 0,
        "init_state_text": "not_initialized",
        "exnode_type": None,
        "driver_type": None,
        "current_operation": None,
        "last_error": None,
        "last_message": ["ExNodeFactory API started. No ExNode instances configured."],
    }


# =============================================================================
# Database Endpoints (for UI Registry pages)
# =============================================================================


@app.get("/db/status")
def db_status():
    """Database connection status."""
    db = get_db()
    return db.status()


@app.get("/db/discovery")
def db_discovery():
    """Network discovery information for this device."""
    db = get_db()
    discovery = db.get_discovery()
    discovery["hostname"] = socket.gethostname()
    return discovery


class BootstrapParams(BaseModel):
    """Parameters for database bootstrap."""

    pc_name: str = "local-pc"
    device_name: str = "device-1"
    device_type_name: str = "Centrifuge"
    device_type_category: str = "sample_handling"
    ip_address: str | None = None  # Auto-detected if not provided
    profile: str = "default"


@app.post("/db/bootstrap")
def db_bootstrap(params: BootstrapParams):
    """
    Bootstrap local database with minimal entries for testing.

    Creates:
    - Device type (if not exists)
    - Network PC (if not exists)
    - PC IP address entry (for discovery)
    - Device instance
    - PC-device connection

    This is for development/testing. Production deployments should
    use proper seed files (see db/).
    """
    db = get_db()
    if not db.is_available:
        return {
            "success": False,
            "message": "Database not available. Check DATABASE_URL environment variable.",
        }

    try:
        # Get IP address (auto-detect if not provided)
        local_ips = get_local_ip_addresses()
        ip_address = params.ip_address or (local_ips[0] if local_ips else None)

        if not ip_address:
            return {
                "success": False,
                "message": "Could not determine IP address. Provide ip_address parameter.",
            }

        results = {
            "device_type_id": None,
            "pc_id": None,
            "device_id": None,
            "connection_id": None,
            "ip_address": ip_address,
        }

        with db.engine.connect() as conn:
            # 1. Create device type if not exists
            result = conn.execute(
                text("""
                INSERT INTO device_types (name, category, vendor, description)
                VALUES (:name, :category, 'ExNodeFactory', 'Bootstrap device type')
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                RETURNING id
            """),
                {"name": params.device_type_name, "category": params.device_type_category},
            )
            results["device_type_id"] = result.fetchone()[0]

            # 2. Create network PC if not exists
            result = conn.execute(
                text("""
                INSERT INTO network_pcs (computer_name, location, os_type, is_active)
                VALUES (:pc_name, 'Local', 'Unknown', TRUE)
                ON CONFLICT (computer_name) DO UPDATE SET is_active = TRUE
                RETURNING id
            """),
                {"pc_name": params.pc_name},
            )
            row = result.fetchone()
            if row:
                results["pc_id"] = row[0]
            else:
                # Get existing PC ID
                result = conn.execute(
                    text("SELECT id FROM network_pcs WHERE computer_name = :pc_name"),
                    {"pc_name": params.pc_name},
                )
                results["pc_id"] = result.fetchone()[0]

            # 3. Create PC IP address entry (for discovery)
            conn.execute(
                text("""
                INSERT INTO device_ip_addresses (device_type, device_id, ip_address, network_type,
                is_primary)
                VALUES ('pc', :pc_id, CAST(:ip AS inet), 'lan', TRUE)
                ON CONFLICT (device_type, device_id, ip_address) DO NOTHING
            """),
                {"pc_id": results["pc_id"], "ip": ip_address},
            )

            # 4. Create device instance. A new row has no driver session, so it
            # is written disconnected, the same baseline the startup reconcile
            # writes; 'ready' renders green, as if connected. An existing row
            # keeps its status: re-running bootstrap must not misreport a device
            # that is connected right now.
            result = conn.execute(
                text("""
                INSERT INTO devices (name, device_type_id, location, status, configuration,
                is_active)
                VALUES (:name, :type_id, 'Local', :status,
                        CAST(:config AS jsonb), TRUE)
                ON CONFLICT (name) DO UPDATE SET is_active = TRUE
                RETURNING id
            """),
                {
                    "name": params.device_name,
                    "type_id": results["device_type_id"],
                    "status": DB_STATUS_DISCONNECTED,
                    "config": json.dumps({"profile": params.profile}),
                },
            )
            row = result.fetchone()
            if row:
                results["device_id"] = row[0]
            else:
                result = conn.execute(
                    text("SELECT id FROM devices WHERE name = :name"), {"name": params.device_name}
                )
                results["device_id"] = result.fetchone()[0]

            # 5. Create PC-device connection
            result = conn.execute(
                text("""
                INSERT INTO pc_device_connections (pc_id, device_id, connection_type,
                connection_status)
                VALUES (:pc_id, :device_id, 'Local', 'active')
                ON CONFLICT DO NOTHING
                RETURNING id
            """),
                {"pc_id": results["pc_id"], "device_id": results["device_id"]},
            )
            row = result.fetchone()
            if row:
                results["connection_id"] = row[0]

            conn.commit()

        return {
            "success": True,
            "message": f"Bootstrap complete. Device '{params.device_name}' registered.",
            **results,
        }

    except Exception as e:
        logger.exception("Bootstrap failed")
        return {
            "success": False,
            "message": str(e),
        }


@app.get("/db/devices")
def db_devices():
    """List devices connected to the current PC with driver information."""
    db = get_db()
    if not db.is_available:
        return {"devices": [], "device_types": [], "total": 0, "pc_id": None}

    try:
        local_ips = get_local_ip_addresses()
        logger.info("db/devices: local_ips=%s", local_ips)
        pc_id = None
        matched_ip = None  # IP that found this PC in device_ip_addresses

        with db.engine.connect() as conn:
            # 1) Resolve current PC by local IP (device_ip_addresses: device_type='pc',
            # ip_address=local_ip)
            for ip in local_ips:
                result = conn.execute(
                    text("""
                    SELECT pc.id AS pc_id, pc.computer_name
                    FROM network_pcs pc
                    JOIN device_ip_addresses dip ON dip.device_type = 'pc' AND dip.device_id = pc.id
                    WHERE dip.ip_address = CAST(:ip_addr AS inet)
                      AND pc.is_active = TRUE
                    LIMIT 1
                """),
                    {"ip_addr": ip},
                )
                row = result.fetchone()
                if row:
                    pc_id = row[0]
                    matched_ip = ip
                    logger.info("db/devices: matched_ip=%s pc_id=%s", matched_ip, pc_id)
                    break

            if pc_id is None:
                logger.info("db/devices: no PC found for any of local_ips=%s", local_ips)

            if pc_id:
                # 2) List devices connected to this PC via pc_device_connections (pc_id, device_id,
                # connection_status='active')
                # Include configuration JSONB for driver selection
                result = conn.execute(
                    text("""
                    SELECT d.id, d.name, dt.name as device_type, dt.category,
                           d.status, d.is_active, d.location,
                           d.configuration,
                           pdc.connection_type, pdc.connection_status
                    FROM devices d
                    JOIN device_types dt ON d.device_type_id = dt.id
                    JOIN pc_device_connections pdc ON pdc.device_id = d.id
                    WHERE pdc.pc_id = :pc_id
                      AND pdc.connection_status = 'active'
                      AND d.is_active = TRUE
                    ORDER BY d.name
                """),
                    {"pc_id": pc_id},
                )

                devices = []
                for row in result:
                    device = dict(row._mapping)

                    # The driver the row configures, as stored. Reporting, not
                    # resolving: the core imports no ExNode Type, and each type's
                    # connect path decides (and warns) what a missing driver means.
                    device_config = device.get("configuration") or {}
                    device["driver"] = (
                        device_config.get("driver") if isinstance(device_config, dict) else None
                    )

                    devices.append(device)
            else:
                # No PC found - return empty list
                devices = []

            # Get device types (for reference)
            result = conn.execute(
                text("""
                SELECT id, name, category, vendor FROM device_types ORDER BY name
            """)
            )
            device_types = [dict(row._mapping) for row in result]

        discovery = db.get_discovery()
        return {
            "devices": devices,
            "device_types": device_types,
            "total": len(devices),
            "pc_id": pc_id,
            "matched_ip": matched_ip,
            "local_ips": local_ips,
            "discovered_device_id": discovery.get("device_id"),
        }
    except Exception as e:
        logger.exception("Error fetching devices")
        return {
            "devices": [],
            "device_types": [],
            "total": 0,
            "pc_id": None,
            "matched_ip": None,
            "error": str(e),
        }


@app.get("/db/nodes")
def db_nodes():
    """
    List ExNode instances (devices connected to this PC as runtime nodes).

    Maps device status to ExNode execution states:
    - ready/idle → IDLE
    - operational → RUNNING
    - disconnected → DISCONNECTED
    - error → ERROR
    """
    db = get_db()
    if not db.is_available:
        return {"nodes": [], "total": 0}

    try:
        local_ips = get_local_ip_addresses()
        pc_id = None

        with db.engine.connect() as conn:
            # Resolve current PC by local IP
            for ip in local_ips:
                result = conn.execute(
                    text("""
                    SELECT pc.id FROM network_pcs pc
                    JOIN device_ip_addresses dip ON dip.device_type = 'pc' AND dip.device_id = pc.id
                    WHERE dip.ip_address = CAST(:ip_addr AS inet) AND pc.is_active = TRUE
                    LIMIT 1
                """),
                    {"ip_addr": ip},
                )
                row = result.fetchone()
                if row:
                    pc_id = row[0]
                    break

            if not pc_id:
                return {"nodes": [], "total": 0}

            # Get devices connected to this PC
            result = conn.execute(
                text("""
                SELECT d.id, d.name, dt.name as device_type, dt.category,
                       d.status, d.is_active
                FROM devices d
                JOIN device_types dt ON d.device_type_id = dt.id
                JOIN pc_device_connections pdc ON pdc.device_id = d.id
                WHERE pdc.pc_id = :pc_id
                  AND pdc.connection_status = 'active'
                  AND d.is_active = TRUE
                ORDER BY d.name
            """),
                {"pc_id": pc_id},
            )

            # Map device status to ExNode execution state
            status_to_state = {
                "ready": "IDLE",
                "idle": "IDLE",
                "operational": "RUNNING",
                "disconnected": "DISCONNECTED",
                "error": "ERROR",
                "maintenance": "IDLE",
                "offline": "DISCONNECTED",
            }

            nodes = []
            for row in result:
                device = dict(row._mapping)
                state = status_to_state.get(device.get("status"), "IDLE")
                nodes.append(
                    {
                        "id": device["id"],
                        "name": device["name"],
                        "type": device["device_type"],
                        "category": device["category"],
                        "state": state,
                        "status": device["status"],
                    }
                )

        return {"nodes": nodes, "total": len(nodes)}
    except Exception as e:
        logger.exception("Error fetching cells")
        return {"nodes": [], "total": 0, "error": str(e)}


@app.get("/db/resources")
def db_resources(
    scope: str = "auto",
    device_id: int | None = None,
):
    """List ``storage_locations`` for lab devices.

    ``scope``:
      - ``auto`` (default): all locations when no driver connected; only the connected
        session device(s) after Connect on Controls.
      - ``driver_connected``: only active driver session device(s), or empty if none.
      - ``connected_devices``: devices linked to this PC in ``pc_device_connections``.
      - ``all``: every storage location row.
    Optional ``device_id`` further restricts to one device (must be in scope set).
    """
    db = get_db()
    if not db.is_available:
        return {
            "locations": [],
            "devices_with_storage": 0,
            "total": 0,
            "error": "database_unavailable",
            "scope": None,
        }

    try:
        device_ids, scope_label = resolve_listing_device_filter(
            scope,
            pc_connected_device_ids=lambda: _connected_device_ids(db),
            explicit_device_id=device_id,
        )

        def _run(select_sql: str):
            """Run the listing with whichever column set the database has."""
            with db.engine.connect() as conn:
                if device_ids is None:
                    return conn.execute(text(select_sql + _RESOURCES_ORDER)).fetchall()
                if device_ids:
                    return _execute_with_device_ids(
                        conn,
                        select_sql + _RESOURCES_WHERE_DEVICES + _RESOURCES_ORDER,
                        {"device_ids": list(device_ids)},
                    ).fetchall()
                return []

        try:
            result = _run(_RESOURCES_SELECT_WITH_LABWARE)
        except Exception as exc:
            # Almost certainly db/20_storage_labware.sql not applied. Degrade
            # rather than fail: occupancy is still worth showing without the
            # labware detail, and a 500 here empties the whole page.
            logger.warning(
                "storage_locations has no labware columns "
                "(db/20_storage_labware.sql not applied); listing without plate "
                "type and lid state: %s",
                exc,
            )
            result = _run(_RESOURCES_SELECT_WITHOUT_LABWARE)

        locations = []
        for row in result:
            m = dict(row._mapping)
            raw_status = m.get("status") or "available"
            st = raw_status.lower() if isinstance(raw_status, str) else "available"
            cap = m.get("capacity")
            if cap is None:
                cap = 1
            pid = m.get("plate_id")
            locations.append(
                {
                    "id": m["id"],
                    "device_id": m["device_id"],
                    "device_name": m["device_name"],
                    "device_category": m.get("device_category"),
                    "location_number": m["location_number"],
                    "location_name": m.get("location_name"),
                    "capacity": cap,
                    "status": st,
                    "plate_id": pid,
                    "plate_barcode": m.get("plate_barcode"),
                    "reserved_plate_id": m.get("reserved_plate_id"),
                    "labware_type": m.get("labware_type"),
                    "stored_with_lid": bool(m.get("stored_with_lid")),
                }
            )

        dev_ids = {loc["device_id"] for loc in locations}

        return {
            "locations": locations,
            "devices_with_storage": len(dev_ids),
            "total": len(locations),
            "scope": scope_label,
            "device_ids": list(device_ids) if device_ids is not None else None,
        }
    except Exception as e:
        logger.exception("Error fetching storage_locations")
        return {
            "locations": [],
            "devices_with_storage": 0,
            "total": 0,
            "error": str(e),
            "scope": None,
        }


# Storage-location listing, in two shapes. ``labware_type`` and
# ``stored_with_lid`` arrive with db/20_storage_labware.sql; a database that
# predates that migration has neither, and the listing must degrade to the older
# columns rather than fail -- losing the Resources page entirely over two
# optional fields would be a far worse trade than showing them as unknown.
#
# Written out in full rather than assembled from fragments, matching
# incubator/resource_manager.py: interpolating even a constant into SQL is the
# shape an injection takes, and four literals read more plainly than a template.
_RESOURCES_SELECT_WITH_LABWARE = """
    SELECT sl.id, sl.device_id, sl.location_number, sl.location_name,
           sl.capacity, sl.status, sl.plate_id, sl.plate_barcode,
           sl.reserved_plate_id, sl.labware_type, sl.stored_with_lid,
           d.name AS device_name, dt.category AS device_category
    FROM storage_locations sl
    JOIN devices d ON d.id = sl.device_id
    LEFT JOIN device_types dt ON d.device_type_id = dt.id
"""

_RESOURCES_SELECT_WITHOUT_LABWARE = """
    SELECT sl.id, sl.device_id, sl.location_number, sl.location_name,
           sl.capacity, sl.status, sl.plate_id, sl.plate_barcode,
           sl.reserved_plate_id,
           NULL AS labware_type, FALSE AS stored_with_lid,
           d.name AS device_name, dt.category AS device_category
    FROM storage_locations sl
    JOIN devices d ON d.id = sl.device_id
    LEFT JOIN device_types dt ON d.device_type_id = dt.id
"""

_RESOURCES_ORDER = " ORDER BY sl.device_id, sl.location_number"
_RESOURCES_WHERE_DEVICES = " WHERE sl.device_id IN :device_ids"


class PlateCreateRequest(BaseModel):
    """A physical plate someone is about to work with."""

    name: str | None = Field(
        default=None,
        max_length=255,
        description="What operators call it. Leave blank against the lab's imaging "
        "database and it names the plate itself (PLATE_0001, PLATE_0002, ...) -- "
        "a node's own database has no such facility, so there a name is required.",
    )
    barcode: str | None = Field(
        default=None,
        # 100, not 255: the external catalogue's plates.barcode is VARCHAR(100),
        # and a node's own table is kept a subset of it so its rows can move there.
        max_length=100,
        description="Barcode, when the plate carries one. Leave null for an "
        "unlabelled plate -- any number of those are allowed.",
    )
    labware_id: int | None = Field(
        default=None,
        description="Which labware this is: the external catalogue's labware.labware_id, or a "
        "node's own labware_types.id. Supplies the well count and grid, and the "
        "height a storage device's fit check needs.",
    )
    notes: str | None = Field(default=None)


#: Enough to scroll, few enough to render. A caller searches rather than pages,
#: as a dashboard's plate picker does. Clamped rather than trusted below:
#: this arrives as a query parameter, and an unbounded LIMIT is a way to ask a
#: node to render every plate the lab has ever registered.
PLATE_LIST_LIMIT = 100

#: Largest value ``plates.id`` can hold. It is a SERIAL in both catalogues, so
#: int4: a typed number above this cannot be an id in either, whatever else it
#: might be.
MAX_PLATE_ID = 2_147_483_647


def _is_plate_id(typed: str) -> bool:
    """Whether a typed query is an id to look up rather than text to match.

    ``str.isdigit()`` alone is the wrong test twice over. It is True for
    characters ``int()`` then refuses -- ``"\u00b2".isdigit()`` is True and
    ``int("\u00b2")`` raises -- and the conversion happens before this route's
    try block, so a superscript in the search box took the whole request down
    with a 500 rather than the empty list and reason it is otherwise careful to
    return. It is also True for digits outside ASCII, where ``int()`` succeeds:
    an Arabic-Indic seven silently became id 7, which nobody typing it meant.

    So: ASCII digits only, and only within the column's range. Anything else is
    text somebody wants matched, which is the useful reading of an odd query
    anyway.
    """
    return typed.isascii() and typed.isdigit() and int(typed) <= MAX_PLATE_ID


def _plate_search_clause(params: dict[str, Any], query: str, labware_name: str) -> str:
    """The picker's filter as an ``AND`` fragment, or "" when nothing was typed.

    ``labware_name`` is the column holding the labware's name, which differs
    between the two catalogues -- the lab's ``labware.labware_name`` against
    this repo's ``labware_types.name`` -- so the caller names it. Everything
    else is spelled the same in both, which is why one clause serves both.
    """
    typed = (query or "").strip()[:80]
    if not typed:
        return ""
    if _is_plate_id(typed):
        # A bare number is an id, not a substring: typing 7 should find plate 7
        # rather than every plate with a 7 somewhere in its name.
        params["plate_id"] = int(typed)
        return " AND p.id = :plate_id"
    params["q"] = f"%{typed.lower()}%"
    return (
        " AND (lower(p.name) LIKE :q"
        " OR lower(COALESCE(p.barcode, '')) LIKE :q"
        f" OR lower(COALESCE({labware_name}, '')) LIKE :q)"
    )


@app.get("/db/plates")
def db_plates(
    include_inactive: bool = False,
    query: str = "",
    limit: int = PLATE_LIST_LIMIT,
):
    """Plates the lab is working with, joined to their labware.

    Device-agnostic and lives here rather than under an ExNode: a plate is not
    owned by the machine currently holding it, and every device that handles it
    needs to name the same one.

    ``rows``/``columns`` come from the labware row. db/19_labware_types.sql now
    states them for every seeded plate and backfills databases seeded before it
    did, so this is normally populated -- but a row someone added by hand can
    still leave them NULL, so a caller must be able to fall back to the count.
    """
    db, lab_catalogue = get_catalogue_database()
    if not db.is_available:
        return {"plates": [], "total": 0, "error": "Database not available"}
    # Same keys from either schema, so no caller has to know which database a
    # node reads. The lab's catalogue keys labware on labware_id and names the
    # column labware_name; ours keys on id and calls it name. Its plates carry
    # a status rather than a boolean, and no external_plate_id -- that column
    # exists here to point AT the lab's row, which is meaningless once the lab's
    # row is what we are reading.
    #
    # ``p.status::text IS DISTINCT FROM`` rather than COALESCE: in the deployed
    # imaging database that column is an ENUM, not the VARCHAR its schema file
    # declares, so COALESCE(p.status, '') asks Postgres to read "" as a
    # plate_status and the whole query fails with a type error. Casting to text
    # compares the same way whichever it is, and IS DISTINCT FROM keeps a NULL
    # status reading as not-discarded, which is what the COALESCE was for.
    sql = (
        """
        SELECT p.id, p.name, p.barcode, p.labware_id, p.comment AS notes,
               (p.status::text IS DISTINCT FROM 'discarded') AS is_active,
               NULL AS external_plate_id,
               l.labware_name AS labware_name, l.wells_count,
               l.rows AS labware_rows, l.columns AS labware_columns
        FROM plates p
        LEFT JOIN labware l ON l.labware_id = p.labware_id
        WHERE (:include_inactive OR p.status::text IS DISTINCT FROM 'discarded'){search}
        ORDER BY p.id DESC
        LIMIT :limit
        """
        if lab_catalogue
        else """
        SELECT p.id, p.name, p.barcode, p.labware_id, p.notes,
               p.is_active, p.external_plate_id,
               lt.name AS labware_name, lt.wells_count,
               lt.rows AS labware_rows, lt.columns AS labware_columns
        FROM plates p
        LEFT JOIN labware_types lt ON lt.id = p.labware_id
        WHERE (:include_inactive OR p.is_active){search}
        ORDER BY p.created_at DESC, p.id DESC
        LIMIT :limit
        """
    )
    params: dict[str, Any] = {
        "include_inactive": include_inactive,
        "limit": max(1, min(int(limit or PLATE_LIST_LIMIT), 500)),
    }
    sql = sql.format(
        search=_plate_search_clause(params, query, "l.labware_name" if lab_catalogue else "lt.name")
    )
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text(sql), params).fetchall()
    except Exception as e:
        # Most likely db/21_plates.sql not applied. Not an error worth failing a
        # page over: a caller with no plate list still has every other way to
        # drive the device, so it degrades with the reason attached.
        logger.warning("Could not read plates (db/21_plates.sql not applied?): %s", e)
        return {"plates": [], "total": 0, "error": str(e)}

    plates = [dict(r._mapping) for r in rows]
    return {"plates": plates, "total": len(plates)}


@app.post("/db/plates")
def db_create_plate(request: PlateCreateRequest):
    """Register a plate, in whichever catalogue this node reads.

    Writes where ``GET /db/plates`` reads -- the lab's imaging database when
    ``IMAGE_DATABASE_URL`` is set, the node's own ``plates`` table otherwise.
    Before this followed the catalogue it always wrote the node's own table, so
    on a node pointed at the lab's operational database (which holds no
    ``plates``) creating a plate failed outright.

    Naming differs between the two and the difference is deliberate. The
    external catalogue generates a name from a sequence in a BEFORE INSERT
    trigger, so a blank name is passed through as NULL and comes back as
    PLATE_0001 -- the same name any other client of that database would get,
    because the behaviour is the database's. A node's own table has no such trigger and
    the column is NOT NULL, so a name is required there.

    Kept deliberately small: a name, optionally a barcode, a labware type and a
    note. Richer provenance -- operator, preparation time, tags, experiments --
    belongs to the imaging database's own tables, and inventing a parallel model
    here would be something to reconcile later rather than a head start.
    """
    db, lab_catalogue = get_catalogue_database()
    if not db.is_available:
        return {"success": False, "message": "Database not available"}

    name = (request.name or "").strip() or None
    if name is None and not lab_catalogue:
        return {
            "success": False,
            "message": "A plate name is required. Only the lab's imaging database "
            "can name a plate for you.",
        }

    # ``notes`` is this API's word for the free-text field; the catalogue spells it
    # ``comment``, which is what GET /db/plates already reads it back as.
    sql = (
        """
        INSERT INTO plates (name, barcode, labware_id, comment)
        VALUES (:name, :barcode, :labware_id, :notes)
        RETURNING id, name
        """
        if lab_catalogue
        else """
        INSERT INTO plates (name, barcode, labware_id, notes)
        VALUES (:name, :barcode, :labware_id, :notes)
        RETURNING id, name
        """
    )
    try:
        with db.engine.begin() as conn:
            row = conn.execute(
                text(sql),
                {
                    "name": name,
                    # An empty barcode field means "no barcode", not a barcode
                    # that is the empty string -- which the unique index would
                    # then allow exactly one of.
                    "barcode": (request.barcode or "").strip() or None,
                    "labware_id": request.labware_id,
                    "notes": request.notes,
                },
            ).fetchone()
    except Exception as e:
        logger.warning("Could not create plate: %s", e)
        message = str(e)
        if "plates_barcode_unique" in message:
            message = f"A plate with barcode {request.barcode!r} already exists."
        elif "plates_name_key" in message:
            # Names are unique in both catalogues. Worth saying plainly -- the
            # raw constraint name tells an operator nothing about what to do.
            message = (
                f"A plate named {name!r} already exists. Plate names must be "
                "unique, so pick another."
            )
        return {"success": False, "message": message}

    # The name is read back rather than echoed: against the catalogue the one that
    # matters was chosen by the trigger, not by the caller.
    created_id, created_name = row[0], row[1]
    return {
        "success": True,
        "id": created_id,
        "name": created_name,
        "message": f"Registered plate {created_name!r}",
    }


@app.get("/db/labware_types")
def db_labware_types():
    """The labware catalogue, for choosing what kind a new plate is."""
    db, lab_catalogue = get_catalogue_database()
    if not db.is_available:
        return {"labware_types": [], "total": 0, "error": "Database not available"}
    # Same keys either way. The lab's table has no category and no lid height,
    # so both come back NULL rather than invented: a lid that adds nothing is a
    # claim neither schema supports.
    sql = (
        """
        SELECT labware_id AS id, labware_name AS name, NULL AS category,
               wells_count, rows, columns,
               height AS height_mm, NULL AS lid_height_mm
        FROM labware
        WHERE COALESCE(status, 'active') = 'active'
        ORDER BY wells_count NULLS LAST, labware_name
        """
        if lab_catalogue
        else """
        SELECT id, name, category, wells_count, rows, columns,
               height_mm, lid_height_mm
        FROM labware_types
        WHERE COALESCE(is_active, TRUE)
        ORDER BY category, wells_count NULLS LAST, name
        """
    )
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text(sql)).fetchall()
    except Exception as e:
        logger.warning("Could not read labware_types (db/19 not applied?): %s", e)
        return {"labware_types": [], "total": 0, "error": str(e)}
    items = [dict(r._mapping) for r in rows]
    return {"labware_types": items, "total": len(items)}


def _connected_device_ids(db) -> list:
    """Return list of device IDs connected to the current PC (by local IP). Empty if no PC match."""
    local_ips = get_local_ip_addresses()
    if not local_ips:
        return []
    with db.engine.connect() as conn:
        for ip in local_ips:
            row = conn.execute(
                text("""
                SELECT pc.id FROM network_pcs pc
                JOIN device_ip_addresses dip ON dip.device_type = 'pc' AND dip.device_id = pc.id
                WHERE dip.ip_address = CAST(:ip_addr AS inet) AND pc.is_active = TRUE
                LIMIT 1
            """),
                {"ip_addr": ip},
            ).fetchone()
            if row:
                pc_id = row[0]
                result = conn.execute(
                    text("""
                    SELECT device_id FROM pc_device_connections
                    WHERE pc_id = :pc_id AND connection_status = 'active'
                """),
                    {"pc_id": pc_id},
                )
                return [r[0] for r in result]
    return []


def _execute_with_device_ids(conn, sql: str, params: dict):
    """Execute a text() statement, binding :device_ids as an expanding IN clause when referenced."""
    stmt = text(sql)
    if ":device_ids" in sql:
        stmt = stmt.bindparams(bindparam("device_ids", expanding=True))
    return conn.execute(stmt, params)


def _append_device_scope_clauses(
    where_clauses: list,
    params: dict,
    device_ids: list | None,
) -> None:
    if device_ids is None:
        return
    if not device_ids:
        where_clauses.append("FALSE")
        return
    where_clauses.insert(0, "device_id IN :device_ids")
    params["device_ids"] = list(device_ids)


@app.get("/db/logs")
def db_logs(
    limit: int = 50,
    offset: int = 0,
    level: str | None = None,
    source: str | None = None,
    device_id: int | None = None,
    task_id: int | None = None,
    scope: str = "auto",
):
    """Query device logs (``scope=auto``: all when no driver connected; filtered when connected)."""
    db = get_db()
    if not db.is_available:
        return {"logs": [], "total": 0, "limit": limit, "offset": offset, "has_more": False}

    try:
        device_ids, scope_label = resolve_listing_device_filter(
            scope,
            pc_connected_device_ids=lambda: _connected_device_ids(db),
            explicit_device_id=device_id,
        )

        with db.engine.connect() as conn:
            params = {"limit": limit, "offset": offset}

            where_clauses = []
            if level:
                where_clauses.append("level = :level")
                params["level"] = level.upper()
            if source:
                where_clauses.append("source ILIKE :source")
                params["source"] = f"%{source}%"
            if task_id is not None:
                where_clauses.append("task_id = :task_id")
                params["task_id"] = task_id

            _append_device_scope_clauses(where_clauses, params, device_ids)
            where_sql = " AND ".join(where_clauses) if where_clauses else "TRUE"

            count_result = _execute_with_device_ids(
                conn, f"SELECT COUNT(*) FROM device_logs WHERE {where_sql}", params
            )
            total = count_result.scalar()

            result = _execute_with_device_ids(
                conn,
                f"""
                SELECT id, device_id, level, message, source, timestamp, task_id
                FROM device_logs
                WHERE {where_sql}
                ORDER BY timestamp DESC
                LIMIT :limit OFFSET :offset
            """,
                params,
            )
            logs = [dict(row._mapping) for row in result]

        return {
            "logs": logs,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(logs)) < total,
            "scope": scope_label,
            "device_ids": list(device_ids) if device_ids is not None else None,
        }
    except Exception as e:
        logger.exception("Error fetching logs")
        return {
            "logs": [],
            "total": 0,
            "limit": limit,
            "offset": offset,
            "has_more": False,
            "error": str(e),
        }


@app.get("/db/tasks")
def db_tasks(
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    device_id: int | None = None,
    scope: str = "auto",
):
    """Query execution history.

    ``scope=auto``: all rows when no driver is connected; filtered when connected.
    """
    db = get_db()
    if not db.is_available:
        return {"tasks": [], "total": 0, "limit": limit, "offset": offset, "has_more": False}

    try:
        device_ids, scope_label = resolve_listing_device_filter(
            scope,
            pc_connected_device_ids=lambda: _connected_device_ids(db),
            explicit_device_id=device_id,
        )

        with db.engine.connect() as conn:
            params = {"limit": limit, "offset": offset}

            where_clauses = []
            if status:
                where_clauses.append("status = :status")
                params["status"] = status

            _append_device_scope_clauses(where_clauses, params, device_ids)
            where_sql = " AND ".join(where_clauses) if where_clauses else "TRUE"

            count_result = _execute_with_device_ids(
                conn, f"SELECT COUNT(*) FROM tasks WHERE {where_sql}", params
            )
            total = count_result.scalar()

            result = _execute_with_device_ids(
                conn,
                f"""
                SELECT id, name, type, status, source, device_id,
                       created_at, started_at, completed_at, error_message, result
                FROM tasks
                WHERE {where_sql}
                ORDER BY created_at DESC
                LIMIT :limit OFFSET :offset
            """,
                params,
            )
            tasks = [dict(row._mapping) for row in result]

        return {
            "tasks": tasks,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(tasks)) < total,
            "scope": scope_label,
            "device_ids": list(device_ids) if device_ids is not None else None,
        }
    except Exception as e:
        logger.exception("Error fetching tasks")
        return {
            "tasks": [],
            "total": 0,
            "limit": limit,
            "offset": offset,
            "has_more": False,
            "error": str(e),
        }


@app.get("/db/tasks/{task_id}")
def db_task_by_id(task_id: int):
    """Return a single task by id (for UI detail views, e.g. Logs filtered by task)."""
    db = get_db()
    if not db.is_available:
        return JSONResponse(status_code=503, content={"detail": "Database not available"})
    try:
        with db.engine.connect() as conn:
            row = (
                conn.execute(
                    text("""
                    SELECT id, name, type, status, source, device_id,
                           created_at, started_at, completed_at, error_message, result
                    FROM tasks
                    WHERE id = :task_id
                """),
                    {"task_id": task_id},
                )
                .mappings()
                .first()
            )
        if not row:
            return JSONResponse(status_code=404, content={"detail": f"Task {task_id} not found"})
        return {"task": dict(row)}
    except Exception as e:
        logger.exception("Error fetching task %s", task_id)
        return JSONResponse(status_code=500, content={"detail": str(e)})


@app.patch("/db/tasks/{task_id}/status")
def db_update_task_status(
    task_id: int,
    body: dict,
):
    """Manually update the status of a task (e.g. to fix stuck 'running' tasks)."""
    db = get_db()
    if not db.is_available:
        return JSONResponse(status_code=503, content={"detail": "Database not available"})

    new_status = body.get("status")
    error_message = body.get("error_message")
    if new_status not in VALID_TASK_STATUSES:
        return JSONResponse(
            status_code=422,
            content={
                "detail": f"Invalid status '{new_status}'. Must be one of: "
                "{', '.join(sorted(VALID_TASK_STATUSES))}"
            },
        )

    try:
        update_fields = ["status = :status", "updated_at = CURRENT_TIMESTAMP"]
        params: dict = {"task_id": task_id, "status": new_status}

        if new_status in ("completed", "failed", "cancelled"):
            update_fields.append("completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP)")
        if new_status == "running":
            update_fields.append("started_at = COALESCE(started_at, CURRENT_TIMESTAMP)")
        if error_message is not None:
            update_fields.append("error_message = :error_message")
            params["error_message"] = str(error_message)[:2000]
        elif new_status in ("completed", "cancelled"):
            update_fields.append("error_message = NULL")

        sql = f"UPDATE tasks SET {', '.join(update_fields)} WHERE id = :task_id"
        with db.engine.connect() as conn:
            task_row = (
                conn.execute(
                    text("SELECT device_id FROM tasks WHERE id = :task_id"),
                    {"task_id": task_id},
                )
                .mappings()
                .first()
            )
            if not task_row:
                return JSONResponse(
                    status_code=404, content={"detail": f"Task {task_id} not found"}
                )

            result = conn.execute(text(sql), params)
            if result.rowcount == 0:
                conn.rollback()
                return JSONResponse(
                    status_code=404, content={"detail": f"Task {task_id} not found"}
                )

            task_device_id = task_row["device_id"]
            if task_device_id is not None:
                stored_err = str(error_message)[:2000] if error_message is not None else ""
                log_lines = [f"Task #{task_id} status manually updated to '{new_status}'."]
                if stored_err:
                    log_lines.append(stored_err)
                log_message = "\n".join(log_lines)
                log_level = "ERROR" if new_status == "failed" else "INFO"
                conn.execute(
                    text("""
                        INSERT INTO device_logs (device_id, task_id, level, message, source)
                        VALUES (:device_id, :task_id, :level, :message, :source)
                    """),
                    {
                        "device_id": task_device_id,
                        "task_id": task_id,
                        "level": log_level,
                        "message": log_message[:8000],
                        "source": "tasks.manual_status",
                    },
                )
            conn.commit()

        logger.info("Task %s status manually updated to '%s'", task_id, new_status)
        return {"success": True, "task_id": task_id, "status": new_status}
    except Exception as e:
        logger.exception("Error updating task %s", task_id)
        return JSONResponse(status_code=500, content={"detail": str(e)})


# =============================================================================
# ExNode Type Discovery
# =============================================================================


@app.get("/exnode-types")
async def list_exnode_types():
    """List available ExNode Types."""
    try:
        from execution_node.ex_node_types import registry

        types = [info.to_dict() for info in registry.get_all().values()]

        return {
            "types": types,
            "total": len(types),
        }
    except ImportError:
        return {
            "types": [],
            "total": 0,
            "error": "ExNode Type registry not available",
        }


# =============================================================================
# Mount ExNode Type Routers
# =============================================================================


def mount_exnode_routers():
    """
    Discover and mount REST routers from ExNode Types.

    This looks for adapters/rest.py in each ExNode Type and mounts
    the router at /{exnode_name}/ (no /api prefix; the UI proxy adds/strips /api)
    """
    try:
        from execution_node.ex_node_types import registry

        for name, info in registry.get_all().items():
            if info.has_adapters:
                try:
                    # Try to import the REST adapter
                    adapter_module = importlib.import_module(
                        f"execution_node.ex_node_types.{name}.adapters.rest"
                    )

                    if hasattr(adapter_module, "router"):
                        app.include_router(
                            adapter_module.router,
                            prefix=f"/{name}",
                            tags=[name],
                        )
                        logger.info(f"Mounted REST router for ExNode Type: {name}")

                except ImportError as e:
                    logger.warning(f"Could not load REST adapter for {name}: {e}")

    except ImportError:
        logger.warning("ExNode Type registry not available")


# Mount routers on startup
mount_exnode_routers()


# =============================================================================
# Fallback endpoints for UI compatibility
# =============================================================================


@app.post("/connect")
async def connect_fallback():
    """Fallback connect endpoint when no ExNode is active."""
    raise HTTPException(
        status_code=503, detail="No ExNode instance is active. Configure an ExNode Type first."
    )


@app.post("/disconnect")
async def disconnect_fallback():
    """Fallback disconnect endpoint."""
    raise HTTPException(status_code=503, detail="No ExNode instance is active.")


@app.post("/stop")
async def stop_fallback():
    """Fallback stop endpoint."""
    return {"success": True, "message": "No operation running"}


@app.post("/home")
async def home_fallback():
    """Fallback home endpoint."""
    raise HTTPException(status_code=503, detail="No ExNode instance is active.")
