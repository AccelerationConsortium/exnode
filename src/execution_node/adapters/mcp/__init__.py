"""
MCP (Model Context Protocol) Adapter for ExNodeFactory
> ExNodeFactory Adapters

Exposes ExNode Unit Operations as MCP tools for AI agent integration.

MCP enables AI assistants (Claude, etc.) to discover and invoke
laboratory device operations in a type-safe manner.

Usage:
    # Run as MCP server
    python -m execution_node.adapters.mcp

    # Or integrate with FastMCP
    from execution_node.adapters.mcp import create_exnode_mcp_server
    mcp = create_exnode_mcp_server()
"""

from .base import (
    ExNodeMCPConfig,
    create_exnode_mcp_server,
    register_exnode_tools,
)

__all__ = [
    "ExNodeMCPConfig",
    "create_exnode_mcp_server",
    "register_exnode_tools",
]
