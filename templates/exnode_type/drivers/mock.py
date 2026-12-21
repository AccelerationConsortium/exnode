"""
Mock Driver for {EXNODE_NAME}
> ExNodeFactory Template

Simulates device operations without hardware. Use for testing and development.
TODO: Replace {EXNODE_NAME} with your device name.
TODO: Implement the abstract methods from primitives.DeviceDriverBase.
"""

from __future__ import annotations

import logging
from typing import Any

from ..constants import (
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
)
from ..primitives import DeviceDriverBase
from . import register_driver

_log = logging.getLogger(__name__)


class MockDriver(DeviceDriverBase):
    """Mock driver for testing. No hardware required."""

    def __init__(self, default_timeout_s: float = 30.0, simulate_delays: bool = True):
        super().__init__(default_timeout_s)
        self.simulate_delays = simulate_delays

    def initialize(self, profile: str = "default", timeout_s: float | None = None) -> None:
        _log.info("[MOCK] Initialize (profile=%s)", profile)
        self.state = STATE_RUNNING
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
            "driver": "mock",
        }

    def home(self, timeout_s: float | None = None) -> None:
        self._require_ready()
        _log.info("[MOCK] Home")
        self.state = STATE_READY

    def park(self, timeout_s: float | None = None) -> None:
        self._require_ready()
        _log.info("[MOCK] Park")
        self.state = STATE_READY

    def emergency_stop(self) -> None:
        """P0 halt. Required: the base class declares this abstract.

        A mock has no hardware to halt, so it only latches the state - but a real
        driver MUST send the device's halt command here first, and must leave the
        hardware safe. Stopping motion is not the same as cutting power: on a
        device holding a payload, de-energising it drops the payload.

        TODO: Send your device's halt command before latching the state.
        """
        _log.critical("[MOCK] EMERGENCY STOP")
        self.state = STATE_E_STOP
        self.last_error = "Emergency stop engaged"

    # TODO: Add your device-specific methods here, e.g.:
    # def spin_cycle(self, velocity_percent: float, time_seconds: int, ...) -> None:
    #     self._require_ready()
    #     _log.info("[MOCK] Spin %s%% for %ss", velocity_percent, time_seconds)
    #     self.state = STATE_READY


register_driver("mock", MockDriver)
