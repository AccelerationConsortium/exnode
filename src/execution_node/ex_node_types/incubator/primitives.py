"""
Driver Base for Scila (Inheco Scila Incubator)
> ExNodeFactory

Abstract base class for Scila drivers. All methods run only on the executor thread.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, ClassVar

_log = logging.getLogger(__name__)

from .constants import (
    SCILA_SETPOINT_RANGE,
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    TIMEOUT_DRIVER_DEFAULT,
    SetpointRange,
)


class IncubatorDriverBase(ABC):
    """Abstract base class for incubator drivers."""

    # Canonical Unit Operation names (matching the ``UNIT_OPERATIONS`` keys) that
    # this driver does NOT support -- the exceptions to the incubator type's full
    # operation set. Empty by default: a driver supports every operation the type
    # defines unless it explicitly opts out.
    #
    # A driver for an incubator without, say, drawers declares here what it
    # CANNOT do, and the service rejects those operations up front (see
    # ``_run_tracked``) instead of advertising them. Mirrors the same mechanism
    # in ``centrifuge``.
    UNSUPPORTED_OPERATIONS: ClassVar[frozenset[str]] = frozenset()

    # Temperature range THIS machine can hold (M-IN1). Declared per driver for
    # the same reason as UNSUPPORTED_OPERATIONS: the default figures are the
    # Scila's -- it heats only, so its floor is ambient-relative. A driver whose device
    # accepts a different range overrides this; the service reads it from the
    # CONNECTED driver, so no caller can be judged against another machine's limits.
    SETPOINT_RANGE_C: ClassVar[SetpointRange] = SCILA_SETPOINT_RANGE

    # Whether this driver's drawer state comes from ASKING THE DEVICE or from
    # remembering what it last commanded (M-IN7). Two drivers can implement the
    # same drawer UOs and still offer materially different safety guarantees:
    # one that reads the drawer back catches a move that silently failed, a
    # drawer opened by another control path, or a drawer left open by a previous
    # process; one that tracks in memory cannot, and its state resets to "no
    # drawer open" every time the process restarts.
    #
    # Declared rather than inferred from the driver name, so the service asks
    # what a driver can do instead of testing which one it is. Defaults to False
    # because that is the conservative reading: a driver that has not said it
    # verifies is assumed not to.
    VERIFIES_DRAWER_STATE: ClassVar[bool] = False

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

    @classmethod
    def supported_operations(cls) -> list[str]:
        """Canonical Unit Operation names this driver supports.

        The incubator type's full operation set (the ``UNIT_OPERATIONS`` keys)
        minus this driver's ``UNSUPPORTED_OPERATIONS``. Surfaced through the
        service's ``get_status()`` so the UI can gate its operation dropdown to
        the connected driver, and enforced in ``_run_tracked`` so the label and
        the behavior cannot disagree. Imported lazily to avoid an import cycle
        with the package ``__init__``.

        A classmethod because the answer belongs to the DRIVER, not to a live
        session: the service answers the same question for a device nobody has
        connected yet (:func:`service.supported_operations_for_device`), and a
        driver should not have to be instantiated just to ask. Instance calls are
        unaffected.
        """
        from . import UNIT_OPERATIONS

        return [op for op in UNIT_OPERATIONS if op not in cls.UNSUPPORTED_OPERATIONS]

    def _require_ready(self) -> None:
        if self.state != STATE_READY:
            raise RuntimeError(
                f"{self.__class__.__name__} is not ready (state={self.get_state_text()}). "
                "Call initialize() first."
            )

    # -------------------------------------------------------------------------
    # Abstract methods — one per SDK primitive
    # -------------------------------------------------------------------------

    @abstractmethod
    def initialize(self, profile: str = "default", timeout_s: float | None = None) -> None:
        """Connect to the device and bring it to READY."""

    @abstractmethod
    def disconnect(self) -> None:
        """Disconnect from the device."""

    @abstractmethod
    def get_status(self) -> dict[str, Any]:
        """Return current status dict (state, state_text, profile, last_error, ...)."""

    @abstractmethod
    def set_temperature(self, celsius: float, timeout_s: float | None = None) -> None:
        """Set incubator temperature setpoint in degrees Celsius."""

    @abstractmethod
    def open_drawer(self, drawer_id: int, timeout_s: float | None = None) -> None:
        """Open the drawer with the given 1-based id."""

    def find_open_drawer(self, timeout_s: float | None = None) -> int | None:
        """Return the 1-based id of the open drawer, or None if all are closed / unknown."""
        tracked = getattr(self, "_open_drawer_id", None)
        if tracked is not None:
            return int(tracked)
        return None

    def read_door_positions(self, timeout_s: float | None = None) -> dict[int, bool] | None:
        """Per-drawer door position from the device, or None when this driver cannot read it.

        True means that drawer's door is open. None means NOT MONITORED: a poll
        must not publish it as "all closed". The PyLabRobot Scila driver reads
        this from SiLA ``GetDoorStatus`` (``request_drawer_statuses``). A driver
        that only remembers the last command leaves this as None, so the UI does
        not treat that memory as a device reading.
        """
        return None

    @abstractmethod
    def close_drawer(self, drawer_id: int, timeout_s: float | None = None) -> int | None:
        """Close the drawer with the given 1-based id.

        Returns the id of the drawer closed, or None when the driver cannot
        confirm it was open (already closed, or not tracked). Raises
        IncubatorOperationalError when it is known to be shut while another
        drawer is open. More than one drawer can be open (Maintenance opens all
        four); any open drawer may be closed.
        """

    @abstractmethod
    def read_environment(self, timeout_s: float | None = None) -> dict[str, Any]:
        """Return current environmental readings; at minimum {'temperature_c': float}."""

    def read_atmosphere(self, timeout_s: float | None = None) -> dict[str, Any] | None:
        """Gas/water subsystem readings, or None if this driver cannot read them.

        ``None`` means NOT MONITORED. It must never be read as "healthy". The
        distinction matters because the failure this exists to catch -- CO2 not
        flowing, reservoir empty -- is silent by nature, and a driver that cannot
        see it looks exactly like one seeing nothing wrong. Returning an empty
        alarm list here would make every driver that cannot read the subsystem
        assert that the subsystem is fine.

        Optional rather than abstract: not every incubator has the module, and a
        driver that cannot read it is not broken. Drivers that CAN must override.
        """
        return None

    def stop_temperature_control(self, timeout_s: float | None = None) -> None:
        """Disable heating/cooling while keeping the connection.

        Override if the SDK supports it. Raises by default so callers get a clear
        signal on drivers that cannot disable climate control.
        """
        raise RuntimeError(f"{self.__class__.__name__} does not support stop_temperature_control")

    def maintenance(self, timeout_s: float | None = None) -> None:
        """Send the Scila's Maintenance command: open every drawer, then power off.

        Ends with the device unpowered, so the connection does not survive it;
        the service tears the session down afterwards. Raises by default, like
        ``stop_temperature_control``, for drivers that cannot send it.
        """
        raise RuntimeError(f"{self.__class__.__name__} does not support maintenance")

    # -------------------------------------------------------------------------
    # Non-abstract safety operations (default implementations)
    # -------------------------------------------------------------------------

    def emergency_stop(self) -> None:
        """Emergency stop. Override to send a hardware halt command if the SDK offers one."""
        _log.critical("EMERGENCY STOP")
        self.state = STATE_E_STOP
        self.last_error = "Emergency stop engaged"

    def abort(self) -> None:
        """Abort current task and clear error state."""
        self.state = STATE_IDLE
