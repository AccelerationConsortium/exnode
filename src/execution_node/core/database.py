"""
Database Manager for ExNode Agents
> ExNodeFactory Core

Provides database connectivity for:
- Device discovery by IP
- Logging events
- Task tracking
- Device status updates

This is a common base that can be extended for specific ExNode Types.
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import threading
from typing import Any

from sqlalchemy import bindparam, create_engine, event, text

_log = logging.getLogger(__name__)

# Safe subset of IANA / POSIX timezone names for SET TIME ZONE (avoid SQL injection).
_POSTGRES_TIMEZONE_OK = re.compile(r"^[-A-Za-z0-9_/]+$")

#: Category values that mean the same ExNode Type.
#:
#: A lab's own vocabulary can be coarser than this repo's: it might say
#: ``robot`` where the ExNode Type is ``robot_arm``. List such aliases here,
#: including the type's own name, e.g. ``"robot_arm": ("robot_arm", "robot")``.
#: A category that is absent stands for itself, which is what every example
#: ExNode Type in this repo does.
CATEGORY_SYNONYMS: dict[str, tuple[str, ...]] = {}


def categories_for(device_category: str | None) -> list[str]:
    """Every ``device_types.category`` value that counts as this type's own.

    Always at least one entry, so the caller's ``IN`` is never empty: a category
    with no known synonyms stands for itself.
    """
    key = (device_category or "").strip().lower()
    return list(CATEGORY_SYNONYMS.get(key, (key,)))


_tz_log_once = False
_tz_skip_log_once = False


def _iana_timezone_from_system_clock() -> str | None:
    """Best-effort IANA id from the OS.

    Windows needs tzlocal/tzdata; stdlib alone often has no ``.key``.
    """
    try:
        import tzlocal

        name = tzlocal.get_localzone_name()
        if isinstance(name, str) and name and _POSTGRES_TIMEZONE_OK.match(name):
            return name
    except Exception:
        pass
    try:
        from datetime import datetime

        tzinfo = datetime.now().astimezone().tzinfo
        key = getattr(tzinfo, "key", None)
        if isinstance(key, str) and key and _POSTGRES_TIMEZONE_OK.match(key):
            return key
    except Exception:
        pass
    return None


def _resolved_postgres_timezone() -> str | None:
    """IANA zone for SET TIME ZONE, or None to leave the server default (usually UTC).

    - ``POSTGRES_TIMEZONE=UTC`` (or unset with no detectable host zone): no SET.
    - ``POSTGRES_TIMEZONE=America/New_York``: use that zone.
    - ``POSTGRES_TIMEZONE=auto`` or unset: try :func:`_iana_timezone_from_system_clock` (host
    clock).
    """
    raw = (os.getenv("POSTGRES_TIMEZONE") or os.getenv("POSTGRES_SESSION_TIMEZONE") or "").strip()
    if raw.upper() == "UTC":
        return None
    if raw and raw.lower() != "auto":
        if not _POSTGRES_TIMEZONE_OK.match(raw):
            _log.warning("POSTGRES_TIMEZONE ignored (invalid characters): %r", raw)
            return None
        return raw
    detected = _iana_timezone_from_system_clock()
    if detected and _POSTGRES_TIMEZONE_OK.match(detected):
        return detected
    return None


def _apply_session_timezone(dbapi_connection) -> None:
    """Set PostgreSQL session TimeZone so CURRENT_TIMESTAMP matches the lab clock."""
    global _tz_log_once, _tz_skip_log_once
    tz = _resolved_postgres_timezone()
    if not tz:
        if not _tz_skip_log_once:
            _log.info(
                "PostgreSQL session TimeZone unchanged (UTC default). "
                "Set POSTGRES_TIMEZONE to your IANA zone (e.g. Europe/Berlin), or install "
                "db extras (tzlocal/tzdata) for auto-detect on Windows."
            )
            _tz_skip_log_once = True
        return
    # pg8000: use a literal zone name (validated); SET TIME ZONE does not always accept %s binds.
    tz_esc = tz.replace("'", "''")
    try:
        cur = dbapi_connection.cursor()
        cur.execute(f"SET TIME ZONE '{tz_esc}'")
        cur.close()
        if not _tz_log_once:
            _log.info("PostgreSQL session TimeZone set to %r", tz)
            _tz_log_once = True
    except Exception as exc:
        _log.warning("SET TIME ZONE %r failed: %s", tz, exc)


# Any routable address works: connect() on a UDP socket sends nothing, it only
# asks the OS which interface would route there. That interface is the primary IP.
_ROUTE_PROBE_ADDR = ("8.8.8.8", 80)  # NOSONAR: no traffic is sent to it


def get_local_ip_addresses() -> list[str]:
    """Get all non-loopback IPv4 addresses for this machine. Discovery tries each in turn.

    Uses getifaddrs() (no DNS); falls back to UDP socket connect if unavailable.
    Avoids hostname lookups which can timeout on slow/broken .local resolution.
    """
    ips: list[str] = []

    try:
        # Primary address: fast UDP socket trick (no DNS)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.1)
            s.connect(_ROUTE_PROBE_ADDR)
            primary_ip = s.getsockname()[0]
            s.close()
            if primary_ip and not primary_ip.startswith("127."):
                ips.append(primary_ip)
        except Exception:
            pass

        # All interfaces (Python 3.3+, no DNS)
        try:
            if hasattr(socket, "getifaddrs"):
                for _ifname, family, addr, _netmask, _broadcast, _ptp in socket.getifaddrs():
                    if (
                        family == socket.AF_INET
                        and addr
                        and not addr.startswith("127.")
                        and addr not in ips
                    ):
                        ips.append(addr)
        except Exception:
            pass

    except Exception as e:
        _log.warning(f"Error getting local IP addresses: {e}")

    if ips:
        _log.info("Discovery IPs (this machine): %s", ", ".join(ips))
    return ips


#: Pool for the whole process rather than for one role.
#:
#: Everything in the process shares these connections now: FastAPI's worker
#: threads, the executor thread, and each ExNode's sensor stream. Five, with
#: five more available under load, keeps one busy caller from starving the
#: others while still replacing six pools that between them reached twenty-four.
POOL_SIZE = 5
POOL_MAX_OVERFLOW = 5

# One engine per database, shared by every manager in this process.
#
# Managers are per (device_category, source_name) because each writes status to
# its own devices row. That identity needs no connection pool of its own, but
# every manager used to build one, so a process hosting six of them held six
# pools against the SAME database: twelve idle connections where two would do.
#
# On a shared server that is how one node starves the rest of the lab, and the
# symptom arrives somewhere else entirely: a full server refuses a device
# lookup, the refusal is indistinguishable from "this device configures no
# driver", and the device connects a mock that reports success and moves
# nothing.
_engines: dict[str, Any] = {}
_engines_lock = threading.Lock()


def _driver_url(database_url: str) -> str:
    """The URL handed to SQLAlchemy: pg8000 unless a driver is already named."""
    if database_url.startswith("postgresql://") and "+pg8000" not in database_url:
        return database_url.replace("postgresql://", "postgresql+pg8000://", 1)
    return database_url


def _engine_for(db_url: str) -> Any:
    """This process's engine for one database, built once on first use.

    Keyed on the URL actually given to SQLAlchemy, so two callers spelling the
    same database differently still share one pool.

    Deliberately never disposed. Managers handed out earlier keep a reference,
    and disposing a pool still in use would break callers that did nothing
    wrong. A process holds one pool per database for its lifetime, which is the
    point.
    """
    engine = _engines.get(db_url)
    if engine is not None:
        return engine
    with _engines_lock:
        # Re-checked under the lock: two threads reach this at once on a node
        # that connects while serving, and the loser must take the winner's
        # engine rather than leave a second pool that nothing ever closes.
        engine = _engines.get(db_url)
        if engine is None:
            engine = create_engine(
                db_url,
                pool_pre_ping=True,
                pool_size=POOL_SIZE,
                max_overflow=POOL_MAX_OVERFLOW,
            )
            event.listen(engine, "connect", lambda c, _: _apply_session_timezone(c))
            _engines[db_url] = engine
    return engine


class DatabaseManager:
    """
    Database manager for ExNode agents.

    Provides:
    - Device discovery by IP address
    - Event logging
    - Task tracking
    - Status updates
    """

    def __init__(
        self,
        database_url: str | None = None,
        device_category: str = "device",
        source_name: str = "exnode_agent",
    ) -> None:
        self.database_url = database_url or os.getenv("DATABASE_URL")
        self.device_category = device_category
        self.source_name = source_name
        self.engine = None

        self._device_id: int | None = None
        self._pc_id: int | None = None
        self._matched_ip: str | None = None

        if not self.database_url:
            _log.info("DATABASE_URL not set. Database disabled.")
            return

        try:
            # An attribute, not a property: tests assign a fake engine here, and
            # that must keep overriding the shared one for this manager alone.
            self.engine = _engine_for(_driver_url(self.database_url))
        except Exception:
            _log.exception("Failed to initialize database engine")
            self.engine = None

    @property
    def is_available(self) -> bool:
        return self.engine is not None

    @property
    def device_id(self) -> int | None:
        if self._device_id is None:
            self.discover_device()
        return self._device_id

    @property
    def pc_id(self) -> int | None:
        if self._pc_id is None:
            self.discover_device()
        return self._pc_id

    def status(self) -> dict[str, Any]:
        """Get database status info (never raises)."""
        if not self.engine:
            return {
                "enabled": False,
                "connected": False,
                "database_url_set": bool(self.database_url),
            }

        try:
            with self.engine.connect() as conn:
                db_name = conn.execute(text("SELECT current_database()")).scalar()
            return {"enabled": True, "connected": True, "database": str(db_name)}
        except Exception as e:
            return {"enabled": True, "connected": False, "error": str(e)}

    def discover_device(self) -> dict[str, Any] | None:
        """
        Discover the device assigned to this PC by IP address.

        Verification: resolves current PC from local IPs via device_ip_addresses
        (device_type='pc', device_id=pc.id, ip_address=local_ip), then resolves
        connected devices via pc_device_connections (pc_id, device_id, connection_status='active').
        """
        if not self.engine:
            return None

        if self._device_id is not None:
            return {
                "device_id": self._device_id,
                "pc_id": self._pc_id,
                "matched_ip": self._matched_ip,
            }

        local_ips = get_local_ip_addresses()
        if not local_ips:
            return None

        _BASE_SQL = """
            SELECT d.id AS device_id, pc.id AS pc_id
            FROM network_pcs pc
            JOIN device_ip_addresses dip ON dip.device_type = 'pc' AND dip.device_id = pc.id
            JOIN pc_device_connections pdc ON pdc.pc_id = pc.id
            JOIN devices d ON pdc.device_id = d.id
            JOIN device_types dt ON d.device_type_id = dt.id
            WHERE dip.ip_address = CAST(:ip_addr AS inet)
              AND pc.is_active = TRUE
              AND d.is_active = TRUE
              AND pdc.connection_status = 'active'
        """

        try:
            with self.engine.connect() as conn:
                for ip in local_ips:
                    # Pass 1: category-filtered (exact category or name LIKE pattern)
                    row = conn.execute(
                        text(
                            _BASE_SQL
                            + " AND (LOWER(dt.category) IN :categories"
                            + " OR LOWER(dt.name) LIKE :pattern)"
                            + " ORDER "
                            "BY d.id ASC LIMIT 1"
                        ).bindparams(bindparam("categories", expanding=True)),
                        {
                            "ip_addr": ip,
                            "categories": categories_for(self.device_category),
                            "pattern": f"%{(self.device_category or '').lower()}%",
                        },
                    ).fetchone()

                    if row is None and self.device_category:
                        # Pass 2: fallback – accept any active device on this PC
                        _log.info(
                            "Discovery: no category='%s' match for IP %s – trying any active "
                            "device",
                            self.device_category,
                            ip,
                        )
                        row = conn.execute(
                            text(_BASE_SQL + " ORDER BY d.id ASC LIMIT 1"),
                            {"ip_addr": ip},
                        ).fetchone()

                    if row:
                        self._device_id = int(row[0])
                        self._pc_id = int(row[1])
                        self._matched_ip = ip
                        _log.info(
                            "Discovery: matched IP %s -> pc_id=%s device_id=%s",
                            ip,
                            self._pc_id,
                            self._device_id,
                        )
                        return {
                            "device_id": self._device_id,
                            "pc_id": self._pc_id,
                            "matched_ip": ip,
                        }
        except Exception as e:
            _log.debug(f"discover_device error: {e}")

        _log.info("Discovery: no PC found for IPs %s", local_ips)
        return None

    def get_local_ips(self) -> list[str]:
        return get_local_ip_addresses()

    def get_discovery(self) -> dict[str, Any]:
        local_ips = get_local_ip_addresses()
        found = self.discover_device() or {}
        return {
            "device_id": found.get("device_id"),
            "pc_id": found.get("pc_id"),
            "matched_ip": found.get("matched_ip"),
            "local_ips": local_ips,
        }

    def log_event(
        self,
        level: str,
        message: str,
        details: str | None = None,
        task_id: int | None = None,
        device_id: int | None = None,
        pc_id: int | None = None,
    ) -> bool:
        """Log an event to device_logs table."""
        resolved_device_id = device_id if device_id is not None else self.device_id
        if not self.engine or resolved_device_id is None:
            return False

        resolved_pc_id = pc_id if pc_id is not None else self.pc_id

        full_message = message if not details else f"{message} | {details}"

        try:
            with self.engine.connect() as conn:
                conn.execute(
                    text("""
                        INSERT INTO device_logs (device_id, network_pc_id, level, message, source,
                        timestamp, task_id)
                        VALUES (:device_id, :pc_id, :level, :message, :source, CURRENT_TIMESTAMP,
                        :task_id)
                    """),
                    {
                        "device_id": resolved_device_id,
                        "pc_id": resolved_pc_id,
                        "level": level.upper(),
                        "message": full_message[:2000],
                        "source": self.source_name,
                        "task_id": task_id,
                    },
                )
                conn.commit()
            return True
        except Exception:
            return False

    def create_task(
        self,
        name: str,
        task_type: str,
        source: str = "api",
        parameters: dict[str, Any] | None = None,
        created_by: str | None = None,
        device_id: int | None = None,
    ) -> int | None:
        """Create a task record and return its ID."""
        resolved_device_id = device_id if device_id is not None else self.device_id
        if not self.engine or resolved_device_id is None:
            return None

        try:
            params_json = json.dumps(parameters or {}, default=str, ensure_ascii=False)
            with self.engine.connect() as conn:
                result = conn.execute(
                    text("""
                        INSERT INTO tasks (name, type, status, source, device_id, parameters,
                        created_by)
                        VALUES (:name, :task_type, 'pending', :source, :device_id, CAST(:parameters
                        AS jsonb), :created_by)
                        RETURNING id
                    """),
                    {
                        "name": name,
                        "task_type": task_type,
                        "source": source,
                        "device_id": resolved_device_id,
                        "parameters": params_json,
                        "created_by": created_by,
                    },
                )
                row = result.fetchone()
                conn.commit()
                return int(row[0]) if row else None
        except Exception as exc:
            _log.warning(
                "create_task failed (name=%s type=%s device_id=%s): %s",
                name,
                task_type,
                self.device_id,
                exc,
            )
            return None

    def get_device_status(self, device_id: int | None = None) -> str | None:
        """Read devices.status for a device row."""
        resolved_device_id = device_id if device_id is not None else self.device_id
        if not self.engine or resolved_device_id is None:
            return None
        try:
            with self.engine.connect() as conn:
                row = conn.execute(
                    text("SELECT status FROM devices WHERE id = :device_id"),
                    {"device_id": resolved_device_id},
                ).fetchone()
            return str(row[0]) if row and row[0] is not None else None
        except Exception as exc:
            _log.warning(
                "get_device_status failed (device_id=%s): %s",
                resolved_device_id,
                exc,
            )
            return None

    def update_device_status(self, status: str, device_id: int | None = None) -> bool:
        """Update device status in the database."""
        resolved_device_id = device_id if device_id is not None else self.device_id
        if not self.engine or resolved_device_id is None:
            return False

        try:
            with self.engine.connect() as conn:
                conn.execute(
                    text("""
                        UPDATE devices SET status = :status, updated_at = CURRENT_TIMESTAMP
                        WHERE id = :device_id
                    """),
                    {"status": status, "device_id": resolved_device_id},
                )
                conn.commit()
            return True
        except Exception as exc:
            _log.warning(
                "update_device_status failed (device_id=%s status=%s): %s",
                resolved_device_id,
                status,
                exc,
            )
            return False

    def set_live_state(self, state: dict[str, Any], device_id: int | None = None) -> bool:
        """Merge live hardware state into ``device_live_state`` (JSONB upsert).

        Keys provided overwrite existing keys; other keys are preserved. Used by
        ExNodes to publish fast-changing pose (e.g. tilt, open drawer) so peers and
        the coordinator can read it from the DB instead of calling each other.
        Observability only — never used for real-time execution arbitration.
        """
        resolved_device_id = device_id if device_id is not None else self.device_id
        if not self.engine or resolved_device_id is None:
            return False
        try:
            payload = json.dumps(state)
            with self.engine.connect() as conn:
                conn.execute(
                    text("""
                        INSERT INTO device_live_state (device_id, state, updated_at)
                        VALUES (:id, cast(:state as jsonb), CURRENT_TIMESTAMP)
                        ON CONFLICT (device_id) DO UPDATE
                        SET state = device_live_state.state || cast(:state as jsonb),
                            updated_at = CURRENT_TIMESTAMP
                    """),
                    {"id": resolved_device_id, "state": payload},
                )
                conn.commit()
            return True
        except Exception as exc:
            _log.warning("set_live_state failed (device_id=%s): %s", resolved_device_id, exc)
            return False

    def get_live_state(self, device_id: int | None = None) -> dict[str, Any]:
        """Read the live hardware state JSONB for a device (empty dict if none)."""
        resolved_device_id = device_id if device_id is not None else self.device_id
        if not self.engine or resolved_device_id is None:
            return {}
        try:
            with self.engine.connect() as conn:
                row = conn.execute(
                    text("SELECT state FROM device_live_state WHERE device_id = :id"),
                    {"id": resolved_device_id},
                ).fetchone()
            if not row or row[0] is None:
                return {}
            if isinstance(row[0], dict):
                return row[0]
            try:
                return json.loads(row[0])
            except (TypeError, ValueError):
                return {}
        except Exception as exc:
            _log.warning("get_live_state failed (device_id=%s): %s", resolved_device_id, exc)
            return {}


# Database managers, cached per (device_category, source_name).
#
# One process can host several ExNodes (centrifuge + incubator, say).
# Each needs its OWN manager so its category-scoped discovery resolves the RIGHT
# devices.id — a single first-wins singleton made every service write status to
# the first-discovered device's row (an incubator RUNNING→IDLE clobbering the
# centrifuge row). Keying the cache by (device_category, source_name) gives each
# service an isolated manager whose device_id property discovers its own device.
_managers: dict[tuple[str, str], DatabaseManager] = {}
# Explicit override (test injection). When set to a manager, every caller gets it;
# set_database_manager(None) clears the override and the per-category cache.
_override: DatabaseManager | None = None


#: Where the lab keeps its plate and labware catalogue, when that is not this
#: node's own database. Set on a node whose DATABASE_URL points somewhere that
#: has no catalogue of its own -- the lab's operational database, say, which
#: holds devices and storage but should not carry tables only ExNodes read.
#:
#: Unset everywhere by default, so a node reads its own `plates` and
#: `labware_types` exactly as before. As ExNode Types move to the lab's
#: databases they set this and need no further change: the switch is one
#: variable, not one per caller.
CATALOGUE_DATABASE_URL_ENV = "IMAGE_DATABASE_URL"


def get_catalogue_database() -> tuple[DatabaseManager, bool]:
    """The database holding plates and labware, and whether it is the lab's.

    Returns ``(manager, is_lab_catalogue)``. The flag matters because the two
    schemas differ: this repo's ``labware_types`` keys on ``id`` and names the
    column ``name``, while the lab's ``labware`` keys on ``labware_id`` and
    names it ``labware_name``. A caller needs to know which it is talking to,
    so the flag is returned rather than guessed from a failed query.

    A SECOND manager, cached separately -- the node's own database still serves
    devices, storage_locations and tasks. Sharing a source_name would hand both
    the same connection and silently move everything.
    """
    url = os.getenv(CATALOGUE_DATABASE_URL_ENV, "").strip()
    if url:
        return (
            get_database_manager(
                device_category="catalogue",
                source_name="plate_catalogue",
                database_url=url,
            ),
            True,
        )
    return get_database_manager(), False


def get_database_manager(
    device_category: str = "device",
    source_name: str = "exnode_agent",
    **kwargs,
) -> DatabaseManager:
    """Get the database manager for a (device_category, source_name) pair.

    Distinct categories get distinct managers so their status writes and DB
    queries target the correct devices.id. An override set via
    set_database_manager (used by tests) takes precedence for all callers.
    """
    if _override is not None:
        return _override
    key = (device_category, source_name)
    mgr = _managers.get(key)
    if mgr is None:
        mgr = DatabaseManager(device_category=device_category, source_name=source_name, **kwargs)
        _managers[key] = mgr
    return mgr


def set_database_manager(db: DatabaseManager | None) -> None:
    """Inject a manager for all callers, or reset with None.

    A non-None ``db`` becomes the override returned to every caller (test
    injection). ``None`` clears the override and the per-category cache, so the
    next get_database_manager() rebuilds managers on demand.

    Engines are NOT cleared. They are shared per database and a manager handed
    out before the reset may still hold one, so disposing here would close a
    pool still in use. Rebuilt managers pick the same engine back up, which is
    what sharing means.
    """
    global _override, _managers
    _override = db
    _managers = {}
