"""
Constants for the Incubator ExNode Type
> ExNodeFactory

Values for the Inheco Scila (four drawers, heating only), the machine this
type's drivers serve.
"""

from __future__ import annotations

from dataclasses import dataclass

from execution_node.core.constants import (  # noqa: F401 — intentional re-exports
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
    STATUS_AVAILABLE,
    STATUS_OCCUPIED,
    TASK_TYPE_MANUAL_COMMAND,
    TASK_TYPE_MOVEMENT,
)

# Initialize / connect
TIMEOUT_INITIALIZE = 30.0
TIMEOUT_INITIALIZE_GUARD = 35.0

# Disconnect
TIMEOUT_DISCONNECT = 15.0

# Emergency stop / abort / acknowledge_error
TIMEOUT_EMERGENCY = 15.0

# Scila-specific
TIMEOUT_SET_TEMPERATURE = 30.0
TIMEOUT_SET_TEMPERATURE_GUARD = 45.0

TIMEOUT_STOP_TEMPERATURE_CONTROL = 15.0
TIMEOUT_STOP_TEMPERATURE_CONTROL_GUARD = 20.0

# Maintenance opens every drawer and then powers the Scila off. Sized at two
# drawer opens rather than four: the device runs it as one sequence, but how long
# that takes has not been measured on the bench. The guard also covers the
# disconnect that always follows (up to 10 s on PLR_inheco), so a command that
# times out still gets its session torn down inside the guard.
TIMEOUT_MAINTENANCE = 120.0
TIMEOUT_MAINTENANCE_GUARD = 145.0

# Drawer guards leave headroom above the command timeout for the door-status
# probes the driver runs before and after the move.
TIMEOUT_OPEN_DRAWER = 60.0
TIMEOUT_OPEN_DRAWER_GUARD = 105.0

TIMEOUT_CLOSE_DRAWER = 60.0
TIMEOUT_CLOSE_DRAWER_GUARD = 105.0

TIMEOUT_READ_ENVIRONMENT = 5.0
# A read is three SiLA round trips (temperature, setpoint, control state), so
# the guard covers more than a single command.
TIMEOUT_READ_ENVIRONMENT_GUARD = 15.0


# Default driver timeout (used in DeviceDriverBase.__init__)
TIMEOUT_DRIVER_DEFAULT = 30.0


# Profile auto-mapping. Scila connects over TCP — set scila_ip via the SCILA_IP
# env var, or extend this (or the driver) to map profile names to static IPs
# if the lab runs multiple Scilas.
DRIVER_DEFAULT_PROFILES = {
    "mock": "default",
    "PLR_inheco": "default",
}


TASK_TYPE_MAP = {
    "initialize": TASK_TYPE_MANUAL_COMMAND,
    "disconnect": TASK_TYPE_MANUAL_COMMAND,
    "stop": TASK_TYPE_MANUAL_COMMAND,
    "emergency_stop": TASK_TYPE_MANUAL_COMMAND,
    "release_e_stop": TASK_TYPE_MANUAL_COMMAND,
    "set_temperature": TASK_TYPE_MANUAL_COMMAND,
    "stop_temperature_control": TASK_TYPE_MANUAL_COMMAND,
    "maintenance": TASK_TYPE_MOVEMENT,
    "open_drawer": TASK_TYPE_MOVEMENT,
    "close_drawer": TASK_TYPE_MOVEMENT,
    "read_environment": TASK_TYPE_MANUAL_COMMAND,
}


# Temperature setpoint bounds (M-IN1). The only bound used to live on the REST
# Pydantic model (-20..80 C), so every non-REST caller -- the MCP adapter calls
# service.set_temperature directly -- reached the hardware unchecked.
#
# Figures are the Scila's published range, "5 K above ambient to +45 C" at an
# operating ambient of +15..+32 C:
#   * 45 C is the instrument maximum.
#   * The floor is ambient-relative because the Scila HEATS ONLY -- it has no
#     active cooling. 20 C is the best case (minimum 15 C ambient + 5 K); below
#     that the setpoint is simply unreachable and the chamber drifts to ambient
#     while the device still reports the setpoint it was given.
#
# Rejected, never clamped: silently coercing a setpoint would run the experiment
# at a temperature nobody asked for and report success.
MIN_SETPOINT_C = 20.0
MAX_SETPOINT_C = 45.0


@dataclass(frozen=True)
class SetpointRange:
    """A temperature range one machine can actually hold, with the why.

    Per-DRIVER rather than per-type, because the figures above are the Scila's
    and the reasoning behind them is the Scila's physics. A driver for a machine
    with a different range declares its own, so it is never judged against the
    Scila's limits or rejected with an explanation about a device it is not.

    ``reason`` is operator-facing: it goes into the rejection message, because
    "20-45 C" alone does not tell someone why 18 C is unreachable.
    """

    min_c: float
    max_c: float
    reason: str = ""

    def contains(self, celsius: float) -> bool:
        return self.min_c <= celsius <= self.max_c


#: Inheco Scila. The default for this ExNode Type -- see MIN/MAX_SETPOINT_C above.
SCILA_SETPOINT_RANGE = SetpointRange(
    min_c=MIN_SETPOINT_C,
    max_c=MAX_SETPOINT_C,
    reason=(
        f"The Scila heats only, so a setpoint below {MIN_SETPOINT_C} C is unreachable "
        "and the chamber would drift to ambient while still reporting this setpoint."
    ),
)

# Bounds for the REST request model. It validates before dispatch and cannot
# know which driver is connected, so it uses the Scila's range; the per-driver
# check in the service is the authoritative one.
SETPOINT_MODEL_MIN_C = SCILA_SETPOINT_RANGE.min_c
SETPOINT_MODEL_MAX_C = SCILA_SETPOINT_RANGE.max_c

# Sensor stream
SENSOR_POLL_INTERVAL_S = 10.0
SENSOR_SOURCE_NAME = "incubator_sensor"

# Connection-loss watchdog (H-IN5). An incubation runs for hours with no traffic
# between operations, so a TCP link can die and leave the ExNode reporting READY
# indefinitely -- the caller only finds out when the next drawer command fails,
# possibly hours later and possibly with cells in the machine.
#: Consecutive FAILED sensor reads before the link is declared lost. Reads that
#: never ran (executor busy) do not count, so this is genuinely consecutive
#: failures of a read that reached the driver. At SENSOR_POLL_INTERVAL_S=10s,
#: three of them is ~30s of a dead link before acting -- long enough to ride out
#: one blip, short enough to matter.
CONNECTION_LOSS_THRESHOLD = 3
#: Reconnect attempts before giving up and leaving the node in ERROR.
RECONNECT_MAX_RETRIES = 3
RECONNECT_RETRY_DELAY_S = 5.0


# storage_locations.status value for a drawer reserved for a specific plate
# (core defines STATUS_OCCUPIED/STATUS_AVAILABLE; reserved is incubator-local).
STATUS_RESERVED = "reserved"


# Climate fields cached for poll-friendly endpoints (status / access_state).
# Live SiLA queries are serialized on the driver; hammering them from UI polls
# would starve unit operations such as set_temperature.
CLIMATE_CACHE_KEYS = (
    "temperature_c",
    "setpoint_c",
    "temperature_control_enabled",
    "device_state",
    # Atmosphere (H-IN2). Present only on drivers that can read the gas/water
    # subsystem; absent keys mean "not monitored", NOT "healthy".
    "co2_flow",
    "co2_flow_state",
    "liquid_level",
    "liquid_level_state",
    "valves",
    "atmosphere_alarms",
)

# Atmosphere polling (H-IN2). Three extra asynchronous round trips, each waiting
# on a SiLA callback, so they run on a slower cadence than the temperature read:
# gas supply and reservoir level change over hours, and the executor they share
# is the same one drawer operations need.
#: Poll atmosphere every Nth sensor tick. 6 x SENSOR_POLL_INTERVAL_S = ~60s.
ATMOSPHERE_POLL_EVERY = 6

# =============================================================================
# Connection-loss recovery policy
#
# docs/SENSOR_PIPELINE.md forbids sensor logic from acting on the device: sensors
# observe, and sensor-triggered ACTIONS belong to workflow-level logic outside the
# ExNode. The connection-loss watchdog straddles that line, so the two halves are
# kept apart and only one of them is an action:
#
#   REPORTING (always on, not an action) -- stop advertising READY, mark the
#   device ERROR. This is the node describing ITSELF truthfully, not commanding
#   hardware. Suppressing it is what H-IN5 was: a node answering READY over a
#   dead socket for hours while a scheduler dispatched work into nothing.
#
#   RECOVERING (an action, hence this switch) -- re-initialise the driver. This is
#   the one sensor-triggered action the ExNode performs on itself, and it exists
#   because an unattended device that heals is worth more than one that waits for
#   a human. Set False for strict conformance: the node then reports the fault and
#   waits for an explicit reconnect from an operator or a workflow.
# =============================================================================
AUTO_RECONNECT_ON_CONNECTION_LOSS = True


# Telemetry publishing (separate cadence from polling). The cache backs a
# 2-second UI, so it is polled often; a telemetry consumer needs nothing like
# that rate, and the broker may be remote. 6 x SENSOR_POLL_INTERVAL_S = ~60s.
MQTT_PUBLISH_EVERY = 6


# Resources — 4 drawers, one plate per drawer
DRAWER_COUNT = 4
DRAWER_1 = "drawer_1"
DRAWER_2 = "drawer_2"
DRAWER_3 = "drawer_3"
DRAWER_4 = "drawer_4"

DRAWER_ID_TO_RESOURCE = {
    1: DRAWER_1,
    2: DRAWER_2,
    3: DRAWER_3,
    4: DRAWER_4,
}

DEFAULT_RESOURCES = [
    {"location_number": 1, "location_name": DRAWER_1},
    {"location_number": 2, "location_name": DRAWER_2},
    {"location_number": 3, "location_name": DRAWER_3},
    {"location_number": 4, "location_name": DRAWER_4},
]

NAME_TO_LOCATION_NUMBER = {r["location_name"]: r["location_number"] for r in DEFAULT_RESOURCES}
