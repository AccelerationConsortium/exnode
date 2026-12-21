"""
Centrifuge ExNode Type
> ExNodeFactory - Execution Node for Centrifuge Devices

An Execution Node Type for centrifuge devices supporting multiple hardware
implementations through a driver abstraction.

Supported Drivers:
  - mock: Simulator for testing (cross-platform)

Device Roles:
  - centrifuge: The primary centrifuge device

Unit Operations:
  - spin_cycle: Full cycle — load plate 1 from transfer, spin, then unload
  - spin: Standalone rotor spin (reserved for hardware exposing a simple spin)
  - load_plate: Load a plate into a bucket
  - unload_plate: Unload a plate from a bucket
  - door_open: Open centrifuge door to access bucket
  - door_close: Close centrifuge door
  - home: Home all axes
  - park: Move to parking position

This module provides:
  - models.py: Pydantic request/response models for the REST API (shared by adapters)
  - primitives.py: Abstract base class for centrifuge drivers
  - drivers/: Hardware-specific driver implementations
    - mock.py: Mock driver for testing
  - service.py: Unit operation handlers (driver-agnostic)
  - adapters/rest.py: FastAPI REST adapter (REQUIRED for UI)
  - adapters/mcp.py: MCP tools for AI agents

REST API Endpoints (via adapters/rest.py):
  GET  /status
  POST /connect
  POST /disconnect
  POST /stop
  POST /spin
  POST /spin_cycle
  POST /door_open
  POST /door_close
  POST /load_plate
  POST /unload_plate
  POST /home
  POST /park

Driver Selection:
  The driver is selected at connect time based on:
  1. Explicit 'driver' parameter passed to connect()
  2. Device configuration in database (configuration.driver)
  3. Default: 'mock' (for testing without hardware)
"""

from __future__ import annotations

from .constants import (
    MAX_BUCKET,
    # Bucket limits
    MIN_BUCKET,
    # State constants
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
    TIMEOUT_DISCONNECT,
    TIMEOUT_DOOR_GUARD,
    TIMEOUT_EMERGENCY,
    TIMEOUT_HOME_GUARD,
    TIMEOUT_INITIALIZE_GUARD,
    TIMEOUT_PARK_GUARD,
    TIMEOUT_PLATE_TRANSFER_GUARD,
    # Timeout constants (used in UNIT_OPERATIONS metadata below)
    TIMEOUT_SPIN_GUARD,
)

# =============================================================================
# ExNode Type Metadata
# =============================================================================

EXNODE_TYPE_NAME = "centrifuge"
EXNODE_DISPLAY_NAME = "Centrifuge"
EXNODE_TYPE_VERSION = "1.0.0"

# Device roles required by this ExNode Type
DEVICE_ROLES = {
    "centrifuge": {
        "description": "Microplate centrifuge with plate loader",
        "required": True,
        "categories": ["centrifuge", "sample_handling"],
    },
}

# Unit operations exposed by this ExNode Type
# timeout_s values are sourced from constants.py to stay in sync with decorators
UNIT_OPERATIONS = {
    "initialize": {
        "description": "Connect and initialize the centrifuge driver",
        "priority": "P1",
        "timeout_s": TIMEOUT_INITIALIZE_GUARD,
        "parameters": {
            "driver": {"type": "str", "default": None},
            "profile": {"type": "str", "default": "default"},
            "device_id": {"type": "int", "default": None},
        },
    },
    "disconnect": {
        "description": "Disconnect from the centrifuge",
        "priority": "P1",
        "timeout_s": TIMEOUT_DISCONNECT,
        "parameters": {},
    },
    # Standalone rotor spin. Reserved for hardware that exposes a *simple* spin distinct
    # from the compound load/spin/unload cycle below. The mock driver does
    # not support it (see its UNSUPPORTED_OPERATIONS), so it stays hidden in the
    # UI until a brand that offers a true simple spin advertises support for it.
    "spin": {
        "description": "Standalone rotor spin at a set velocity/duration (no plate load/unload)",
        "priority": "P1",
        "timeout_s": TIMEOUT_SPIN_GUARD,
        "parameters": {
            "velocity_percent": {"type": "int", "min": 0, "max": 100, "required": True},
            "time_seconds": {"type": "int", "min": 1, "required": True},
            "accel_percent": {"type": "int", "min": 0, "max": 100, "default": 50},
            "decel_percent": {"type": "int", "min": 0, "max": 100, "default": 50},
        },
    },
    # Compound cycle: load plate 1 from the transfer station, spin, then unload. This is
    # what plate-loading centrifuges typically perform and is the spin op the UI exposes.
    "spin_cycle": {
        "description": "Full spin cycle: load plate 1 from transfer, spin, then unload",
        "priority": "P1",
        "timeout_s": TIMEOUT_SPIN_GUARD,
        "parameters": {
            "velocity_percent": {"type": "int", "min": 0, "max": 100, "required": True},
            "time_seconds": {"type": "int", "min": 1, "required": True},
            "accel_percent": {"type": "int", "min": 0, "max": 100, "default": 50},
            "decel_percent": {"type": "int", "min": 0, "max": 100, "default": 50},
        },
    },
    "load_plate": {
        "description": "Load a plate into the specified bucket",
        "priority": "P1",
        "timeout_s": TIMEOUT_PLATE_TRANSFER_GUARD,
        "parameters": {
            "bucket_number": {"type": "int", "min": MIN_BUCKET, "max": MAX_BUCKET, "default": 1},
            "gripper_offset": {"type": "float", "min": 2.6, "max": 21.1, "default": 8.0},
            "plate_height": {"type": "float", "min": 2.6, "max": 48.3, "default": 15.0},
            "speed": {"type": "int", "min": 0, "max": 2, "default": 0},
            "options": {"type": "int", "min": 0, "max": 7, "default": 0},
        },
    },
    "unload_plate": {
        "description": "Unload a plate from the specified bucket",
        "priority": "P1",
        "timeout_s": TIMEOUT_PLATE_TRANSFER_GUARD,
        "parameters": {
            "bucket_number": {"type": "int", "min": MIN_BUCKET, "max": MAX_BUCKET, "default": 1},
            "gripper_offset": {"type": "float", "min": 2.6, "max": 21.1, "default": 8.0},
            "plate_height": {"type": "float", "min": 2.6, "max": 48.3, "default": 15.0},
            "speed": {"type": "int", "min": 0, "max": 2, "default": 0},
            "options": {"type": "int", "min": 0, "max": 7, "default": 0},
        },
    },
    "door_open": {
        "description": "Open door to access specified bucket",
        "priority": "P1",
        "timeout_s": TIMEOUT_DOOR_GUARD,
        "parameters": {
            "bucket_number": {"type": "int", "min": MIN_BUCKET, "max": MAX_BUCKET, "default": 1},
        },
    },
    "door_close": {
        "description": "Close the centrifuge door",
        "priority": "P1",
        "timeout_s": TIMEOUT_DOOR_GUARD,
        "parameters": {},
    },
    "home": {
        "description": "Home all axes to reference positions",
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
        "priority": "P0",
        "timeout_s": TIMEOUT_EMERGENCY,
        "parameters": {},
    },
    "acknowledge_error": {
        "description": "Acknowledge and clear error state",
        "priority": "P1",
        "timeout_s": TIMEOUT_EMERGENCY,
        "parameters": {},
    },
    "release_e_stop": {
        "description": (
            "Clear software emergency latch after stop: drop driver session so "
            "Connect or switch_driver can attach a fresh driver instance"
        ),
        "priority": "P0",
        "timeout_s": TIMEOUT_EMERGENCY,
        "parameters": {},
    },
}

# Execution states — re-exported from constants for backward compatibility
EXECUTION_STATES = STATE_NAMES

# Available drivers (registered at import time)
AVAILABLE_DRIVERS = ["mock"]

# =============================================================================
# Imports for convenience
# =============================================================================

from . import drivers, service
from .primitives import CentrifugeDriver, CentrifugeDriverBase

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
    "CentrifugeDriver",
    # Classes
    "CentrifugeDriverBase",
    "drivers",
    "service",
]
