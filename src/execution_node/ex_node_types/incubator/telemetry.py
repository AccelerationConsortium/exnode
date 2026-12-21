"""
Incubator telemetry mapping
> ExNodeFactory - Incubator

Turns this ExNode's climate readings into the shared sensor telemetry
message. Pure functions, no I/O and no broker, so the mapping can be asserted
exactly -- which matters because a renamed key or a changed ``sensor_type`` does
not fail loudly, it just makes a reading disappear from the dashboard.

Two vocabularies meet here, and they do not match:

    this ExNode                     the wire format
    temperature_c                   data["temperature"]
    setpoint_c                      set_points["temperature"]

The ExNode names carry their units because a driver returning "temperature" said
nothing about Celsius. The wire names are fixed by consumers that already exist.
Translating in one place, here, is what keeps both true at once.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from execution_node.core.telemetry import SensorTelemetry, local_ip_address

if TYPE_CHECKING:
    from collections.abc import Mapping

#: ``sensor_type`` per driver -- the field a telemetry consumer routes on.
SENSOR_TYPE_BY_DRIVER = {
    "PLR_inheco": "Scila-Environmental",
    "mock": "Scila-Environmental",
}

#: Fallback for a driver not listed above. Named rather than blank so an
#: unmapped driver is visible in the data instead of publishing as nothing.
DEFAULT_SENSOR_TYPE = "Incubator-Environmental"

#: (reading key, wire key) for measured values.
_MEASURED = (("temperature_c", "temperature"),)

#: (reading key, wire key) for setpoints.
_SETPOINTS = (("setpoint_c", "temperature"),)

#: Reading keys carried as context rather than as measurements. The gas/water
#: subsystem cannot go in ``data`` -- those are strings and alarm lists, not
#: numbers a consumer can chart -- but dropping them would lose the one signal
#: that says a human needs to refill something.
#:
#: ``drawers`` carries occupancy alongside the valve states, because that is what
#: makes the telemetry answer "is there room?" and not only "how warm is it?". It
#: is the Resource Manager's in-memory state -- never a device read.
_METADATA_KEYS = (
    "drawers",
    "temperature_control_enabled",
    "device_state",
    "co2_flow",
    "co2_flow_state",
    "liquid_level",
    "liquid_level_state",
    "valves",
    "atmosphere_alarms",
)


def sensor_type_for(driver_type: str | None) -> str:
    """The ``sensor_type`` a given driver publishes under."""
    if not driver_type:
        return DEFAULT_SENSOR_TYPE
    return SENSOR_TYPE_BY_DRIVER.get(driver_type, DEFAULT_SENSOR_TYPE)


def _numbers(source: Mapping[str, Any], mapping: tuple[tuple[str, str], ...]) -> dict[str, float]:
    """Pull the mapped keys that are present and numeric.

    Absent keys are omitted rather than sent as null: a missing setpoint sent
    as ``"temperature": null`` would invite a consumer to plot it as zero.
    Booleans are excluded because ``bool`` is an ``int`` subclass and would
    otherwise arrive as a measurement of 1.
    """
    values: dict[str, float] = {}
    for reading_key, wire_key in mapping:
        value = source.get(reading_key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        values[wire_key] = float(value)
    return values


def build_climate_telemetry(
    reading: Mapping[str, Any] | None,
    *,
    device_name: str,
    driver_type: str | None,
    location: str | None = None,
    interval_s: int = 60,
) -> SensorTelemetry | None:
    """Build the telemetry message for one climate reading.

    Returns None when there is nothing measurable to send -- a reading with no
    numbers would publish ``data_quality: "invalid"`` and tell a consumer only
    that the ExNode is alive, which the DB log already says.
    """
    if not reading:
        return None
    data = _numbers(reading, _MEASURED)
    if not data:
        return None

    metadata = {key: reading[key] for key in _METADATA_KEYS if reading.get(key) is not None}
    return SensorTelemetry(
        client_id=device_name,
        sensor_type=sensor_type_for(driver_type),
        data=data,
        set_points=_numbers(reading, _SETPOINTS),
        location=location,
        ip_address=local_ip_address(),
        interval_s=interval_s,
        metadata=metadata or None,
    )
