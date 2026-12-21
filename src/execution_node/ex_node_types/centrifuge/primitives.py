"""
Centrifuge Driver Base
> ExNodeFactory - Abstract base class for centrifuge drivers

This module defines the interface that all centrifuge drivers must implement.
Concrete drivers (mock, plus one per hardware model) inherit from CentrifugeDriverBase.

All methods run ONLY on the executor thread.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, ClassVar

_log = logging.getLogger(__name__)

from .constants import (
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
    TIMEOUT_DRIVER_DEFAULT,
)

# =============================================================================
# Abstract Base Class
# =============================================================================


class CentrifugeDriverBase(ABC):
    """
    Abstract base class for centrifuge drivers.

    All centrifuge drivers must implement this interface.
    Methods run on the executor thread only.

    Concrete implementations:
      - MockDriver: Simulator for testing
    """

    # Canonical Unit Operation names (matching the ``UNIT_OPERATIONS`` keys) that this
    # driver does NOT support — i.e. the exceptions to the centrifuge type's full
    # operation set. Empty by default: a driver supports every operation the type
    # defines unless it explicitly opts out. Brands differ in capability (e.g. only
    # some centrifuges expose a standalone "simple_spin" distinct from "spin_cycle"),
    # so this is the single place a driver declares what it CANNOT do. The UI reads
    # ``supported_operations()`` (via /status) to gate its operation dropdown per
    # connected driver.
    UNSUPPORTED_OPERATIONS: ClassVar[frozenset[str]] = frozenset()

    def __init__(self, default_timeout_s: float = TIMEOUT_DRIVER_DEFAULT):
        """
        Initialize the driver.

        Args:
            default_timeout_s: Default timeout for operations
        """
        self.default_timeout_s = float(default_timeout_s)
        self.state = STATE_DISCONNECTED
        self.profile: str | None = None
        self.last_error: str | None = None
        _log.debug(f"{self.__class__.__name__} created (timeout={default_timeout_s}s)")

    @property
    def is_ready(self) -> bool:
        """Check if device is ready for operations."""
        return self.state == STATE_READY

    @property
    def is_connected(self) -> bool:
        """Check if device is connected."""
        return self.state not in (STATE_DISCONNECTED, STATE_E_STOP)

    def get_state_text(self) -> str:
        """Get human-readable state name."""
        return STATE_NAMES.get(self.state, f"UNKNOWN({self.state})")

    def _require_ready(self) -> None:
        """Ensure device is in READY state."""
        if self.state != STATE_READY:
            raise RuntimeError(
                f"{self.__class__.__name__} is not ready (state={self.get_state_text()}). "
                "Call initialize() first."
            )

    # =========================================================================
    # Abstract Methods - Must be implemented by concrete drivers
    # =========================================================================

    @abstractmethod
    def initialize(self, profile: str = "default", timeout_s: float | None = None) -> None:
        """
        Initialize and connect to the centrifuge.

        Args:
            profile: Device profile/configuration name
            timeout_s: Timeout in seconds

        Raises:
            RuntimeError: If initialization fails
            TimeoutError: If initialization times out
        """

    @abstractmethod
    def disconnect(self) -> None:
        """Disconnect from the centrifuge."""

    @abstractmethod
    def home(self, timeout_s: float | None = None) -> None:
        """
        Home all axes.

        Args:
            timeout_s: Timeout in seconds
        """

    @abstractmethod
    def park(self, timeout_s: float | None = None) -> None:
        """
        Move to parking position.

        Args:
            timeout_s: Timeout in seconds
        """

    @abstractmethod
    def open_door(self, bucket_number: int = 1, timeout_s: float | None = None) -> None:
        """
        Open door to specified bucket.

        Args:
            bucket_number: Bucket to access (1 or 2)
            timeout_s: Timeout in seconds
        """

    @abstractmethod
    def close_door(self, timeout_s: float | None = None) -> None:
        """
        Close the door.

        Args:
            timeout_s: Timeout in seconds
        """

    @abstractmethod
    def load_plate(
        self,
        bucket_number: int = 1,
        gripper_offset: float = 8.0,
        plate_height: float = 15.0,
        speed: int = 0,
        options: int = 0,
        timeout_s: float | None = None,
    ) -> None:
        """
        Load a plate into the specified bucket.

        Args:
            bucket_number: Target bucket (1 or 2)
            gripper_offset: Gripper offset in mm
            plate_height: Plate height in mm
            speed: Loading speed (0=slow, 1=medium, 2=fast)
            options: Bitmask options
            timeout_s: Timeout in seconds
        """

    @abstractmethod
    def unload_plate(
        self,
        bucket_number: int = 1,
        gripper_offset: float = 8.0,
        plate_height: float = 15.0,
        speed: int = 0,
        options: int = 0,
        timeout_s: float | None = None,
    ) -> None:
        """
        Unload a plate from the specified bucket.

        Args:
            bucket_number: Source bucket (1 or 2)
            gripper_offset: Gripper offset in mm
            plate_height: Plate height in mm
            speed: Unloading speed (0=slow, 1=medium, 2=fast)
            options: Bitmask options
            timeout_s: Timeout in seconds
        """

    @abstractmethod
    def spin_cycle(
        self,
        velocity_percent: float,
        time_seconds: int,
        accel_percent: float = 50,
        decel_percent: float = 50,
        timeout_s: float | None = None,
    ) -> None:
        """
        Run a spin cycle.

        Args:
            velocity_percent: Spin velocity 0-100%
            time_seconds: Spin duration in seconds
            accel_percent: Acceleration 0-100%
            decel_percent: Deceleration 0-100%
            timeout_s: Timeout in seconds
        """

    def spin(
        self,
        velocity_percent: float,
        time_seconds: int,
        accel_percent: float = 50,
        decel_percent: float = 50,
        timeout_s: float | None = None,
    ) -> None:
        """
        Run a standalone rotor spin (no plate load/unload).

        Non-abstract on purpose: many plate-loading centrifuges expose ONLY
        the compound ``spin_cycle`` and declare ``spin`` in ``UNSUPPORTED_OPERATIONS``,
        so they must not be forced to implement this. Drivers whose hardware offers a
        genuine simple spin override this method. The service-layer capability guard
        ensures ``spin`` is only ever routed to a driver that advertises it, so this
        default is a safety net, not a normal code path.

        Args:
            velocity_percent: Spin velocity 0-100%
            time_seconds: Spin duration in seconds
            accel_percent: Acceleration 0-100%
            decel_percent: Deceleration 0-100%
            timeout_s: Timeout in seconds

        Raises:
            NotImplementedError: If the driver does not support a standalone spin.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} does not implement a standalone spin; "
            "use spin_cycle, or override spin() in a driver that supports it."
        )

    @abstractmethod
    def stop_spin(self, bucket_number: int = 1) -> None:
        """
        Stop the current spin cycle (P0 - Emergency).

        Args:
            bucket_number: Bucket to open after stopping
        """

    @abstractmethod
    def emergency_stop(self) -> None:
        """
        Emergency stop - halt all motion immediately (P0).

        This bypasses all queues and immediately stops the device.
        """

    # =========================================================================
    # Status Methods - Default implementation, can be overridden
    # =========================================================================

    def supported_operations(self) -> list[str]:
        """Canonical Unit Operation names this driver supports.

        Returns the centrifuge type's full operation set (the ``UNIT_OPERATIONS``
        keys) minus this driver's ``UNSUPPORTED_OPERATIONS``. Surfaced via
        ``get_status()`` so the UI can gate its operation dropdown to the connected
        driver's capabilities (e.g. hide "simple_spin" on a driver that only offers
        a compound "spin_cycle"). Imported lazily to avoid an import cycle with the
        package ``__init__``.
        """
        from . import UNIT_OPERATIONS

        return [op for op in UNIT_OPERATIONS if op not in self.UNSUPPORTED_OPERATIONS]

    def get_status(self) -> dict[str, Any]:
        """Get current status (cached, no hardware access)."""
        return {
            "state": self.state,
            "state_text": self.get_state_text(),
            "profile": self.profile,
            "last_error": self.last_error,
            "is_ready": self.is_ready,
            "is_connected": self.is_connected,
            "supported_operations": self.supported_operations(),
        }


# =============================================================================
# Backwards Compatibility Alias
# =============================================================================

# For code that imports CentrifugeDriver from primitives
CentrifugeDriver = CentrifugeDriverBase


__all__ = [
    # State constants
    "STATE_DISCONNECTED",
    "STATE_ERROR",
    "STATE_E_STOP",
    "STATE_IDLE",
    "STATE_NAMES",
    "STATE_READY",
    "STATE_RUNNING",
    "CentrifugeDriver",  # Alias for backwards compatibility
    # Base class
    "CentrifugeDriverBase",
]
