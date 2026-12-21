"""
Execution Node Base Class

This module defines the base class for all Execution Node Types.
ExNode Types are code; ExNode Instances are data.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable
from enum import Enum
from typing import Any


class ExecutionState(Enum):
    """Exactly six states, no others."""

    DISCONNECTED = "DISCONNECTED"
    IDLE = "IDLE"
    READY = "READY"
    RUNNING = "RUNNING"
    ERROR = "ERROR"
    E_STOP = "E_STOP"


class ExecutionNodeBase(ABC):
    """
    Base class for all Execution Node Types.

    Subclass this to create a new ExNode Type.
    Each ExNode Type defines:
    - primitives (low-level hardware commands)
    - unit operations (compositions of primitives)
    - readiness logic
    - error handling
    """

    node_type: str  # Must be set by subclass

    def __init__(self, instance_id: str, config: dict[str, Any], db_adapter):
        """
        Initialize an ExNode instance.

        Args:
            instance_id: Unique identifier for this instance (from DB)
            config: Device configuration (from DB)
            db_adapter: Database adapter for persistence
        """
        self.instance_id = instance_id
        self.config = config
        self.db = db_adapter

        # Execution state (cached, never query hardware for this)
        self._state = ExecutionState.DISCONNECTED

        # Managers (ExNode-scoped, never touch hardware directly)
        self.task_manager = None  # Serializes UO execution, enforces priority
        self.resource_manager = None  # Defines exclusive resources, enforces mutex
        self.sensor_manager = None  # Schedules sensor primitives, rate-limits
        self.status_manager = None  # Cached authoritative state, non-blocking
        self.storage_manager = None  # Tracks samples/plates, persists to DB

    # =========================================================================
    # PROPERTIES
    # =========================================================================

    @property
    def state(self) -> ExecutionState:
        """Current execution state (cached, never touches hardware)."""
        return self._state

    # =========================================================================
    # LIFECYCLE
    # =========================================================================

    @abstractmethod
    def connect(self) -> None:
        """
        Connect to hardware and transition to IDLE.

        Must be called from the executor thread.
        On success: DISCONNECTED → IDLE
        On failure: remains DISCONNECTED, raises exception
        """
        ...

    @abstractmethod
    def disconnect(self) -> None:
        """
        Disconnect from hardware and transition to DISCONNECTED.

        Must be called from the executor thread.
        Releases all hardware handles.
        ANY → DISCONNECTED
        """
        ...

    # =========================================================================
    # READINESS
    # =========================================================================

    @abstractmethod
    def evaluate_readiness(self) -> tuple[bool, list[str]]:
        """
        Evaluate whether the ExNode can transition to READY.

        Implements the readiness predicate:
            READY ⇔ connections_ok ∧ device_state_ok ∧ resources_ok ∧ safety_ok

        Returns:
            (is_ready, reasons): tuple of bool and list of unmet conditions

        If is_ready is True, reasons should be empty.
        If is_ready is False, reasons lists what's missing.

        This method must NOT touch hardware directly.
        """
        ...

    # =========================================================================
    # ERROR & SAFETY
    # =========================================================================

    @abstractmethod
    def acknowledge_error(self) -> None:
        """
        Acknowledge an error and transition from ERROR to IDLE.

        ERROR → IDLE (then readiness is re-evaluated)

        This is ExNode-type-specific. The architecture defines:
        - ERROR → IDLE requires explicit acknowledgment
        - ERROR → READY is forbidden (must pass through IDLE)
        - Automatic recovery from ERROR is forbidden
        """
        ...

    @abstractmethod
    def emergency_stop(self) -> None:
        """
        Execute emergency stop.

        ANY → E_STOP

        Must:
        - Bypass all software queues
        - Immediately place hardware in safe state
        - Function even if software stack is partially unresponsive

        This is P0 priority—highest, no exceptions.
        """
        ...

    # =========================================================================
    # UNIT OPERATIONS
    # =========================================================================

    @abstractmethod
    def get_unit_operations(self) -> dict[str, Callable]:
        """
        Return the Unit Operations exposed by this ExNode Type.

        Returns:
            Dictionary mapping UO names to callable methods.

        Example:
            {
                "PickPlate": self.pick_plate,
                "PlacePlate": self.place_plate,
                "Home": self.home,
            }

        External systems interact with ExNodes ONLY via UOs.
        """
        ...

    # =========================================================================
    # STATE TRANSITIONS (internal)
    # =========================================================================

    def _set_state(self, new_state: ExecutionState) -> None:
        """
        Internal method to update execution state.

        State is cached in memory. Status queries never touch hardware.
        """
        self._state = new_state
        if self.status_manager:
            self.status_manager.on_state_change(new_state)
