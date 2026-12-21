"""
Core Constants
> ExNodeFactory - Shared constants for all ExNode types

Values that are defined by the ExNode architecture (not by any specific
device) live here.  Device-specific constants belong in the device's own
``constants.py`` (e.g. ``centrifuge/constants.py``).
"""

from __future__ import annotations

# =============================================================================
# Execution States
#
# The six-state model is fundamental to every ExNode.  The canonical
# representation is the ``ExecutionState`` enum in ``core.base``, but
# drivers that use integer IDs can import these for convenience.
# =============================================================================

STATE_DISCONNECTED = 0
STATE_IDLE = 1
STATE_READY = 2
STATE_RUNNING = 3
STATE_ERROR = 4
STATE_E_STOP = 5

STATE_NAMES = {
    STATE_DISCONNECTED: "DISCONNECTED",
    STATE_IDLE: "IDLE",
    STATE_READY: "READY",
    STATE_RUNNING: "RUNNING",
    STATE_ERROR: "ERROR",
    STATE_E_STOP: "E_STOP",
}


# =============================================================================
# ExecutionState → DB Device Status Mapping
#
# Maps the ExecutionState enum values (strings) to the DB-safe status
# strings accepted by the ``devices.status`` column constraint.
# Used by StatusManager.on_state_change().
# =============================================================================

DB_STATUS_READY = "ready"
DB_STATUS_IDLE = "idle"
DB_STATUS_OPERATIONAL = "operational"
#: "offline", not "disconnected": the lab's devices.status rejects the latter
#: and already has a word for the state. Our own schema permits both, so this
#: value works against either database.
DB_STATUS_DISCONNECTED = "offline"
DB_STATUS_ERROR = "error"

EXECUTION_STATE_TO_DB_STATUS = {
    "DISCONNECTED": DB_STATUS_DISCONNECTED,
    "IDLE": DB_STATUS_IDLE,
    "READY": DB_STATUS_READY,
    "RUNNING": DB_STATUS_OPERATIONAL,
    "ERROR": DB_STATUS_ERROR,
    "E_STOP": DB_STATUS_ERROR,
}


# =============================================================================
# Resource Status Strings
#
# Used in the ``storage_locations.status`` column by any ExNode type
# that tracks physical resources (slots, positions, chambers, etc.).
# =============================================================================

STATUS_OCCUPIED = "occupied"
STATUS_AVAILABLE = "available"


# =============================================================================
# Task Types
#
# The DB ``tasks.type`` column is constrained to these values
# (see ``01_example_schema.sql`` CONSTRAINT valid_task_type).
# =============================================================================

TASK_TYPE_MANUAL_COMMAND = "manual_command"
TASK_TYPE_MOVEMENT = "movement"
TASK_TYPE_TRANSFER = "transfer"

VALID_TASK_TYPES = frozenset(
    {
        TASK_TYPE_MANUAL_COMMAND,
        TASK_TYPE_MOVEMENT,
        TASK_TYPE_TRANSFER,
    }
)


# =============================================================================
# Task Statuses
#
# The DB ``tasks.status`` column is constrained to these values
# (see ``01_example_schema.sql`` CONSTRAINT valid_task_status).
# =============================================================================

TASK_STATUS_PENDING = "pending"
TASK_STATUS_RUNNING = "running"
TASK_STATUS_COMPLETED = "completed"
TASK_STATUS_FAILED = "failed"
TASK_STATUS_CANCELLED = "cancelled"

VALID_TASK_STATUSES = frozenset(
    {
        TASK_STATUS_PENDING,
        TASK_STATUS_RUNNING,
        TASK_STATUS_COMPLETED,
        TASK_STATUS_FAILED,
        TASK_STATUS_CANCELLED,
    }
)


# =============================================================================
# Shared operator-facing error messages
#
# Common across ExNode Types — defined once here so each service does not
# duplicate the literal (SonarQube S1192).
# =============================================================================

ERR_NOT_CONNECTED = "Not connected. Call initialize() first."
ERR_RESOURCE_MANAGER_NOT_INITIALIZED = "Resource manager not initialized"
