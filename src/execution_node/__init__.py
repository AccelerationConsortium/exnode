"""
ExNodeFactory - Execution Node Framework

A reference architecture for laboratory automation orchestration.

ExNode Types are code. ExNode Instances are data.
"""

from .core import (
    # Database
    DatabaseManager,
    # DB Adapter Protocol
    DBAdapter,
    Device,
    ExecutionEvent,
    ExecutionEventType,
    # Base class and state
    ExecutionNodeBase,
    ExecutionState,
    # Executor
    Executor,
    MainThreadExecutor,
    NodeInstance,
    Resource,
    Sensor,
    UnitOperationMetadata,
    UnitOperationViolation,
    get_database_manager,
    get_executor,
    get_local_ip_addresses,
    set_database_manager,
    set_executor,
    # Unit Operation enforcement
    unit_operation,
)

__version__ = "0.1.0"

__all__ = [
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
    "MainThreadExecutor",
    "NodeInstance",
    "Resource",
    "Sensor",
    "UnitOperationMetadata",
    "UnitOperationViolation",
    # Version
    "__version__",
    "get_database_manager",
    "get_executor",
    "get_local_ip_addresses",
    "set_database_manager",
    "set_executor",
    "unit_operation",
]
