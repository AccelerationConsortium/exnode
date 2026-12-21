"""
Driver Base for {EXNODE_NAME}
> ExNodeFactory Template

Define the abstract base class that all {exnode_name} drivers must implement.
Concrete drivers (hardware-specific, mock) inherit from this base.

Suitable for any device type: centrifuge, liquid handler, incubator, reader, etc.
- Keep or rename the base class (e.g. LiquidHandlerDriverBase).
- Keep initialize, disconnect, get_status for all devices.
- Replace or add abstract methods for your device (e.g. aspirate, dispense for
  liquid handler; home/park are examples for motion devices and can be removed
  or renamed).

All methods run ONLY on the executor thread.
TODO: Replace {EXNODE_NAME} / {exnode_name} with your device name.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

_log = logging.getLogger(__name__)

from .constants import (
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    TIMEOUT_DRIVER_DEFAULT,
)

# =============================================================================
# Abstract Base Class
# =============================================================================


class DeviceDriverBase(ABC):
    """
    Abstract base class for {EXNODE_NAME} drivers.
    TODO: Rename to e.g. IncubatorDriverBase, CentrifugeDriverBase.

    All drivers must implement the abstract methods below.
    Methods run on the executor thread only.
    """

    def __init__(self, default_timeout_s: float = TIMEOUT_DRIVER_DEFAULT):
        self.default_timeout_s = float(default_timeout_s)
        self.state = STATE_DISCONNECTED
        self.profile: str | None = None
        self.last_error: str | None = None

    @property
    def is_ready(self) -> bool:
        return self.state == STATE_READY

    @property
    def is_connected(self) -> bool:
        return self.state not in (STATE_DISCONNECTED, STATE_E_STOP)

    def get_state_text(self) -> str:
        return STATE_NAMES.get(self.state, f"UNKNOWN({self.state})")

    def _require_ready(self) -> None:
        if self.state != STATE_READY:
            raise RuntimeError(
                f"{self.__class__.__name__} is not ready (state={self.get_state_text()}). "
                "Call initialize() first."
            )

    # -------------------------------------------------------------------------
    # Abstract methods - implement in concrete drivers
    # -------------------------------------------------------------------------

    @abstractmethod
    def initialize(self, profile: str = "default", timeout_s: float | None = None) -> None:
        """Initialize and connect to the device."""

    @abstractmethod
    def disconnect(self) -> None:
        """Disconnect from the device."""

    @abstractmethod
    def get_status(self) -> dict[str, Any]:
        """Return current status dict (state, state_text, profile, last_error, etc.).

        MUST be non-blocking and do **no live device I/O** — return cached /
        in-memory fields only. ``get_status`` is served off the executor thread
        (the REST handler calls it via ``asyncio.to_thread``), so a live device
        query here would run concurrently with a unit operation on the executor
        over the same connection and corrupt it. If you need fresh readings, cache
        them from a unit operation or a background sensor poll (both on the
        executor) and read the cache here.
        """

    @abstractmethod
    def home(self, timeout_s: float | None = None) -> None:
        """Home all axes.

        TODO: Replace with device-specific methods if needed (e.g. prime, wash_tips).
        """

    @abstractmethod
    def park(self, timeout_s: float | None = None) -> None:
        """Move to parking position. TODO: Replace or remove for non-motion devices."""

    @abstractmethod
    def emergency_stop(self) -> None:
        """Emergency stop - halt all motion immediately (P0).

        Abstract on purpose, so a new ExNode Type cannot ship an E-stop that does
        nothing. The default used to set state to E_STOP and issue no hardware
        command at all: the call succeeded, the status went green, and the device
        kept moving. For a P0 operation "not implemented yet" must be loud.

        Your implementation MUST send the device's halt command, and must leave
        the hardware safe - stop motion while retaining any held load. Cutting
        power is not automatically safe: on an arm it drops the plate. Then latch
        ``self.state = STATE_E_STOP`` and set ``self.last_error``.

        TODO: Implement using your device's halt/abort command.
        """

    def abort(self) -> None:
        """Acknowledge a fault: ERROR -> IDLE.

        Never straight to READY (docs/STATE_MODEL.md): after a fault the device's
        readiness is unknown until it is re-established, so the session goes back
        through a fresh connect, the same way the incubator recovers. Operations
        need READY, so they are refused until then.

        Leaves the other states alone on purpose. DISCONNECTED stays so, or a
        driver with no connection would claim to be connected. E_STOP stays
        latched: only ``release_e_stop`` clears it, by tearing the session down.

        The default sends the device nothing. Override it when the device has a
        command that cancels work in progress, and send that command first.
        """
        if self.state == STATE_ERROR:
            self.state = STATE_IDLE
            self.last_error = None
