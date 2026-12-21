"""
ExNode Type: {EXNODE_NAME}
> ExNodeFactory Template

Use this scaffold for any device type: centrifuge, liquid handler, incubator,
plate reader, etc. Replace placeholders and define your UNIT_OPERATIONS and
driver interface in primitives.py.

TODO: Replace {EXNODE_NAME} with your device name (e.g., "LiquidHandler", "Incubator")
TODO: Update DEVICE_ROLES, UNIT_OPERATIONS, and metadata
TODO: If your device has named positions/slots, add resource_manager.py (see centrifuge for
reference)
"""

from __future__ import annotations

from .constants import (
    # State constants
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
    TIMEOUT_DISCONNECT,
    TIMEOUT_EMERGENCY,
    TIMEOUT_HOME_GUARD,
    # Timeout constants (used in UNIT_OPERATIONS metadata below)
    TIMEOUT_INITIALIZE_GUARD,
    TIMEOUT_PARK_GUARD,
)

# =============================================================================
# ExNode Type Metadata
# =============================================================================

EXNODE_TYPE_NAME = "{exnode_name}"  # TODO: e.g., "centrifuge", "incubator"
EXNODE_DISPLAY_NAME = "{ExNode Name}"  # TODO: e.g., "Centrifuge Loader"
EXNODE_TYPE_VERSION = "0.1.0"

# Device roles required by this ExNode Type
# These are semantic roles, not specific hardware models
DEVICE_ROLES = {
    "primary": {
        "description": "Main device controlled by this ExNode",
        "required": True,
        "categories": ["{category}"],  # TODO: e.g., ["centrifuge", "loader"]
    },
    # TODO: Add additional device roles if needed
    # "gripper": {
    #     "description": "Plate handling gripper",
    #     "required": False,
    #     "categories": ["gripper"],
    # },
}

# Unit operations exposed by this ExNode Type
# timeout_s values are sourced from constants.py to stay in sync with decorators
UNIT_OPERATIONS = {
    "initialize": {
        "description": "Initialize and connect to device",
        "priority": "P1",
        "timeout_s": TIMEOUT_INITIALIZE_GUARD,
        "parameters": {
            "profile": {"type": "str", "default": "default"},
        },
    },
    "disconnect": {
        "description": "Disconnect from the device",
        "priority": "P1",
        "timeout_s": TIMEOUT_DISCONNECT,
        "parameters": {},
    },
    "home": {
        "description": "Home all axes to known positions",
        "priority": "P1",
        "timeout_s": TIMEOUT_HOME_GUARD,
        "parameters": {},
    },
    "park": {
        "description": "Move to safe parking position",
        "priority": "P1",
        "timeout_s": TIMEOUT_PARK_GUARD,
        "parameters": {},
    },
    "abort": {
        "description": "Abort current task and clear error state",
        "priority": "P1",
        "timeout_s": TIMEOUT_EMERGENCY,
        "parameters": {},
    },
    "acknowledge_error": {
        "description": "Acknowledge and clear error state",
        "priority": "P1",
        "timeout_s": TIMEOUT_EMERGENCY,
        "parameters": {},
    },
    # TODO: Add your device-specific unit operations (examples by device type)
    # Centrifuge: "spin_cycle", "door_open", "load_plate", "unload_plate"
    # Liquid handler: "aspirate", "dispense", "transfer", "wash_tips", "prime"
    # Incubator: "set_temperature", "set_co2", "open_door", "close_door"
    # Reader: "read_plate", "set_wavelength"
}

# Execution states — re-exported from constants for backward compatibility
EXECUTION_STATES = STATE_NAMES

# Available drivers (registered at import time)
AVAILABLE_DRIVERS = ["mock"]

# =============================================================================
# Imports for convenience
# =============================================================================

from . import drivers, service
from .primitives import DeviceDriverBase

# Check which drivers are available
try:
    from .drivers import list_drivers

    AVAILABLE_DRIVERS = list_drivers()
except Exception:
    pass

__all__ = [
    "AVAILABLE_DRIVERS",
    "DEVICE_ROLES",
    "EXECUTION_STATES",
    "EXNODE_DISPLAY_NAME",
    # Metadata
    "EXNODE_TYPE_NAME",
    "EXNODE_TYPE_VERSION",
    # State constants
    "STATE_DISCONNECTED",
    "STATE_ERROR",
    "STATE_E_STOP",
    "STATE_IDLE",
    "STATE_READY",
    "STATE_RUNNING",
    "UNIT_OPERATIONS",
    # Classes
    "DeviceDriverBase",
    "drivers",
    "service",
]
