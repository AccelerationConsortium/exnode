"""
FastAPI REST Adapter for ExNodeFactory

This module provides a generic REST adapter that can be used by any ExNode Type.
The UI requires FastAPI REST endpoints to communicate with ExNode instances.

Usage:
  from execution_node.adapters.rest import create_exnode_router, ExNodeRouterConfig

  # Create a router for your ExNode Type
  config = ExNodeRouterConfig(
      exnode_name="centrifuge",
      unit_operations={
          "spin": SpinRequest,
          "load_plate": PlateRequest,
      }
  )
  router = create_exnode_router(config)

  # Include in your FastAPI app
  app.include_router(router, prefix="/centrifuge", tags=["centrifuge"])
"""

from .base import (
    BaseUnitOpRequest,
    CommandResponse,
    ConnectRequest,
    DisconnectRequest,
    ExNodeRouterConfig,
    ExNodeState,
    OperationResponse,
    StatusResponse,
    StopRequest,
    create_exnode_router,
)

__all__ = [
    "BaseUnitOpRequest",
    "CommandResponse",
    "ConnectRequest",
    "DisconnectRequest",
    "ExNodeRouterConfig",
    "ExNodeState",
    "OperationResponse",
    "StatusResponse",
    "StopRequest",
    "create_exnode_router",
]
