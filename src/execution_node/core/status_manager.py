"""
Status Manager
> ExNodeFactory Core

ExNode-scoped device status helper that syncs the in-process execution state
to the `devices.status` column in the database via DatabaseManager.

Status lifecycle:
    "ready"         — device registered in DB, driver not yet initialised
    "idle"          — driver initialised, connected, waiting for commands
    "operational"   — currently executing an operation
    "disconnected"  — driver explicitly stopped / hardware released
    "error"         — fault condition requiring operator attention

Transitions:
    API starts          → ready
    initialize begins   → ready       (connecting phase)
    initialize done     → idle
    any op begins       → operational
    any op done         → idle
    disconnect done     → disconnected
    any exception       → error

The manager is best-effort: DB failures are logged (WARNING) and never raised.
"""

from __future__ import annotations

import logging

from .constants import (
    DB_STATUS_DISCONNECTED,
    DB_STATUS_ERROR,
    DB_STATUS_IDLE,
    DB_STATUS_OPERATIONAL,
    DB_STATUS_READY,
    EXECUTION_STATE_TO_DB_STATUS,
)
from .database import get_database_manager

_log = logging.getLogger(__name__)


class StatusManager:
    """Sync device execution state to the DB devices.status column."""

    def __init__(self, *, device_category: str, source_name: str) -> None:
        self.device_category = device_category
        self.source_name = source_name
        self._current: str | None = None

    def _db(self):
        return get_database_manager(
            device_category=self.device_category,
            source_name=self.source_name,
        )

    def set(self, status: str, device_id: int | None = None) -> bool:
        """Push a new status to the DB. Returns True on success."""
        db = self._db()
        if not db.is_available:
            return False
        ok = db.update_device_status(status, device_id=device_id)
        if ok:
            self._current = status
            target = device_id if device_id is not None else db.device_id
            _log.debug("Device status → %s (device_id=%s)", status, target)
        return ok

    @property
    def current(self) -> str | None:
        return self._current

    # Convenience helpers
    def ready(self, device_id: int | None = None) -> bool:
        return self.set(DB_STATUS_READY, device_id=device_id)

    def idle(self, device_id: int | None = None) -> bool:
        return self.set(DB_STATUS_IDLE, device_id=device_id)

    def operational(self, device_id: int | None = None) -> bool:
        return self.set(DB_STATUS_OPERATIONAL, device_id=device_id)

    def disconnected(self, device_id: int | None = None) -> bool:
        return self.set(DB_STATUS_DISCONNECTED, device_id=device_id)

    def error(self, device_id: int | None = None) -> bool:
        return self.set(DB_STATUS_ERROR, device_id=device_id)

    # ------------------------------------------------------------------
    # ExecutionState → DB status mapping (used by ExecutionNodeBase._set_state)
    # ------------------------------------------------------------------

    def on_state_change(self, new_state) -> bool:
        """Called by ExecutionNodeBase._set_state on every transition.

        Maps the ExecutionState enum to a DB-safe status string and pushes it.
        """
        db_status = EXECUTION_STATE_TO_DB_STATUS.get(new_state.value)
        if db_status is None:
            _log.warning("No DB status mapping for ExecutionState.%s", new_state.name)
            return False
        return self.set(db_status)

    # Legacy aliases kept for compatibility
    def connecting(self) -> bool:
        return self.ready()

    def busy(self) -> bool:
        return self.operational()
