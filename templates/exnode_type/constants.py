"""
Constants for {EXNODE_NAME}
> ExNodeFactory Template

Single source of truth for device-specific configuration values.
Generic ExNode constants (execution states, resource statuses, task types)
are imported from ``execution_node.core.constants`` and re-exported here
so that all modules in this package only need one import source.

TODO: Replace {EXNODE_NAME} / {exnode_name} with your device name.
TODO: Add device-specific timeout values, resource names, etc.
"""

from __future__ import annotations

# =============================================================================
# Re-export generic ExNode constants from core
# =============================================================================
from execution_node.core.constants import (  # noqa: F401 -- intentional re-exports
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

# =============================================================================
# Device Category
# =============================================================================

#: The ``device_types.category`` value of this type's rows. Discovery, the
#: device-row lookup and every manager filter on it, so it must be a value the
#: target database accepts. When the lab's word differs from the package name
#: (it files a liquid handler under ``sample_handling``), add the mapping in the same
#: change to ``CATEGORY_SYNONYMS`` in core/database.py and to the two UI maps in
#: ui/src/lib/exnodeTypes.ts and ui/src/lib/exnodeDeviceCategories.ts.
DEVICE_CATEGORY = "{exnode_name}"

# =============================================================================
# Timeout Defaults (seconds)
#
# Each UO has two timeout values:
#   - TIMEOUT_<OP>        : the *user-facing* default passed to the driver
#   - TIMEOUT_<OP>_GUARD  : the @unit_operation decorator timeout, which must
#                           be >= the user-facing timeout to allow the driver
#                           to finish before the decorator kills the operation
#
# TODO: Adjust these values for your device's actual operation durations.
# =============================================================================

# Initialize / connect
TIMEOUT_INITIALIZE = 30.0
TIMEOUT_INITIALIZE_GUARD = 35.0

# Disconnect
TIMEOUT_DISCONNECT = 15.0

# Emergency stop / abort / acknowledge_error
TIMEOUT_EMERGENCY = 15.0

# Home / park (TODO: adjust or remove for non-motion devices)
TIMEOUT_HOME = 30.0
TIMEOUT_HOME_GUARD = 35.0
TIMEOUT_PARK = 30.0
TIMEOUT_PARK_GUARD = 35.0

# Default driver timeout (used in DeviceDriverBase.__init__)
TIMEOUT_DRIVER_DEFAULT = 30.0


# =============================================================================
# Sensor Stream — OPTIONAL, DELETE IF THE DEVICE HAS NO STREAM
#
# Only needed if you keep the sensor block in service.py.
# See docs/SENSOR_PIPELINE.md.
# =============================================================================

# Seconds between background reads. Set it from how fast the value actually
# changes, not from how fast a UI refreshes -- the UI reads the cache, not the
# device. Temperature over minutes: 10s. Joint positions: 1s.
# SENSOR_POLL_INTERVAL_S = 10.0

# Executor budget for ONE reading. Deliberately short: exceeding it means the
# executor is busy with a unit operation, which is a SKIP, not an error. If one
# reading needs several device round trips, this must cover ALL of them, because
# they belong in a single dispatch.
# SENSOR_READ_TIMEOUT_S = 2.0

# Consecutive REAL read failures before the link is declared lost. Reads that
# never ran (executor busy) do not count. 3 rides out a blip without leaving a
# dead link unnoticed for long.
# CONNECTION_LOSS_THRESHOLD = 3


# =============================================================================
# Driver Defaults
# =============================================================================

# Profile auto-mapping: when the user requests "default", use these instead
# TODO: Add entries for your hardware drivers
DRIVER_DEFAULT_PROFILES = {
    "mock": "default",
}


# =============================================================================
# Task Type Mapping
#
# Maps internal operation names to the DB-allowed task types.
# Values must be members of VALID_TASK_TYPES (from core.constants).
#
# TODO: Add entries for your device-specific operations.
# =============================================================================

TASK_TYPE_MAP = {
    "initialize": TASK_TYPE_MANUAL_COMMAND,
    "disconnect": TASK_TYPE_MANUAL_COMMAND,
    "home": TASK_TYPE_MOVEMENT,
    "park": TASK_TYPE_MOVEMENT,
    "stop": TASK_TYPE_MANUAL_COMMAND,
    "emergency_stop": TASK_TYPE_MANUAL_COMMAND,
    "release_e_stop": TASK_TYPE_MANUAL_COMMAND,
    "abort": TASK_TYPE_MANUAL_COMMAND,
    "acknowledge_error": TASK_TYPE_MANUAL_COMMAND,
    # TODO: Add your device-specific operations, e.g.:
    # "spin":         TASK_TYPE_MANUAL_COMMAND,
    # "load_plate":   TASK_TYPE_MOVEMENT,
    # "transfer":     TASK_TYPE_TRANSFER,
}


# =============================================================================
# Resource Names (optional — only if your device has named positions/slots)
# =============================================================================

# TODO: Define resource names if your device tracks physical positions.
# A slot where another ExNode hands a plate over is named "Transfer-Station" on
# every machine, so peers find it by the same name. Resource managers look slots
# up by name: change the constant and its storage_locations row together.
#
# Example for a centrifuge:
#   TRANSFER_STATION = "Transfer-Station"
#   PLATE_1 = "plate_1"
#   PLATE_2 = "plate_2"
#   BUCKET_TO_RESOURCE = {1: PLATE_1, 2: PLATE_2}
#   DEFAULT_RESOURCES = [
#       {"location_number": 0, "location_name": TRANSFER_STATION},
#       {"location_number": 1, "location_name": PLATE_1},
#       {"location_number": 2, "location_name": PLATE_2},
#   ]
#   NAME_TO_LOCATION_NUMBER = {r["location_name"]: r["location_number"] for r in DEFAULT_RESOURCES}
