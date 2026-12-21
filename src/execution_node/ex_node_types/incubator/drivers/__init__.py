"""
Drivers for the incubator ExNode Type
> ExNodeFactory

Driver registry and implementations: ``PLR_inheco`` (Inheco Scila through
pylabrobot) and ``mock``. ``DEVICE_TYPE_DRIVERS`` below declares which drivers
may be chosen for a given machine, so a device row is only offered drivers that
can actually drive it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..primitives import IncubatorDriverBase

_DRIVER_REGISTRY: dict[str, type[IncubatorDriverBase]] = {}

# Database device_type name → EVERY driver valid for that machine, real and
# simulated. This map answers "what MAY be chosen for this device", which is not
# the same question as "what should it use by default": the default is
# ``devices.configuration.driver`` on the device row, per deployment, and the DB
# is deliberately the only place it lives (the same rule that keeps device
# addresses out of code). A hardcoded per-type default would be the wrong shape:
# two Scilas can legitimately run different drivers.
#
# Why an allow-list is needed at all: an ExNode Type can serve several machines
# on different transports, and an unfiltered list would let a device be
# "connected" with another machine's driver. Group by MACHINE, and list every
# driver that can drive it.
#
# Keyed on SPECIFIC machine families only. Deliberately no generic "incubator"
# entry: matching is substring-based, so "incubator" would capture almost every
# device type name ("Liconic Incubator", "Some New Incubator") and restrict it to
# whatever that entry listed. Over-restricting locks an operator out of their own
# hardware, which is worse than the permissive fallback -- an unlisted type is
# offered everything, exactly as before this map existed.
DEVICE_TYPE_DRIVERS: dict[str, tuple[str, ...]] = {
    "scila": ("PLR_inheco", "mock"),
    "inheco scila": ("PLR_inheco", "mock"),
}


def register_driver(name: str, driver_class: type[IncubatorDriverBase]) -> None:
    _DRIVER_REGISTRY[name] = driver_class


def get_driver_class(name: str) -> type[IncubatorDriverBase]:
    if name not in _DRIVER_REGISTRY:
        available = list(_DRIVER_REGISTRY.keys())
        raise ValueError(f"Unknown driver: {name}. Available: {available}")
    return _DRIVER_REGISTRY[name]


def declared_drivers_for_device_type(device_type_name: str | None) -> list[str] | None:
    """Registered drivers declared for a RECOGNISED device type, else None.

    ``None`` means "this map has never heard of that machine" -- which is a
    different answer from "no drivers", and the two callers of this need opposite
    handling of it. Offering drivers to CONNECT with must stay permissive and
    fall back to the whole registry (:func:`drivers_for_device_type`), because an
    empty dropdown makes a device row unconnectable. Describing what a device can
    DO must instead report unknown, rather than answer on behalf of a machine it
    cannot identify.

    Filtered against the registry so a mapping entry for a driver that failed to
    import (a missing optional extra) is never offered.
    """
    if not device_type_name:
        return None
    normalized = device_type_name.lower().strip()
    allowed = DEVICE_TYPE_DRIVERS.get(normalized)
    if allowed is None:
        # Only "the key appears in the device type name" -- so 'Inheco Scila 4'
        # still resolves to the Scila drivers. NOT the reverse direction, which
        # would let a one-letter device type match every key by accident.
        for key, drivers in DEVICE_TYPE_DRIVERS.items():
            if key in normalized:
                allowed = drivers
                break
    if allowed is None:
        return None
    registered = set(_DRIVER_REGISTRY)
    return [name for name in allowed if name in registered]


def drivers_for_device_type(device_type_name: str | None) -> list[str]:
    """Registered drivers valid for a device type, in preference order.

    Falls back to EVERY registered driver when the type is unknown or absent:
    an unrecognised device row must not lock an operator out of connecting, and
    a permissive fallback is only as bad as today's behaviour.
    """
    declared = declared_drivers_for_device_type(device_type_name)
    return list_drivers() if declared is None else declared


def list_drivers() -> list[str]:
    return list(_DRIVER_REGISTRY.keys())


# Import drivers so they self-register
from . import (
    PLR_inheco,
    mock,
)

__all__ = [
    "DEVICE_TYPE_DRIVERS",
    "declared_drivers_for_device_type",
    "drivers_for_device_type",
    "get_driver_class",
    "list_drivers",
    "register_driver",
]
