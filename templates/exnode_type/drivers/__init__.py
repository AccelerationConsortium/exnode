"""
Drivers for {EXNODE_NAME}
> ExNodeFactory Template

Driver registry and implementations.
- Register each driver with register_driver(name, driver_class).
- Service layer uses get_driver_class(name) to obtain the driver class.

TODO: Replace {EXNODE_NAME} with your device name.
TODO: Add your hardware driver module(s) and register_driver("real_hw", RealDriver).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..primitives import DeviceDriverBase

_log = logging.getLogger(__name__)

_DRIVER_REGISTRY: dict[str, type[DeviceDriverBase]] = {}


def register_driver(name: str, driver_class: type[DeviceDriverBase]) -> None:
    """Register a driver class with a name."""
    _DRIVER_REGISTRY[name] = driver_class


def get_driver_class(name: str) -> type[DeviceDriverBase]:
    """
    Get a driver class by name.
    Raises ValueError if name is not registered.
    """
    if name not in _DRIVER_REGISTRY:
        available = list(_DRIVER_REGISTRY.keys())
        raise ValueError(f"Unknown driver: {name}. Available: {available}")
    return _DRIVER_REGISTRY[name]


def list_drivers() -> list[str]:
    """Return list of registered driver names."""
    return list(_DRIVER_REGISTRY.keys())


def resolve_driver(
    device_config: dict[str, Any] | None = None,
    explicit_driver: str | None = None,
) -> str:
    """Decide which driver a connect uses.

    Priority:
      1. ``explicit_driver``: an operator's choice for this connect
      2. ``device_config['driver']``: the deployment's own answer, from the row
      3. ``mock``: WARNED, because for a real instrument it is the wrong answer

    A mock accepts every command and touches no hardware, so a node that falls
    back to one quietly reports READY, completes unit operations and writes
    healthy task rows while the instrument does nothing. A device row with no
    ``configuration.driver`` is a misconfiguration, and the warning is what
    makes it findable. Never extend this with a guess from the device type.
    """
    if explicit_driver:
        return explicit_driver
    if isinstance(device_config, dict) and device_config.get("driver"):
        return str(device_config["driver"])
    _log.warning(
        "{EXNODE_NAME}: no driver requested and the device row has no "
        "configuration.driver; falling back to 'mock'. Real hardware will NOT be "
        "driven. Set configuration -> 'driver' on the device row."
    )
    return "mock"


# Import mock so it self-registers
from . import mock

__all__ = ["get_driver_class", "list_drivers", "register_driver", "resolve_driver"]
