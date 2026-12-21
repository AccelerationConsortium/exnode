"""
Database Adapter Protocol

This module defines the canonical DBAdapter interface.
The interface is schema-agnostic and execution-centric.

Design goals:
1. Schema-agnostic
2. Reflects Execution Node concepts, not DB tables
3. Avoids leaking workflow or scheduler logic
4. Supports cold start, runtime operation, and recovery
5. Remains small and stable
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol

# =============================================================================
# DATA TYPES
# =============================================================================


@dataclass
class NodeInstance:
    """An Execution Node Instance as returned by the DB adapter."""

    instance_id: str
    node_type: str
    host_id: str
    enabled: bool
    name: str | None = None


@dataclass
class Device:
    """A physical device belonging to an ExecCell."""

    device_id: str
    device_type: str
    connection_info: dict  # Logical connection metadata, NOT live handles
    name: str | None = None
    metadata: dict | None = None


@dataclass
class Resource:
    """A logical resource (plate, slot, chamber, tool, etc.)."""

    resource_id: str
    resource_type: str
    location: str | None = None
    state: dict | None = None
    metadata: dict | None = None


@dataclass
class Sensor:
    """Sensor metadata and stream references."""

    sensor_id: str
    sensor_type: str
    device_id: str | None = None  # Associated device, if any
    stream_topic: str | None = None  # MQTT topic, if streaming
    poll_interval_ms: int | None = None
    metadata: dict | None = None


class ExecutionEventType(Enum):
    """Types of execution lifecycle events."""

    UO_STARTED = "UO_STARTED"
    UO_COMPLETED = "UO_COMPLETED"
    UO_FAILED = "UO_FAILED"
    UO_CANCELLED = "UO_CANCELLED"
    STATE_CHANGED = "STATE_CHANGED"
    ERROR_OCCURRED = "ERROR_OCCURRED"
    E_STOP_TRIGGERED = "E_STOP_TRIGGERED"
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"


@dataclass
class ExecutionEvent:
    """An execution lifecycle event for persistence."""

    node_instance_id: str
    event_type: ExecutionEventType
    timestamp: datetime
    details: dict | None = None
    unit_operation: str | None = None
    priority: int | None = None


@dataclass
class UnitOperationMetadata:
    """Declarative metadata about a Unit Operation (optional, for UI/validation)."""

    name: str
    description: str | None = None
    parameters: dict | None = None  # JSON schema or similar
    preconditions: list[str] | None = None
    resources_required: list[str] | None = None


# =============================================================================
# DB ADAPTER PROTOCOL
# =============================================================================


class DBAdapter(Protocol):
    """
    Canonical database adapter interface.

    This interface is:
    - Schema-agnostic (implementations translate to user's schema)
    - Execution-centric (reflects Execution Node concepts, not DB tables)
    - Minimal and stable (only what's required for execution correctness)

    Implementations must translate between user's preferred schema
    and these semantic concepts.
    """

    # -------------------------------------------------------------------------
    # EXECUTION NODE INSTANTIATION
    # -------------------------------------------------------------------------

    def get_node_instances(self, host_id: str) -> list[NodeInstance]:
        """
        Return Execution Node Instances that are enabled and assigned to the given host.

        Why required:
        - Enables deterministic instantiation
        - Prevents duplicate execution
        - Decouples runtime from deployment logic

        Args:
            host_id: Identifier for the current host/machine

        Returns:
            List of NodeInstance objects for this host
        """
        ...

    def get_node_instance_config(self, node_instance_id: str) -> dict:
        """
        Return configuration data required to instantiate the Execution Node instance.

        Why required:
        - Node Types are code
        - Node Instances are data
        - This method is the bridge

        Args:
            node_instance_id: Unique identifier for the node instance

        Returns:
            Configuration dictionary (schema is node-type-specific)
        """
        ...

    # -------------------------------------------------------------------------
    # DEVICE REGISTRY
    # -------------------------------------------------------------------------

    def get_devices_for_node(self, node_instance_id: str) -> list[Device]:
        """
        Return all devices belonging to a given Execution Node instance.

        Why required:
        - Execution Nodes must know exactly which devices they own
        - Prevents accidental cross-node hardware access

        Args:
            node_instance_id: Unique identifier for the node instance

        Returns:
            List of Device objects
        """
        ...

    # -------------------------------------------------------------------------
    # RESOURCE & STORAGE
    # -------------------------------------------------------------------------

    def get_resources_for_node(self, node_instance_id: str) -> list[Resource]:
        """
        Return logical resources associated with the node.

        Why required:
        - Resource Manager must start from a known inventory
        - Storage state must be reconstructable after restart

        Args:
            node_instance_id: Unique identifier for the node instance

        Returns:
            List of Resource objects (plates, slots, chambers, tools, etc.)
        """
        ...

    def update_resource_state(self, resource_id: str, new_state: dict) -> None:
        """
        Persist a change in resource or storage state.

        Why required:
        - Execution Nodes do not hold long-lived locks
        - Workflow-level intent relies on persistent state

        This is the handoff point between execution and orchestration.

        Args:
            resource_id: Unique identifier for the resource
            new_state: New state dictionary to persist
        """
        ...

    # -------------------------------------------------------------------------
    # SENSORS
    # -------------------------------------------------------------------------

    def get_sensors_for_node(self, node_instance_id: str) -> list[Sensor]:
        """
        Return sensor metadata and stream references.

        Why required:
        - Sensor Manager must be configured without touching hardware
        - Supports both polled and streaming sensors

        Args:
            node_instance_id: Unique identifier for the node instance

        Returns:
            List of Sensor objects with metadata and stream references
        """
        ...

    # -------------------------------------------------------------------------
    # EXECUTION RECORDS
    # -------------------------------------------------------------------------

    def record_execution_event(self, event: ExecutionEvent) -> None:
        """
        Persist an execution lifecycle event.

        Why required:
        - Provenance
        - Debugging
        - Auditing
        - Recovery reasoning

        IMPORTANT: This must be non-blocking or best-effort.
        Execution must not wait for persistence.

        Args:
            event: ExecutionEvent to persist
        """
        ...

    # -------------------------------------------------------------------------
    # OPTIONAL / ADVANCED
    # -------------------------------------------------------------------------

    def get_unit_operation_metadata(self, node_type: str) -> list[UnitOperationMetadata] | None:
        """
        Optional: return declarative metadata about UOs (for UI or validation).

        Why optional:
        - Useful for UI and validation
        - Not required for execution correctness
        - Some systems may prefer code introspection instead

        Args:
            node_type: The Execution Node Type identifier

        Returns:
            List of UnitOperationMetadata, or None if not supported
        """
        ...
