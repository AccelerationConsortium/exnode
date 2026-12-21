"""
Execution Node Core Module

Provides the foundational abstractions for the Execution Node framework:
- ExecutionNodeBase: Base class for all ExNode Types
- ExecutionState: The six execution states
- DBAdapter: Protocol for database adapters
- Executor: Single-thread executor for hardware operations
- DatabaseManager: Database connectivity for agents
- Data types: NodeInstance, Device, Resource, Sensor, ExecutionEvent
"""

from .base import ExecutionNodeBase, ExecutionState
from .constants import (
    # Execution states (integer IDs for drivers)
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_ERROR,
    STATE_IDLE,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
    STATUS_AVAILABLE,
    # Resource status strings
    STATUS_OCCUPIED,
    # Task types and statuses
    TASK_TYPE_MANUAL_COMMAND,
    TASK_TYPE_MOVEMENT,
    TASK_TYPE_TRANSFER,
    VALID_TASK_STATUSES,
    VALID_TASK_TYPES,
)
from .database import (
    DatabaseManager,
    get_database_manager,
    get_local_ip_addresses,
    set_database_manager,
)
from .db_adapter import (
    DBAdapter,
    Device,
    ExecutionEvent,
    ExecutionEventType,
    NodeInstance,
    Resource,
    Sensor,
    UnitOperationMetadata,
)
from .errors import OperationRejected
from .executor import (
    Executor,
    MainThreadExecutor,
    get_executor,
    set_executor,
)
from .log_manager import LogManager
from .status_manager import StatusManager
from .task_manager import TaskManager
from .unit_operation import (
    UnitOperationViolation,
    unit_operation,
)

__all__ = [
    # Core constants
    "STATE_DISCONNECTED",
    "STATE_ERROR",
    "STATE_E_STOP",
    "STATE_IDLE",
    "STATE_NAMES",
    "STATE_READY",
    "STATE_RUNNING",
    "STATUS_AVAILABLE",
    "STATUS_OCCUPIED",
    "TASK_TYPE_MANUAL_COMMAND",
    "TASK_TYPE_MOVEMENT",
    "TASK_TYPE_TRANSFER",
    "VALID_TASK_STATUSES",
    "VALID_TASK_TYPES",
    # DB Adapter Protocol
    "DBAdapter",
    # Database
    "DatabaseManager",
    "Device",
    "ExecutionEvent",
    "ExecutionEventType",
    # Base class
    "ExecutionNodeBase",
    "ExecutionState",
    # Executor
    "Executor",
    "LogManager",
    "MainThreadExecutor",
    "NodeInstance",
    # Errors
    "OperationRejected",
    "Resource",
    "Sensor",
    "StatusManager",
    # Managers
    "TaskManager",
    "UnitOperationMetadata",
    "UnitOperationViolation",
    "get_database_manager",
    "get_executor",
    "get_local_ip_addresses",
    "set_database_manager",
    "set_executor",
    # Unit Operation enforcement
    "unit_operation",
]
