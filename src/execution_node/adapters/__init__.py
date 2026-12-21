"""
ExNodeFactory Protocol Adapters

This module provides base classes and utilities for protocol adapters.
Each ExNode Type can use these to expose its Unit Operations via different protocols.

Available Adapters:
  - REST (FastAPI) - Required for UI
  - MCP - For AI tool integration (Claude, etc.)
  - SiLA 2 - For SiLA-compliant lab systems (optional)
  - Prefect - For workflow orchestration (optional)

Usage:
  # REST adapter (required for UI)
  from execution_node.adapters.rest import create_exnode_router, ExNodeRouterConfig
  router = create_exnode_router(ExNodeRouterConfig(exnode_name="centrifuge"))

  # MCP adapter (for AI agents)
  from execution_node.adapters.mcp import create_exnode_mcp_server
  mcp = create_exnode_mcp_server()
  mcp.run()
"""

from .rest import ExNodeRouterConfig, create_exnode_router


# Lazy imports for optional adapters
def __getattr__(name: str):
    if name == "create_exnode_mcp_server":
        from .mcp import create_exnode_mcp_server

        return create_exnode_mcp_server
    if name == "ExNodeMCPConfig":
        from .mcp import ExNodeMCPConfig

        return ExNodeMCPConfig
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ExNodeMCPConfig",
    "ExNodeRouterConfig",
    # MCP (optional - requires fastmcp)
    "create_exnode_mcp_server",
    # REST (always available)
    "create_exnode_router",
]
