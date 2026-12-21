"""
Centrifuge Drivers
> ExNodeFactory - Hardware-specific driver implementations

This module provides driver implementations for various centrifuge models.
Each driver implements the CentrifugeDriverBase interface.

Available Drivers:
  - mock: Mock driver for testing without hardware

Driver Selection:
  The service layer selects the appropriate driver based on:
  1. An explicitly requested driver
  2. The 'driver' field in devices.configuration JSONB -- the normal path
  3. Fallback to 'mock', which is logged as a warning (see resolve_driver)

The driver a device uses is a DEPLOYMENT fact, so it lives on the device row and
nowhere else -- the same rule that keeps serial ports and IPs out of code. A
hardcoded device_type -> driver table used to sit here as an extra fallback; it
was removed once every seeded row named its driver explicitly, because a table
that silently supplies a default is the wrong place to keep one: it also masks a
row that simply forgot, and the mask is what makes the failure quiet.

Example database configuration:
  INSERT INTO device_types (name, category) VALUES ('MyCentrifuge', 'centrifuge');
  INSERT INTO devices (name, device_type_id, configuration) VALUES
    ('centrifuge-1', 1, '{"driver": "mock", "profile": "default"}');
"""

import logging
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from ..primitives import CentrifugeDriverBase

_log = logging.getLogger(__name__)

# Driver registry - maps driver names to driver classes
_DRIVER_REGISTRY: dict[str, type["CentrifugeDriverBase"]] = {}


def register_driver(name: str, driver_class: type["CentrifugeDriverBase"]) -> None:
    """Register a driver class with a name."""
    _DRIVER_REGISTRY[name] = driver_class


def get_driver_class(name: str) -> type["CentrifugeDriverBase"]:
    """
    Get a driver class by name.

    Args:
        name: Driver name (e.g., 'mock')

    Returns:
        Driver class

    Raises:
        ValueError: If driver name is not registered
    """
    if name not in _DRIVER_REGISTRY:
        available = list(_DRIVER_REGISTRY.keys())
        raise ValueError(f"Unknown driver: {name}. Available: {available}")
    return _DRIVER_REGISTRY[name]


def resolve_driver(
    device_type_name: str | None = None,
    device_config: dict | None = None,
    explicit_driver: str | None = None,
    warn_on_fallback: bool = True,
) -> str:
    """
    Resolve which driver to use based on available information.

    Priority order:
    1. Explicit driver parameter (if provided)
    2. 'driver' field in device configuration JSONB
    3. 'mock' -- WARNED, because for a real centrifuge it is the wrong answer

    ``device_type_name`` is accepted for call-site compatibility and used only to
    make that warning identify the device; it no longer selects a driver.

    The fallback is loud on purpose. Falling back to mock silently is the worst
    failure this function can produce: the node connects, reports healthy and
    spins nothing, which looks like success from every direction except the
    centrifuge itself. A row missing ``configuration.driver`` is a
    misconfiguration, and the log line is what turns it into one someone can find.

    Args:
        device_type_name: Device type name from device_types.name (for logging)
        device_config: Device configuration dict from devices.configuration
        explicit_driver: Explicitly specified driver name
        warn_on_fallback: Log the mock fallback. Leave True on any path that is
            about to DRIVE the device; pass False where a caller is merely
            reporting which driver would be used (the device listing in api.py
            resolves every row on every poll, and warning there would bury the
            connect-time warning in noise).

    Returns:
        Driver name to use
    """
    # 1. Explicit driver takes priority
    if explicit_driver:
        return explicit_driver

    # 2. Check device configuration JSONB -- the deployment's own answer
    if device_config and isinstance(device_config, dict) and device_config.get("driver"):
        return str(device_config["driver"])

    # 3. Nothing said which driver to use.
    if warn_on_fallback:
        _log.warning(
            "Centrifuge device (type=%s) has no configuration.driver; falling back to "
            "'mock'. Real hardware will NOT be driven. Set the driver on the device "
            "row, e.g. configuration -> 'driver' = '<your_driver>'.",
            device_type_name or "unknown",
        )
    return "mock"


def list_drivers() -> list[str]:
    """List all registered driver names."""
    return list(_DRIVER_REGISTRY.keys())


# Import drivers to trigger registration. A hardware driver whose vendor library is
# optional should be imported under contextlib.suppress(ImportError) so the mock
# driver always stays available.
from . import mock

__all__ = [
    "get_driver_class",
    "list_drivers",
    "register_driver",
    "resolve_driver",
]
