"""
Centrifuge Constants
> ExNodeFactory - Single source of truth for centrifuge configuration values

Generic ExNode constants (execution states, resource statuses, task types)
are imported from ``execution_node.core.constants`` and re-exported here
so that centrifuge modules only need one import source.

Centrifuge-specific values (timeouts, resource names, driver defaults)
are defined here.
"""

from __future__ import annotations

# =============================================================================
# Re-export generic ExNode constants from core
# =============================================================================
from execution_node.core.constants import (  # noqa: F401 — intentional re-exports
    # Execution states (integer IDs used by drivers)
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
    STATUS_AVAILABLE,
    # Resource status strings (storage_locations.status column)
    STATUS_OCCUPIED,
    # Task types (tasks.type column)
    TASK_TYPE_MANUAL_COMMAND,
    TASK_TYPE_MOVEMENT,
    TASK_TYPE_TRANSFER,
)

#: The devices.category this ExNode Type serves. Discovery and the Prefect flow's
#: device lookup match it through core.database.categories_for, so a lab that
#: files its centrifuges under another word adds an alias there, not here.
DEVICE_CATEGORY = "centrifuge"

# =============================================================================
# Resource Names (centrifuge-specific)
# =============================================================================

#: Matches the name the lab's databases use for a handoff point. Slots are
#: addressed by name, so this and the storage_locations row change together.
TRANSFER_STATION = "Transfer-Station"
PLATE_1 = "plate_1"
PLATE_2 = "plate_2"

# Map bucket numbers (1, 2) to resource names
BUCKET_TO_RESOURCE = {1: PLATE_1, 2: PLATE_2}

# Resource definitions with location_number for DB storage_locations table
DEFAULT_RESOURCES = [
    {"location_number": 0, "location_name": TRANSFER_STATION},
    {"location_number": 1, "location_name": PLATE_1},
    {"location_number": 2, "location_name": PLATE_2},
]

# Reverse lookup: resource name → location_number
NAME_TO_LOCATION_NUMBER = {r["location_name"]: r["location_number"] for r in DEFAULT_RESOURCES}


# =============================================================================
# Bucket Limits
# =============================================================================

MIN_BUCKET = 1
MAX_BUCKET = 2


# =============================================================================
# Timeout Defaults (seconds)
#
# Each UO has two timeout values:
#   - TIMEOUT_<OP>        : the *user-facing* default passed to the driver
#   - TIMEOUT_<OP>_GUARD  : the @unit_operation decorator timeout, which must
#                           be >= the user-facing timeout to allow the driver
#                           to finish before the decorator kills the operation
# =============================================================================

# Initialize / connect
TIMEOUT_INITIALIZE = 60.0
TIMEOUT_INITIALIZE_GUARD = 65.0

# Disconnect / stop / abort / acknowledge_error
TIMEOUT_DISCONNECT = 15.0
TIMEOUT_EMERGENCY = 15.0

# Home / park
TIMEOUT_HOME = 60.0
TIMEOUT_HOME_GUARD = 65.0
TIMEOUT_PARK = 30.0
TIMEOUT_PARK_GUARD = 35.0

# Door operations
TIMEOUT_DOOR = 30.0
TIMEOUT_DOOR_GUARD = 35.0

# Plate load / unload  (driver opens door → transfer → close door)
TIMEOUT_PLATE_TRANSFER = 180.0
TIMEOUT_PLATE_TRANSFER_GUARD = 480.0

# Spin
TIMEOUT_SPIN = 300.0
TIMEOUT_SPIN_GUARD = 300.0  # Also caps driver wait time

# Extra margin added to spin time_seconds to allow for loader phases
SPIN_TIME_MARGIN = 180.0

# Default driver timeout (used in CentrifugeDriverBase.__init__)
TIMEOUT_DRIVER_DEFAULT = 30.0


# =============================================================================
# Driver Defaults
# =============================================================================

# Profile auto-mapping: when the user requests "default", these are used instead
DRIVER_DEFAULT_PROFILES = {
    "mock": "default",
}


# =============================================================================
# Task Type Mapping (centrifuge-specific)
#
# Maps internal operation names to the DB-allowed task types.
# Values must be members of VALID_TASK_TYPES (from core.constants).
# =============================================================================

TASK_TYPE_MAP = {
    "initialize": TASK_TYPE_MANUAL_COMMAND,
    "disconnect": TASK_TYPE_MANUAL_COMMAND,
    "home": TASK_TYPE_MOVEMENT,
    "park": TASK_TYPE_MOVEMENT,
    "door_open": TASK_TYPE_MANUAL_COMMAND,
    "door_close": TASK_TYPE_MANUAL_COMMAND,
    "load_plate": TASK_TYPE_MOVEMENT,
    "unload_plate": TASK_TYPE_MOVEMENT,
    "spin": TASK_TYPE_MANUAL_COMMAND,
    "spin_cycle": TASK_TYPE_MANUAL_COMMAND,
    "stop_spin": TASK_TYPE_MANUAL_COMMAND,
    "stop": TASK_TYPE_MANUAL_COMMAND,
    "emergency_stop": TASK_TYPE_MANUAL_COMMAND,
    "release_e_stop": TASK_TYPE_MANUAL_COMMAND,
}
