"""
ExNodeFactory MCP Server Entry Point

Run with:
    python -m execution_node.adapters.mcp

Or configure in Claude Desktop:
    {
        "mcpServers": {
            "exnode": {
                "command": "python",
                "args": ["-m", "execution_node.adapters.mcp"]
            }
        }
    }
"""

from .base import main

if __name__ == "__main__":
    main()
