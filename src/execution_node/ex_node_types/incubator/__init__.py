"""
ExNode Type: Incubator
> ExNodeFactory

Ships with one real driver, the Inheco SCILA through the open-source pylabrobot
backend (``PLR_inheco``), and a ``mock`` that simulates it. Another incubator
model is a new DRIVER under this type, not a new ExNode Type.

``UNIT_OPERATIONS`` below is what this type can do. A driver whose machine lacks
some of it declares the exceptions in ``UNSUPPORTED_OPERATIONS``; the service
enforces them for every caller and ``/incubator/status`` publishes the surviving
set, so a client is only ever offered operations the connected hardware has.
"""

from __future__ import annotations

from .constants import (
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
    TIMEOUT_CLOSE_DRAWER_GUARD,
    TIMEOUT_DISCONNECT,
    TIMEOUT_EMERGENCY,
    TIMEOUT_INITIALIZE_GUARD,
    TIMEOUT_MAINTENANCE_GUARD,
    TIMEOUT_OPEN_DRAWER_GUARD,
    TIMEOUT_READ_ENVIRONMENT_GUARD,
    TIMEOUT_SET_TEMPERATURE_GUARD,
    TIMEOUT_STOP_TEMPERATURE_CONTROL_GUARD,
)

EXNODE_TYPE_NAME = "incubator"
EXNODE_DISPLAY_NAME = "Incubator"
EXNODE_TYPE_VERSION = "0.1.0"

DEVICE_ROLES = {
    "primary": {
        "description": "Inheco Scila incubator controlled by this ExNode",
        "required": True,
        "categories": ["incubator"],
    },
}

UNIT_OPERATIONS = {
    "initialize": {
        "description": "Initialize and connect to the Scila incubator",
        "priority": "P1",
        "timeout_s": TIMEOUT_INITIALIZE_GUARD,
        "parameters": {
            "profile": {"type": "str", "default": "default"},
        },
    },
    "disconnect": {
        "description": "Disconnect from the incubator",
        "priority": "P1",
        "timeout_s": TIMEOUT_DISCONNECT,
        "parameters": {},
    },
    "set_temperature": {
        "description": "Set incubator temperature setpoint",
        "priority": "P1",
        "timeout_s": TIMEOUT_SET_TEMPERATURE_GUARD,
        "parameters": {
            "celsius": {"type": "float"},
        },
    },
    "stop_temperature_control": {
        "description": "Disable heating/cooling while keeping the connection",
        "priority": "P1",
        "timeout_s": TIMEOUT_STOP_TEMPERATURE_CONTROL_GUARD,
        "parameters": {},
    },
    "maintenance": {
        "description": "Open every drawer, then power the Scila off (ends the session)",
        "priority": "P1",
        "timeout_s": TIMEOUT_MAINTENANCE_GUARD,
        "parameters": {},
    },
    "open_drawer": {
        "description": "Open a drawer to accept/release a plate",
        "priority": "P1",
        "timeout_s": TIMEOUT_OPEN_DRAWER_GUARD,
        "parameters": {
            "drawer_id": {"type": "int"},
        },
    },
    "close_drawer": {
        "description": "Close a drawer by 1-based id (must be the open one)",
        "priority": "P1",
        "timeout_s": TIMEOUT_CLOSE_DRAWER_GUARD,
        "parameters": {
            "drawer_id": {"type": "int"},
        },
    },
    "read_environment": {
        "description": "Read current temperature (manual / on-demand)",
        "priority": "P1",
        "timeout_s": TIMEOUT_READ_ENVIRONMENT_GUARD,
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
    "release_e_stop": {
        "description": (
            "Clear software emergency latch after stop: drop driver session so "
            "Connect can attach a fresh driver instance"
        ),
        "priority": "P1",
        "timeout_s": TIMEOUT_EMERGENCY,
        "parameters": {},
    },
}

EXECUTION_STATES = STATE_NAMES

AVAILABLE_DRIVERS = ["mock"]

from . import drivers, service
from .primitives import IncubatorDriverBase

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
    "EXNODE_TYPE_NAME",
    "EXNODE_TYPE_VERSION",
    "STATE_DISCONNECTED",
    "STATE_ERROR",
    "STATE_E_STOP",
    "STATE_IDLE",
    "STATE_READY",
    "STATE_RUNNING",
    "UNIT_OPERATIONS",
    "IncubatorDriverBase",
    "drivers",
    "service",
]
