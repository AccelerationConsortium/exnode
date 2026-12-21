"""
Incubator Resource Manager
> ExNodeFactory

Tracks occupancy and per-plate reservations of the Scila's four drawers.

Works with or without a database connection:
  - With DB: reads/writes the storage_locations table, survives restarts.
  - Without DB: falls back to an in-memory dict, resets on restart.

Modeled on CentrifugeResourceManager.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from sqlalchemy import text

from execution_node.core.database import get_database_manager

from .constants import (
    DEFAULT_RESOURCES,
    DRAWER_ID_TO_RESOURCE,
    NAME_TO_LOCATION_NUMBER,
    STATUS_AVAILABLE,
    STATUS_OCCUPIED,
    STATUS_RESERVED,
)

_log = logging.getLogger(__name__)

_ROWS_SQL = (
    "SELECT location_name, status, plate_id, plate_barcode, reserved_plate_id "
    "FROM storage_locations WHERE device_id = :device_id"
)

_PERSIST_SQL = (
    "UPDATE storage_locations "
    "SET status = :status, "
    "    plate_id = :plate_id, "
    "    plate_barcode = :plate_barcode, "
    "    reserved_plate_id = :reserved_plate_id "
    "WHERE device_id = :device_id "
    "AND location_name = :location_name "
    "AND location_number = :location_number"
)


class ResourceConflictError(RuntimeError):
    """Raised when an operation violates a resource occupancy constraint."""


class IncubatorResourceManager:
    """Tracks and validates incubator drawer occupancy. Thread-safe."""

    def __init__(self, device_id: int | None = None):
        self._device_id = device_id
        self._lock = threading.Lock()
        self._state: dict[str, dict[str, Any]] = {}
        self._db_available = False
        self._engine = None
        self._init_state()

    # ------------------------------------------------------------------
    # Init / hydration
    # ------------------------------------------------------------------

    @property
    def device_id(self) -> int | None:
        """The DB device row this session is bound to.

        Public because callers outside the ExNode Type need it -- core's
        driver_sessions resolves which device rows have a live driver -- and they
        were reaching through ``_device_id`` to get it.
        """
        return self._device_id

    def _init_state(self) -> None:
        # Seed in-memory state from the drawer list first — always have a valid dict.
        for resource in DEFAULT_RESOURCES:
            self._state[resource["location_name"]] = {
                "is_occupied": False,
                "occupied_by": None,
                "reserved_for": None,
            }

        db = get_database_manager(
            device_category="incubator", source_name="incubator_resource_manager"
        )
        if not db.is_available or self._device_id is None:
            _log.info(
                "Incubator resource manager: DB unavailable or device_id unknown; in-memory only"
            )
            return

        self._engine = db.engine
        try:
            # Create the drawer rows if they don't exist yet, so occupancy always
            # has a row to persist to (matches the centrifuge: no manual
            # seed step, no persisting to nothing).
            self._ensure_resources_seeded()
            rows = self._fetch_rows()
        except Exception as exc:
            # A genuine DB error (e.g. unreachable) degrades to in-memory tracking.
            _log.warning("Incubator resource manager: DB hydrate failed: %s", exc)
            return

        self._apply_rows(rows)
        self._db_available = True

    def _fetch_rows(self) -> list[Any]:
        """Read the device's ``storage_locations`` rows. Does no locking.

        Split from ``_apply_rows`` so a refresh can do its I/O without holding
        ``_lock`` (see ``refresh_from_db``).
        """
        with self._engine.connect() as conn:
            return conn.execute(text(_ROWS_SQL), {"device_id": self._device_id}).fetchall()

    def _apply_rows(self, rows: list[Any]) -> None:
        """Copy fetched rows into ``_state``. Caller holds ``_lock`` if needed."""
        for name, status, plate_id, plate_barcode, reserved_plate_id in rows:
            if name in self._state:
                self._state[name] = {
                    "is_occupied": status == STATUS_OCCUPIED,
                    "occupied_by": plate_id,
                    "plate_barcode": plate_barcode,
                    "reserved_for": reserved_plate_id,
                }

    def refresh_from_db(self) -> bool:
        """Re-read occupancy from ``storage_locations``. (M-CF-RESOURCE-STALE)

        The incubator had the same construction-time-only hydrate as the
        centrifuge: this state was loaded once, in ``_init_state``, and the
        manager is built once per session. A plate recorded by another ExNode
        mid-session stayed invisible until the next connect.

        Reads stay in-memory (status is polled, and must not query per poll);
        this refreshes at the points where a stale answer costs something
        physical. Best-effort: a database blip must not block an operation that
        in-memory state can still validate, so it reports rather than raises.
        """
        if not self._db_available:
            return False
        try:
            rows = self._fetch_rows()
            with self._lock:
                self._apply_rows(rows)
            return True
        except Exception as exc:
            _log.warning(
                "Could not refresh incubator occupancy from the database (%s); "
                "validating against the last known state instead",
                exc,
            )
            return False

    def _ensure_resources_seeded(self) -> None:
        """Insert the drawers' ``storage_locations`` rows if absent (idempotent)."""
        with self._engine.begin() as conn:
            for resource in DEFAULT_RESOURCES:
                conn.execute(
                    text(
                        "INSERT INTO storage_locations "
                        "(device_id, location_number, location_name, status) "
                        "VALUES (:device_id, :location_number, :location_name, :status) "
                        "ON CONFLICT (device_id, location_number) DO NOTHING"
                    ),
                    {
                        "device_id": self._device_id,
                        "location_number": resource["location_number"],
                        "location_name": resource["location_name"],
                        "status": STATUS_AVAILABLE,
                    },
                )

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    @staticmethod
    def _status_for(entry: dict[str, Any]) -> str:
        """Derived status. Occupied beats Reserved beats Available."""
        if entry.get("is_occupied"):
            return STATUS_OCCUPIED
        if entry.get("reserved_for") is not None:
            return STATUS_RESERVED
        return STATUS_AVAILABLE

    def get_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                name: {**dict(state), "status": self._status_for(state)}
                for name, state in self._state.items()
            }

    def is_occupied(self, resource_name: str) -> bool:
        with self._lock:
            return self._state[resource_name]["is_occupied"]

    def status_of(self, resource_name: str) -> str:
        with self._lock:
            return self._status_for(self._state[resource_name])

    def _plate_reserved_elsewhere(
        self, plate_id: Any, exclude_resource: str | None = None
    ) -> str | None:
        """Return the resource name another drawer reserves this plate for, else None.

        Caller must hold ``self._lock``. Enforces one-drawer-per-plate (Req 5).
        """
        if plate_id is None:
            return None
        for name, state in self._state.items():
            if name == exclude_resource:
                continue
            if state.get("reserved_for") == plate_id:
                return name
        return None

    def _resolve_drawer(self, drawer_id: int) -> str:
        if drawer_id not in DRAWER_ID_TO_RESOURCE:
            raise ValueError(
                f"Unknown drawer_id={drawer_id}; valid: {sorted(DRAWER_ID_TO_RESOURCE)}"
            )
        return DRAWER_ID_TO_RESOURCE[drawer_id]

    # ------------------------------------------------------------------
    # Mutations (validate + apply)
    # ------------------------------------------------------------------

    def occupy(self, resource_name: str, occupied_by: str | None = None) -> None:
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            if self._state[resource_name]["is_occupied"]:
                raise ResourceConflictError(f"Resource {resource_name} already occupied")
            # In-place so a standing reservation (reserved_for) is preserved.
            self._state[resource_name]["is_occupied"] = True
            self._state[resource_name]["occupied_by"] = occupied_by
            self._persist(resource_name)

    def release(self, resource_name: str) -> None:
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            # Clear occupancy but keep the reservation — the drawer stays
            # dedicated to its reserved plate until explicitly unreserved.
            self._state[resource_name]["is_occupied"] = False
            self._state[resource_name]["occupied_by"] = None
            self._persist(resource_name)

    def force_set(
        self,
        resource_name: str,
        is_occupied: bool,
        occupied_by: int | str | None = None,
        plate_barcode: str | None = None,
    ) -> bool:
        """Manually settle a slot. Returns whether the change reached the DB.

        A plate has both an id and a barcode, and ``storage_locations`` has a
        column for each, so ``plate_barcode`` is its own parameter rather than
        something inferred from ``occupied_by``'s type. Clearing a slot clears
        both -- leaving a barcode behind on an empty slot would leave the next
        reader believing a plate is still there.

        The return value matters here more than anywhere else: this is the one
        entry point whose whole purpose is an operator correcting the record by
        hand. Reporting success for a write that never landed would tell them
        the inventory is fixed when the table a scheduler reads still disagrees.
        """
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            entry = self._state[resource_name]
            entry["is_occupied"] = is_occupied
            entry["occupied_by"] = occupied_by if is_occupied else None
            if is_occupied:
                # An explicit barcode wins; otherwise keep whatever is already
                # recorded (e.g. hydrated from the DB or read off the device).
                if plate_barcode is not None:
                    entry["plate_barcode"] = plate_barcode
            else:
                entry["plate_barcode"] = None
            return self._persist(resource_name)

    def reset(self) -> None:
        with self._lock:
            for name in list(self._state.keys()):
                # Full reset clears occupancy and reservation.
                self._state[name] = {
                    "is_occupied": False,
                    "occupied_by": None,
                    "reserved_for": None,
                }
                self._persist(name)

    # ------------------------------------------------------------------
    # Reservation (per-drawer plate dedication)
    # ------------------------------------------------------------------

    def reserve(self, resource_name: str, plate_id: Any) -> None:
        """Reserve a drawer for a specific plate_id.

        Rejects if the plate is already reserved for another drawer (Req 5),
        or if this drawer is already reserved for a *different* plate (Req 4).
        """
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            if plate_id is None:
                raise ValueError("reserve requires a plate_id")
            other = self._plate_reserved_elsewhere(plate_id, resource_name)
            if other is not None:
                raise ResourceConflictError(f"plate_id={plate_id} is already reserved for {other}")
            current = self._state[resource_name].get("reserved_for")
            if current is not None and current != plate_id:
                raise ResourceConflictError(
                    f"{resource_name} already reserved for plate_id={current}; "
                    "unreserve it first"
                )
            self._state[resource_name]["reserved_for"] = plate_id
            self._persist(resource_name)

    def unreserve(self, resource_name: str) -> None:
        """Clear a drawer's reservation. Occupancy is left untouched."""
        with self._lock:
            if resource_name not in self._state:
                raise ValueError(f"Unknown resource: {resource_name}")
            self._state[resource_name]["reserved_for"] = None
            self._persist(resource_name)

    # ------------------------------------------------------------------
    # Validate / apply hooks for drawer UOs
    # ------------------------------------------------------------------

    def validate_open_drawer(
        self,
        drawer_id: int,
        reserved: bool = False,
        plate_id: Any | None = None,
    ) -> None:
        """Opening is always allowed; only the reservation request is validated.

        ``reserved=True`` requires a plate_id, the plate must not be reserved for
        another drawer (Req 5), and this drawer must not already be reserved for a
        different plate (Req 4). ``reserved=False`` just clears any reservation, so
        nothing to validate.
        """
        resource = self._resolve_drawer(drawer_id)
        if not reserved:
            return
        if plate_id is None:
            raise ValueError("reserved=True requires a plate_id")
        # Req 4/5 are conflict rules about OTHER drawers and other plates, so a
        # stale read is exactly what lets a double reservation through. Outside
        # the lock: refresh_from_db takes it itself. (M-CF-RESOURCE-STALE)
        self.refresh_from_db()
        with self._lock:
            other = self._plate_reserved_elsewhere(plate_id, resource)
            if other is not None:
                raise ResourceConflictError(f"plate_id={plate_id} is already reserved for {other}")
            current = self._state[resource].get("reserved_for")
            if current is not None and current != plate_id:
                raise ResourceConflictError(
                    f"Drawer {drawer_id} ({resource}) already reserved for "
                    f"plate_id={current}; unreserve it first"
                )

    def apply_open_drawer(
        self,
        drawer_id: int,
        reserved: bool = False,
        plate_id: Any | None = None,
    ) -> None:
        """Set or clear the drawer's reservation per the open request.

        reserved=True  → reserve drawer for plate_id (status → Reserved if empty).
        reserved=False → clear the reservation; occupancy is left untouched, so an
                         occupied drawer stays Occupied (Req 2).
        """
        resource = self._resolve_drawer(drawer_id)
        if reserved:
            self.reserve(resource, plate_id)
        else:
            self.unreserve(resource)

    def reservation_of_drawer(self, drawer_id: int) -> Any | None:
        """The plate this drawer is currently reserved for, or None.

        Read before an open commits its reservation so the commit can be undone
        if the drawer never physically moves. (M-IN3)
        """
        resource = self._resolve_drawer(drawer_id)
        with self._lock:
            return self._state[resource].get("reserved_for")

    def restore_drawer_reservation(self, drawer_id: int, plate_id: Any | None) -> None:
        """Put a drawer's reservation back to a value it already held.

        Deliberately not ``reserve``/``unreserve``: this is an undo, so it must
        not re-run the Req 4/5 conflict checks. Those passed when the value was
        first accepted, and re-validating an undo could refuse to roll back --
        leaving exactly the divergence the rollback exists to repair. (M-IN3)
        """
        resource = self._resolve_drawer(drawer_id)
        with self._lock:
            self._state[resource]["reserved_for"] = plate_id
            self._persist(resource)

    def validate_close_drawer(
        self,
        drawer_id: int | None = None,
        plate_id: Any | None = None,
    ) -> None:
        """Validate the plate the close will leave in the drawer (Req 6).

        ``plate_id`` is the drawer's contents *after* closing: ``None`` means empty
        (unload) and needs no validation; a plate id means load, allowed only into a
        drawer that isn't already occupied by a *different* plate (to swap, unload
        first) and that doesn't conflict with a reservation (a reserved drawer
        accepts only its reserved plate; a plate reserved for another drawer can't be
        loaded here).

        Fail closed: if a plate is being loaded but the open drawer is unknown
        (``drawer_id is None`` — e.g. a failed pre-close probe), the load cannot be
        validated, so refuse it rather than let the caller commit occupancy to an
        unvalidated drawer.
        """
        if plate_id is None:
            return
        if drawer_id is None:
            raise ResourceConflictError(
                f"Cannot load plate_id={plate_id}: the open drawer could not be "
                "determined, so the load cannot be validated."
            )
        resource = self._resolve_drawer(drawer_id)
        # A load is committed occupancy; judging it against a session-old view of
        # the drawer is how two plates end up recorded in one. (M-CF-RESOURCE-STALE)
        self.refresh_from_db()
        with self._lock:
            entry = self._state[resource]
            if entry["is_occupied"] and entry.get("occupied_by") != plate_id:
                raise ResourceConflictError(
                    f"Drawer {drawer_id} is already occupied by "
                    f"plate_id={entry.get('occupied_by')}; unload it first (close with "
                    "an empty plate id) to change the plate."
                )
            reserved_for = entry.get("reserved_for")
            if reserved_for is not None:
                if plate_id != reserved_for:
                    raise ResourceConflictError(
                        f"Drawer {drawer_id} is reserved for plate_id={reserved_for}; "
                        f"cannot load plate_id={plate_id}"
                    )
            else:
                other = self._plate_reserved_elsewhere(plate_id, resource)
                if other is not None:
                    raise ResourceConflictError(
                        f"plate_id={plate_id} is reserved for {other}; "
                        f"cannot load it into drawer {drawer_id}"
                    )

    def apply_close_drawer(
        self,
        drawer_id: int,
        plate_id: Any | None = None,
    ) -> None:
        """Set the drawer's occupancy from a close (Req 5/6).

        ``plate_id`` is the drawer's contents after closing:
          * a plate id → occupied by that plate (load);
          * ``None`` → empty: unload it if it was occupied, else leave it as-is.

        The reservation is kept either way so the drawer stays dedicated (Req 3).
        """
        resource = self._resolve_drawer(drawer_id)
        with self._lock:
            entry = self._state[resource]
            if plate_id is None:
                if entry["is_occupied"]:
                    entry["is_occupied"] = False
                    entry["occupied_by"] = None
                    self._persist(resource)
                return
            entry["is_occupied"] = True
            entry["occupied_by"] = plate_id
            self._persist(resource)

    # ------------------------------------------------------------------
    # DB persistence
    # ------------------------------------------------------------------

    @staticmethod
    def _occupancy_columns(entry: dict[str, Any]) -> tuple[Any, Any]:
        """Route occupancy to the typed (plate_id, plate_barcode) DB columns.

        ``occupied_by`` holds an int plate id (a drawer load) or a str barcode
        (occupy/force_set); send each to its matching column so a barcode never
        lands in the integer ``plate_id`` column. An empty drawer clears both.

        A slot can legitimately know BOTH -- id 42 with barcode 'PLATE123' -- so
        an explicit ``plate_barcode`` is preferred over a str ``occupied_by``
        rather than one silently shadowing the other.
        """
        if not entry.get("is_occupied"):
            return None, None
        occupied_by = entry.get("occupied_by")
        barcode = entry.get("plate_barcode")
        if isinstance(occupied_by, str):
            return None, barcode or occupied_by
        # An int plate id (or None) → plate_id column; keep any recorded barcode.
        return occupied_by, barcode

    def _persist(self, resource_name: str) -> bool:
        """Write one slot's occupancy to the DB. Returns whether it landed.

        ``True`` when there is no DB to write to -- in-memory tracking is a
        supported mode, not a failure. ``False`` only when a write was attempted
        and did NOT take, which callers surfacing a manual override must report:
        a silent no-op leaves the operator believing they corrected the record
        while ``storage_locations`` still says otherwise, and a scheduler reads
        the table, not this process's memory.
        """
        if not self._db_available or self._engine is None or self._device_id is None:
            return True
        entry = self._state[resource_name]
        status = self._status_for(entry)
        plate_id, plate_barcode = self._occupancy_columns(entry)
        params = {
            "status": status,
            "plate_id": plate_id,
            "plate_barcode": plate_barcode,
            "reserved_plate_id": entry.get("reserved_for"),
            "device_id": self._device_id,
            "location_name": resource_name,
            "location_number": NAME_TO_LOCATION_NUMBER.get(resource_name),
        }
        try:
            with self._engine.begin() as conn:
                result = conn.execute(text(_PERSIST_SQL), params)
            if result.rowcount == 0:
                _log.warning(
                    "Incubator: persist %s changed no rows (device_id=%s, location_number=%s) — "
                    "occupancy NOT saved: no storage_locations row matches BOTH this "
                    "name and this number.",
                    resource_name,
                    self._device_id,
                    params["location_number"],
                )
                return False
        except Exception as exc:
            _log.warning("Incubator: persist %s failed: %s", resource_name, exc)
            return False
        return True
