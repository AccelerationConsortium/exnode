"""
Mock Driver for Scila (Inheco Scila Incubator)
> ExNodeFactory

Simulates the Inheco Scila without hardware. Used for CI and as the fallback
driver when real-driver init fails.
"""

from __future__ import annotations

import logging
import time
from typing import Any, ClassVar

from ..constants import (
    DRAWER_ID_TO_RESOURCE,
    STATE_DISCONNECTED,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
)
from ..errors import IncubatorOperationalError
from ..primitives import IncubatorDriverBase
from . import register_driver

_log = logging.getLogger(__name__)


class MockDriver(IncubatorDriverBase):
    """Mock Scila driver. No hardware required."""

    # There is no hardware behind this driver, so its in-memory drawer state is
    # not a guess about a device -- it IS the device. Declaring True keeps the
    # simulator on the same code path as a verifying driver. (M-IN7)
    VERIFIES_DRAWER_STATE: ClassVar[bool] = True

    def __init__(self, default_timeout_s: float = 30.0, simulate_delays: bool = True):
        super().__init__(default_timeout_s)
        self.simulate_delays = simulate_delays
        self._temperature_c = 25.0
        self._setpoint_c = 25.0
        self._temperature_control_enabled = False
        self._drawer_open = dict.fromkeys(DRAWER_ID_TO_RESOURCE.keys(), False)

    def initialize(self, profile: str = "default", timeout_s: float | None = None) -> None:
        _log.info("[MOCK] Initialize (profile=%s)", profile)
        self.state = STATE_RUNNING
        if self.simulate_delays:
            time.sleep(0.1)
        self.profile = profile
        self.state = STATE_READY
        self.last_error = None

    def disconnect(self) -> None:
        _log.info("[MOCK] Disconnect")
        self.state = STATE_DISCONNECTED
        self.profile = None

    def get_status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "state_text": STATE_NAMES.get(self.state, "UNKNOWN"),
            "profile": self.profile,
            "last_error": self.last_error,
            "setpoint_c": self._setpoint_c,
            "temperature_c": self._temperature_c,
            "temperature_control_enabled": self._temperature_control_enabled,
            "drawer_open": dict(self._drawer_open),
            "driver": "mock",
        }

    def set_temperature(self, celsius: float, timeout_s: float | None = None) -> None:
        self._require_ready()
        _log.info("[MOCK] set_temperature -> %.2f C", celsius)
        if self.simulate_delays:
            time.sleep(0.05)
        self._setpoint_c = float(celsius)
        self._temperature_control_enabled = True
        # drift toward setpoint immediately in mock
        self._temperature_c = float(celsius)

    def stop_temperature_control(self, timeout_s: float | None = None) -> None:
        self._require_ready()
        _log.info("[MOCK] stop_temperature_control")
        if self.simulate_delays:
            time.sleep(0.05)
        self._temperature_control_enabled = False

    def maintenance(self, timeout_s: float | None = None) -> None:
        self._require_ready()
        _log.info("[MOCK] maintenance: opening all drawers, then powering off")
        if self.simulate_delays:
            time.sleep(0.1)
        self._drawer_open = dict.fromkeys(self._drawer_open, True)
        self.state = STATE_DISCONNECTED

    def read_door_positions(self, timeout_s: float | None = None) -> dict[int, bool]:
        """The mock's drawer map is the device, so a poll can read it back."""
        self._require_ready()
        return {int(did): bool(is_open) for did, is_open in self._drawer_open.items()}

    def find_open_drawer(self, timeout_s: float | None = None) -> int | None:
        self._require_ready()
        for drawer_id, is_open in self.read_door_positions(timeout_s=timeout_s).items():
            if is_open:
                return drawer_id
        return None

    def open_drawer(self, drawer_id: int, timeout_s: float | None = None) -> None:
        self._require_ready()
        if drawer_id not in self._drawer_open:
            raise ValueError(
                f"Unknown drawer_id={drawer_id}; valid ids: {sorted(self._drawer_open)}"
            )
        other_open = self.find_open_drawer(timeout_s=timeout_s)
        if other_open is not None and other_open != drawer_id:
            raise IncubatorOperationalError(
                f"Drawer {other_open} is already open. "
                f"Close it before opening drawer {drawer_id}."
            )
        if other_open == drawer_id:
            return
        _log.info("[MOCK] open_drawer(%s)", drawer_id)
        if self.simulate_delays:
            time.sleep(0.1)
        self._drawer_open[drawer_id] = True

    def close_drawer(self, drawer_id: int, timeout_s: float | None = None) -> int | None:
        self._require_ready()
        if drawer_id not in self._drawer_open:
            raise ValueError(
                f"Unknown drawer_id={drawer_id}; valid ids: {sorted(self._drawer_open)}"
            )
        # Judge the requested drawer by the whole door map: after Maintenance
        # every drawer is open, and any of them may be closed first.
        positions = self.read_door_positions(timeout_s=timeout_s)
        if not positions.get(drawer_id):
            others = sorted(did for did, is_open in positions.items() if is_open)
            if others:
                raise IncubatorOperationalError(f"Drawer {drawer_id} is not open (open: {others}).")
            return None
        _log.info("[MOCK] close_drawer(%s)", drawer_id)
        if self.simulate_delays:
            time.sleep(0.1)
        self._drawer_open[drawer_id] = False
        return drawer_id

    def read_environment(self, timeout_s: float | None = None) -> dict[str, Any]:
        return {
            "temperature_c": self._temperature_c,
            "setpoint_c": self._setpoint_c,
            "temperature_control_enabled": self._temperature_control_enabled,
        }


register_driver("mock", MockDriver)
