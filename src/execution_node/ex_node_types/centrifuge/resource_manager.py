"""
Centrifuge Resource Manager
> ExNodeFactory - Tracks occupancy of centrifuge positions

Manages three physical resources on a plate-loading centrifuge:
  - Transfer-Station: Handoff point where a robot places/picks plates
  - plate_1: Bucket 1 inside the centrifuge rotor
  - plate_2: Bucket 2 inside the centrifuge rotor

Validation rules enforced before operations:
  - load_plate(bucket=N)  : Transfer-Station must be occupied, plate_N must be empty
  - unload_plate(bucket=N): plate_N must be occupied, Transfer-Station must be empty
  - spin                  : both plate_1 AND plate_2 must be occupied

State transitions applied after successful operations:
  - load_plate(bucket=N)  : Transfer-Station → empty, plate_N → occupied
  - unload_plate(bucket=N): plate_N → empty, Transfer-Station → occupied

External updates (called by robot or orchestrator):
  - occupy(resource, plate_id)  : marks resource as occupied
  - release(resource)           : marks resource as empty

Works with or without a database connection:
  - With DB: reads/writes storage_locations table, survives restarts
  - Without DB: falls back to in-memory dict, resets on restart
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from sqlalchemy import text

from execution_node.core.database import get_database_manager
from execution_node.core.errors import OperationRejected

_log = logging.getLogger(__name__)

from .constants import (
    BUCKET_TO_RESOURCE,
    DEFAULT_RESOURCES,
    NAME_TO_LOCATION_NUMBER,
    PLATE_1,
    PLATE_2,
    STATUS_AVAILABLE,
    STATUS_OCCUPIED,
    TRANSFER_STATION,
)


class ResourceConflictError(OperationRejected):
    """Raised when an operation violates a resource occupancy constraint.

    A rejection, not a fault: the occupancy check runs before the hardware is
    touched, so the device is unaffected and must not be latched to ``error``
    (M-CF3). Still a ``RuntimeError`` by inheritance, so existing callers are
    unaffected.
    """


class CentrifugeResourceManager:
    """Tracks and validates centrifuge resource occupancy.

    Thread-safe: all public methods are guarded by a lock.
    """

    def __init__(self, device_id: int | None = None):
        self._device_id = device_id
        self._lock = threading.Lock()

        # In-memory state — always authoritative at runtime
        # Dict[resource_name, entry] -- see _entry() for the one shape used everywhere
        self._state: dict[str, dict[str, Any]] = {}

        # Try to hydrate from DB; fall back to empty defaults
        self._db_available = False
        self._engine = None
        self._init_state()

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    @property
    def device_id(self) -> int | None:
        """The DB device row this session is bound to.

        Public because callers outside the ExNode Type need it -- core's
        driver_sessions resolves which device rows have a live driver -- and they
        were reaching through ``_device_id`` to get it.
        """
        return self._device_id

    @staticmethod
    def _entry(
        is_occupied: bool,
        occupied_by: int | None = None,
        plate_barcode: str | None = None,
    ) -> dict[str, Any]:
        """Build a resource entry -- the single shape every code path must produce.

        Entries used to be built inline at ten call sites, and only two of them
        included ``plate_barcode``. The ragged shape meant ``_persist`` read
        ``state.get("plate_barcode")`` as None on the other eight and blanked the
        column, silently losing the barcode on every load (L8). An empty resource
        carries no plate identity, so both fields clear together.
        """
        return {
            "is_occupied": is_occupied,
            "occupied_by": occupied_by if is_occupied else None,
            "plate_barcode": plate_barcode if is_occupied else None,
        }

    def _init_state(self) -> None:
        """Load resource state from the database, or seed defaults."""
        if self._device_id is not None:
            try:
                db = get_database_manager(
                    device_category="centrifuge", source_name="centrifuge_resource_mgr"
                )
                if db.is_available:
                    self._engine = db.engine
                    self._db_available = True
                    self._ensure_resources_seeded()
                    self._load_from_db()
                    _log.info(
                        "Resource manager initialised from database (device_id=%s)", self._device_id
                    )
                    return
            except Exception as exc:
                _log.warning("Could not load resources from DB, using in-memory defaults: %s", exc)

        # Fallback: in-memory defaults (all empty)
        for res in DEFAULT_RESOURCES:
            self._state[res["location_name"]] = self._entry(False)
        _log.info("Resource manager initialised with in-memory defaults")

    def _ensure_resources_seeded(self) -> None:
        """Insert default storage_locations rows if they don't exist yet."""
        with self._engine.begin() as conn:
            for res in DEFAULT_RESOURCES:
                conn.execute(
                    text("""
                    INSERT INTO storage_locations (device_id, location_number, location_name,
                    status)
                    VALUES (:device_id, :location_number, :location_name, 'available')
                    ON CONFLICT (device_id, location_number) DO NOTHING
                """),
                    {
                        "device_id": self._device_id,
                        "location_number": res["location_number"],
                        "location_name": res["location_name"],
                    },
                )

    def _fetch_rows(self) -> list[Any]:
        """Read the device's ``storage_locations`` rows. Does no locking.

        Split from ``_apply_rows`` so a refresh can do its I/O without holding
        ``_lock``: a query is slow relative to a dict update, and blocking every
        other reader on the database round-trip is not worth the tidier code.
        """
        with self._engine.connect() as conn:
            return conn.execute(
                text("""
                SELECT location_name, status, plate_id, plate_barcode
                FROM storage_locations
                WHERE device_id = :device_id
                ORDER BY location_number
            """),
                {"device_id": self._device_id},
            ).fetchall()

    def _apply_rows(self, rows: list[Any]) -> None:
        """Copy fetched rows into ``_state``. Caller holds ``_lock`` if needed."""
        for row in rows:
            location_name = row[0]
            if location_name in NAME_TO_LOCATION_NUMBER:
                self._state[location_name] = self._entry(row[1] == STATUS_OCCUPIED, row[2], row[3])

    def _load_from_db(self) -> None:
        """Read current state from storage_locations table."""
        self._apply_rows(self._fetch_rows())

    def refresh_from_db(self) -> bool:
        """Re-read occupancy from ``storage_locations`` into memory. (M-CF-RESOURCE-STALE)

        In-memory state is authoritative for reads, and deliberately so: status
        is polled every few seconds and must not put a query on the database for
        every poll. But "authoritative" was being paid for with staleness that
        had no upper bound -- ``_load_from_db`` ran only from ``_init_state``, so
        the only hydrate happened in ``__init__`` and the object is built once
        per ``service.initialize()``. A plate placed and recorded DURING a
        session, by anything other than this ExNode, stayed invisible until the
        next connect. Cross-ExNode handoff therefore worked only if the handoff
        preceded connect.

        So: refresh on demand, at the points where a stale answer causes physical
        harm rather than a stale number on a panel. Best-effort by design -- a
        database blip must not block an operation that in-memory state can still
        validate -- so this reports whether it refreshed instead of raising.

        Returns True if state was re-read, False if there was nothing to read
        from or the read failed.
        """
        if not self._db_available:
            return False
        try:
            rows = self._fetch_rows()
            with self._lock:
                self._apply_rows(rows)
            return True
        except Exception as exc:
            # Keep the last known state: it is the best answer available, and the
            # validator that called this will still apply its rules to it.
            _log.warning(
                "Could not refresh centrifuge occupancy from the database (%s); "
                "validating against the last known state instead",
                exc,
            )
            return False

    def _persist(self, resource_name: str) -> None:
        """Write a single resource's state back to storage_locations."""
        if not self._db_available:
            return
        try:
            state = self._state[resource_name]
            location_number = NAME_TO_LOCATION_NUMBER[resource_name]
            with self._engine.begin() as conn:
                result = conn.execute(
                    text("""
                    UPDATE storage_locations
                    SET status = :status,
                        plate_id = :plate_id,
                        plate_barcode = :plate_barcode
                    WHERE device_id = :device_id AND location_number = :location_number
                """),
                    {
                        "device_id": self._device_id,
                        "location_number": location_number,
                        "status": STATUS_OCCUPIED if state["is_occupied"] else STATUS_AVAILABLE,
                        "plate_id": state["occupied_by"],
                        "plate_barcode": state.get("plate_barcode"),
                    },
                )
            if result.rowcount == 0:
                _log.warning(
                    "Failed to persist resource %s: no storage_locations row "
                    "(device_id=%s, location_number=%s) — occupancy NOT saved.",
                    resource_name,
                    self._device_id,
                    location_number,
                )
        except Exception as exc:
            _log.warning("Failed to persist resource state for %s: %s", resource_name, exc)

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def get_all(self) -> dict[str, dict[str, Any]]:
        """Return a snapshot of all resource states."""
        with self._lock:
            return {k: dict(v) for k, v in self._state.items()}

    def get(self, resource_name: str) -> dict[str, Any]:
        """Return the state of a single resource."""
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            return dict(self._state[resource_name])

    def is_occupied(self, resource_name: str) -> bool:
        """Check if a resource is currently occupied."""
        return self.get(resource_name)["is_occupied"]

    # ------------------------------------------------------------------
    # External updates (called by robot / orchestrator)
    # ------------------------------------------------------------------

    def occupy(self, resource_name: str, occupied_by: int | None = None) -> dict[str, Any]:
        """Mark a resource as occupied (e.g. robot placed a plate on transfer station).

        Args:
            resource_name: Resource to occupy ('Transfer-Station', 'plate_1', 'plate_2')
            occupied_by: Optional plate_id (integer reference)

        Raises ResourceConflictError if already occupied.
        """
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            if self._state[resource_name]["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot occupy '{resource_name}': already occupied"
                    + (
                        f" by plate_id={self._state[resource_name]['occupied_by']}"
                        if self._state[resource_name]["occupied_by"]
                        else ""
                    )
                )
            self._state[resource_name] = self._entry(True, occupied_by)
            self._persist(resource_name)
            _log.info("Resource '%s' occupied (plate_id=%s)", resource_name, occupied_by)
            return dict(self._state[resource_name])

    def release(self, resource_name: str) -> dict[str, Any]:
        """Mark a resource as empty (e.g. robot picked plate from transfer station).

        Raises ResourceConflictError if already empty.
        """
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            if not self._state[resource_name]["is_occupied"]:
                raise ResourceConflictError(f"Cannot release '{resource_name}': already empty")
            self._state[resource_name] = self._entry(False)
            self._persist(resource_name)
            _log.info("Resource '%s' released", resource_name)
            return dict(self._state[resource_name])

    def force_set(
        self,
        resource_name: str,
        is_occupied: bool,
        occupied_by: int | None = None,
        plate_barcode: str | None = None,
    ) -> dict[str, Any]:
        """Force-set resource state without validation (for recovery / manual override)."""
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            self._state[resource_name] = self._entry(is_occupied, occupied_by, plate_barcode)
            self._persist(resource_name)
            _log.info(
                "Resource '%s' force-set: occupied=%s, plate_id=%s, barcode=%s",
                resource_name,
                is_occupied,
                occupied_by,
                plate_barcode,
            )
            return dict(self._state[resource_name])

    def reset_all(self) -> dict[str, dict[str, Any]]:
        """Reset all resources to empty (for recovery)."""
        with self._lock:
            for name in self._state:
                self._state[name] = self._entry(False)
                self._persist(name)
            _log.info("All resources reset to empty")
            return {k: dict(v) for k, v in self._state.items()}

    # ------------------------------------------------------------------
    # Operation validation
    # ------------------------------------------------------------------

    def validate_load(self, bucket_number: int) -> None:
        """Validate preconditions for load_plate.

        Rules:
          - Transfer-Station must be occupied (plate is there to load)
          - target plate slot must be empty (nowhere to put it otherwise)

        Raises ResourceConflictError on violation.
        """
        resource_name = BUCKET_TO_RESOURCE.get(bucket_number)
        if resource_name is None:
            raise ValueError(f"Invalid bucket number: {bucket_number}")

        # Another ExNode may have put a plate on the transfer station since this
        # manager was built. Outside the lock: refresh_from_db takes it itself,
        # and the gap between the two is harmless because the executor serializes
        # operations -- the point here is freshness, not atomicity.
        self.refresh_from_db()

        with self._lock:
            ts = self._state[TRANSFER_STATION]
            slot = self._state[resource_name]

            if not ts["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot load plate into {resource_name}: Transfer-Station is empty — "
                    "place a plate on the transfer station first"
                )
            if slot["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot load plate into {resource_name}: already occupied"
                    + (f" by plate_id={slot['occupied_by']}" if slot["occupied_by"] else "")
                    + " — unload it first"
                )

    def validate_unload(self, bucket_number: int) -> None:
        """Validate preconditions for unload_plate.

        Rules:
          - target plate slot must be occupied (there must be a plate to unload)
          - Transfer-Station must be empty (need somewhere to put the plate)

        Raises ResourceConflictError on violation.
        """
        resource_name = BUCKET_TO_RESOURCE.get(bucket_number)
        if resource_name is None:
            raise ValueError(f"Invalid bucket number: {bucket_number}")

        # A peer may have cleared the transfer station since the last read.
        self.refresh_from_db()

        with self._lock:
            ts = self._state[TRANSFER_STATION]
            slot = self._state[resource_name]

            if not slot["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot unload from {resource_name}: it is empty — nothing to unload"
                )
            if ts["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot unload from {resource_name}: Transfer-Station is occupied"
                    + (f" by plate_id={ts['occupied_by']}" if ts["occupied_by"] else "")
                    + " — pick the plate from transfer station first"
                )

    def validate_spin(self) -> None:
        """Validate preconditions for spin.

        Rules:
          - SpinCycle (load from transfer → spin → unload): plate_1 empty, plate_2 occupied,
            Transfer-Station occupied (that plate is loaded into plate_1 during the cycle, so
            both buckets are loaded while spinning — required to keep the rotor balanced)
          - In-place spin (plates already in both buckets): plate_1 and plate_2 occupied

        Note: this is a logical balance guard only — it ensures both buckets will hold a plate
        during the spin. It cannot detect two plates of unequal mass; typical loaders have no
        at-rest balance sensor and only trip an imbalance fault during spin ramp-up.

        Raises ResourceConflictError on violation.
        """
        # This one guards the rotor. Spinning against stale occupancy is how a
        # single plate reaches full speed and trips an imbalance fault.
        self.refresh_from_db()

        with self._lock:
            p1 = self._state[PLATE_1]
            p2 = self._state[PLATE_2]
            ts = self._state[TRANSFER_STATION]

            if p1["is_occupied"] and p2["is_occupied"]:
                return
            if p1["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot spin: {PLATE_1} is already occupied — only plate 2 should be occupied "
                    "for spin as spin will load and unload plate 1 as part of the flow"
                )
            if not p2["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot spin: {PLATE_2} is empty — Bucket 2 must be loaded before spinning"
                )
            if not ts["is_occupied"]:
                raise ResourceConflictError(
                    f"Cannot spin: {PLATE_1} is empty and {TRANSFER_STATION} has no plate to load "
                    "into it "
                    f"— the rotor would spin a single plate and trip an imbalance fault. "
                    f"Place a counterbalance plate on the transfer station (or load both buckets) "
                    "before spinning."
                )

    # ------------------------------------------------------------------
    # State transitions (called after successful hardware operations)
    # ------------------------------------------------------------------

    def apply_load(self, bucket_number: int) -> None:
        """Apply state transition after a successful load_plate.

        Transfer-Station → empty, plate_N → occupied (inherits plate identity).
        """
        resource_name = BUCKET_TO_RESOURCE.get(bucket_number)
        if resource_name is None:
            raise ValueError(f"Invalid bucket number: {bucket_number}")

        with self._lock:
            source = self._state[TRANSFER_STATION]
            plate_id = source.get("occupied_by")
            barcode = source.get("plate_barcode")
            self._state[TRANSFER_STATION] = self._entry(False)
            self._state[resource_name] = self._entry(True, plate_id, barcode)
            self._persist(TRANSFER_STATION)
            self._persist(resource_name)
            _log.info(
                "Load applied: Transfer-Station → empty, %s → occupied (plate_id=%s)",
                resource_name,
                plate_id,
            )

    def apply_unload(self, bucket_number: int) -> None:
        """Apply state transition after a successful unload_plate.

        plate_N → empty, Transfer-Station → occupied (inherits plate identity).
        """
        resource_name = BUCKET_TO_RESOURCE.get(bucket_number)
        if resource_name is None:
            raise ValueError(f"Invalid bucket number: {bucket_number}")

        with self._lock:
            source = self._state[resource_name]
            plate_id = source.get("occupied_by")
            barcode = source.get("plate_barcode")
            self._state[resource_name] = self._entry(False)
            self._state[TRANSFER_STATION] = self._entry(True, plate_id, barcode)
            self._persist(resource_name)
            self._persist(TRANSFER_STATION)
            _log.info(
                "Unload applied: %s → empty, Transfer-Station → occupied (plate_id=%s)",
                resource_name,
                plate_id,
            )
