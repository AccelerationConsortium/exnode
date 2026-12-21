"""
Mock Centrifuge Driver
> ExNodeFactory - Simulator for testing

A mock driver that simulates centrifuge operations without hardware.
Useful for testing, development, and demonstration.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ..primitives import (
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_READY,
    STATE_RUNNING,
    CentrifugeDriverBase,
)
from . import register_driver

_log = logging.getLogger(__name__)


class MockDriver(CentrifugeDriverBase):
    """
    Mock centrifuge driver for testing.

    Simulates all operations with configurable delays.
    No hardware required.
    """

    # Mirror a typical plate-loading centrifuge: expose the compound "spin_cycle" but not the
    # reserved standalone "spin" (so simulator mode matches real-hardware behavior).
    UNSUPPORTED_OPERATIONS = frozenset({"spin"})

    def __init__(self, default_timeout_s: float = 30.0, simulate_delays: bool = True):
        """
        Initialize the mock driver.

        Args:
            default_timeout_s: Default timeout for operations
            simulate_delays: Whether to simulate operation delays
        """
        super().__init__(default_timeout_s)
        self.simulate_delays = simulate_delays
        self._buckets = [False, False]
        self._operation_log: list[str] = []

    def _simulate_delay(self, seconds: float) -> None:
        """Simulate an operation delay."""
        if self.simulate_delays and seconds > 0:
            time.sleep(min(seconds, 0.5))  # Cap at 0.5s for mock

    def _log_operation(self, operation: str) -> None:
        """Log an operation."""
        self._operation_log.append(operation)
        _log.info(f"[MOCK] {operation}")

    # =========================================================================
    # Connection
    # =========================================================================

    def initialize(self, profile: str = "mock", timeout_s: float | None = None) -> None:
        """Initialize the mock centrifuge."""
        self._log_operation(f"Initialize (profile={profile})")
        self.state = STATE_RUNNING
        self._simulate_delay(0.1)
        self.profile = profile
        self.state = STATE_READY
        self.last_error = None

    def disconnect(self) -> None:
        """Disconnect from the mock centrifuge."""
        self._log_operation("Disconnect")
        self.state = STATE_DISCONNECTED
        self.profile = None

    # =========================================================================
    # Standard Operations
    # =========================================================================

    def home(self, timeout_s: float | None = None) -> None:
        """Home the mock centrifuge."""
        self._require_ready()
        self._log_operation("Home")
        self.state = STATE_RUNNING
        self._simulate_delay(0.2)
        self.state = STATE_READY

    def park(self, timeout_s: float | None = None) -> None:
        """Park the mock centrifuge."""
        self._require_ready()
        self._log_operation("Park")
        self.state = STATE_RUNNING
        self._simulate_delay(0.1)
        self.state = STATE_READY

    # =========================================================================
    # Door Operations
    # =========================================================================

    def open_door(self, bucket_number: int = 1, timeout_s: float | None = None) -> None:
        """Open door on mock centrifuge."""
        self._require_ready()
        self._log_operation(f"OpenDoor (bucket={bucket_number})")
        self.state = STATE_RUNNING
        self._simulate_delay(0.1)
        self.state = STATE_READY

    def close_door(self, timeout_s: float | None = None) -> None:
        """Close door on mock centrifuge."""
        self._require_ready()
        self._log_operation("CloseDoor")
        self.state = STATE_RUNNING
        self._simulate_delay(0.1)
        self.state = STATE_READY

    # =========================================================================
    # Plate Operations
    # =========================================================================

    def load_plate(
        self,
        bucket_number: int = 1,
        gripper_offset: float = 8.0,
        plate_height: float = 15.0,
        speed: int = 0,
        options: int = 0,
        timeout_s: float | None = None,
    ) -> None:
        """Load plate in mock centrifuge."""
        self._require_ready()
        self._log_operation(f"LoadPlate (bucket={bucket_number})")
        self.state = STATE_RUNNING
        self._simulate_delay(0.2)
        self._buckets[bucket_number - 1] = True
        self.state = STATE_READY

    def unload_plate(
        self,
        bucket_number: int = 1,
        gripper_offset: float = 8.0,
        plate_height: float = 15.0,
        speed: int = 0,
        options: int = 0,
        timeout_s: float | None = None,
    ) -> None:
        """Unload plate from mock centrifuge."""
        self._require_ready()
        self._log_operation(f"UnloadPlate (bucket={bucket_number})")
        self.state = STATE_RUNNING
        self._simulate_delay(0.2)
        self._buckets[bucket_number - 1] = False
        self.state = STATE_READY

    # =========================================================================
    # Spin Operations
    # =========================================================================

    def spin_cycle(
        self,
        velocity_percent: float,
        time_seconds: int,
        accel_percent: float = 50,
        decel_percent: float = 50,
        timeout_s: float | None = None,
    ) -> None:
        """Run mock spin cycle (``centrifuge/spin_cycle`` UO calls this).

        Simulates the load → spin → unload sequence with bounded delays so the
        cycle takes a realistic-but-fast amount of time in simulator mode.
        """
        self._require_ready()
        self._log_operation(f"SpinCycle ({velocity_percent}% for {time_seconds}s)")
        self.state = STATE_RUNNING
        self._simulate_delay(0.2)  # close door
        self._simulate_delay(0.4)  # load plate

        # Rotor-spin is the visible bulk of the cycle; bounded so tests stay fast,
        # and skipped entirely when delays are disabled.
        if self.simulate_delays:
            time.sleep(min(float(time_seconds), 2.0))

        self._simulate_delay(0.3)  # unload plate
        self.state = STATE_READY

    def stop_spin(self, bucket_number: int = 1) -> None:
        """Stop mock spin cycle."""
        self._log_operation(f"StopSpin (bucket={bucket_number})")
        self.state = STATE_READY

    def emergency_stop(self) -> None:
        """Emergency stop mock centrifuge."""
        self._log_operation("EMERGENCY STOP")
        self.state = STATE_E_STOP
        self.last_error = "Emergency stop engaged"

    # =========================================================================
    # Status (Override base class)
    # =========================================================================

    def get_status(self) -> dict[str, Any]:
        """Get mock centrifuge status."""
        status = super().get_status()
        status.update(
            {
                "driver": "mock",
                "buckets": {
                    "1": self._buckets[0],
                    "2": self._buckets[1],
                },
                "operation_count": len(self._operation_log),
            }
        )
        return status

    def get_operation_log(self) -> list[str]:
        """Get log of all operations performed."""
        return list(self._operation_log)

    def clear_operation_log(self) -> None:
        """Clear the operation log."""
        self._operation_log.clear()


# Register the driver
register_driver("mock", MockDriver)
