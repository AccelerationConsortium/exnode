"""
Incubator ExNode - MCP Adapter

Exposes incubator unit operations as MCP tools for AI agent integration, with
typed parameters so an agent sees what each operation actually takes.

Usage with Cursor (project ``.cursor/mcp.json``) or Claude Desktop:
    {
        "mcpServers": {
            "inheco-incubator": {
                "type": "stdio",
                "command": "python",
                "args": ["-m", "execution_node.ex_node_types.incubator.adapters.mcp"],
                "cwd": "${workspaceFolder}",
                "env": {"PYTHONPATH": "${workspaceFolder}/src"},
                "envFile": "${workspaceFolder}/.env"
            }
        }
    }

    Run manually: python -m execution_node.ex_node_types.incubator.adapters.mcp

AI agents can then use tools like:
    - incubator_status()
    - incubator_connect(driver="PLR_inheco")
    - incubator_open_drawer(drawer_id=2)
    - incubator_set_temperature(celsius=37.0)
"""

from __future__ import annotations

import logging
from typing import Any

_log = logging.getLogger(__name__)

# Try to import FastMCP
try:
    from fastmcp import FastMCP

    FASTMCP_AVAILABLE = True
except ImportError:
    FASTMCP_AVAILABLE = False
    FastMCP = None  # type: ignore

from execution_node.core.executor import get_executor

from .. import service


def register_incubator_tools(mcp: FastMCP) -> None:
    """Register MCP tools for the incubator: connection, drawers, climate, safety."""

    # =========================================================================
    # Connection
    # =========================================================================

    @mcp.tool()
    def incubator_status() -> dict[str, Any]:
        """
        Get the current status of the incubator.

        Returns the execution state (DISCONNECTED, IDLE, READY, RUNNING, ERROR,
        E_STOP), whether the device is ready, the connected driver, and any
        error message. Served from in-memory state — does not touch hardware.

        Returns:
            state, ready, driver, message.
        """
        return service.get_status()

    @mcp.tool()
    def incubator_connect(
        driver: str | None = None,
        profile: str = "default",
        timeout_s: float = 60.0,
        device_id: int | None = None,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Connect the incubator to its hardware.

        Args:
            driver: "PLR_inheco" (direct TCP via pylabrobot) or "mock". None
                auto-selects from the device's configuration.
            profile: Device profile to use.
            timeout_s: Connection timeout in seconds.
            device_id: Explicit devices.id; omit to auto-discover by host IP.
            simulator: Validate without touching hardware.

        Returns:
            success, driver, message.
        """
        return service.initialize(
            driver=driver,
            profile=profile,
            timeout_s=timeout_s,
            device_id=device_id,
            simulator=simulator,
        )

    @mcp.tool()
    def incubator_disconnect(simulator: bool = False) -> dict[str, Any]:
        """
        Disconnect the incubator from its hardware.

        Releases the driver session.

        Returns:
            success, message.
        """
        return service.disconnect(simulator=simulator)

    @mcp.tool()
    def incubator_access_state() -> dict[str, Any]:
        """
        Get drawer occupancy and which drawer (if any) is currently open.

        Read-only. Use before open_drawer to see whether another drawer is
        already open — only one may be open at a time.

        Returns:
            open_drawer_id (None if all closed) and per-drawer occupancy.
        """
        return service.get_access_state()

    # =========================================================================
    # Drawers
    # =========================================================================

    @mcp.tool()
    def incubator_open_drawer(
        drawer_id: int,
        reserved: bool = False,
        plate_id: int | None = None,
        timeout_s: float = 120.0,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Open a drawer.

        Only one drawer may be open at a time; opening a second is refused
        rather than closing the first.

        Args:
            drawer_id: Drawer to open.
            reserved: Reserve the drawer for a specific plate.
            plate_id: Plate this drawer is reserved for, when reserved=True.
            timeout_s: Operation timeout in seconds.
            simulator: Validate without moving hardware.

        Returns:
            success, drawer_id, message.
        """
        return service.open_drawer(
            drawer_id=drawer_id,
            reserved=reserved,
            plate_id=plate_id,
            timeout_s=timeout_s,
            simulator=simulator,
        )

    @mcp.tool()
    def incubator_close_drawer(
        drawer_id: int,
        plate_id: int | None = None,
        timeout_s: float = 120.0,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Close a drawer.

        Only one drawer can be open at a time; naming it makes the caller say
        which one it means, and the close is refused if a different drawer is
        the open one.

        Args:
            drawer_id: Drawer to close (must be the open one).
            plate_id: Plate now occupying the drawer, to record occupancy.
                Omit if the drawer is being closed empty.
            timeout_s: Operation timeout in seconds.
            simulator: Validate without moving hardware.

        Returns:
            success, drawer_id, message.
        """
        return service.close_drawer(
            drawer_id=drawer_id,
            plate_id=plate_id,
            timeout_s=timeout_s,
            simulator=simulator,
        )

    # =========================================================================
    # Climate
    # =========================================================================

    @mcp.tool()
    def incubator_set_temperature(
        celsius: float,
        timeout_s: float = 60.0,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Set the incubator temperature setpoint and start heating.

        Args:
            celsius: Target temperature in degrees Celsius.
            timeout_s: Operation timeout in seconds.
            simulator: Validate without touching hardware.

        Returns:
            success, celsius, message.
        """
        return service.set_temperature(celsius=celsius, timeout_s=timeout_s, simulator=simulator)

    @mcp.tool()
    def incubator_stop_temperature_control(
        timeout_s: float = 60.0, simulator: bool = False
    ) -> dict[str, Any]:
        """
        Stop temperature control. The chamber drifts to ambient.

        Returns:
            success, message.
        """
        return service.stop_temperature_control(timeout_s=timeout_s, simulator=simulator)

    @mcp.tool()
    def incubator_read_environment(
        timeout_s: float = 30.0, simulator: bool = False
    ) -> dict[str, Any]:
        """
        Read the current chamber environment.

        Returns:
            temperature and whatever else the connected driver reports.
        """
        return service.read_environment(timeout_s=timeout_s, simulator=simulator)

    # =========================================================================
    # Safety and recovery
    # =========================================================================

    @mcp.tool()
    def incubator_stop(simulator: bool = False) -> dict[str, Any]:
        """
        EMERGENCY STOP the incubator.

        P0: bypasses the queue and places the hardware in a safe state. Latches
        E_STOP and drops the driver session — call incubator_release_e_stop()
        then incubator_connect() to recover.

        Returns:
            success, message.
        """
        return service.stop(simulator=simulator)

    @mcp.tool()
    def incubator_abort() -> dict[str, Any]:
        """
        Abort the current incubator operation (controlled stop).

        Halts the in-progress operation while staying connected. For a
        hardware-level emergency stop use incubator_stop() instead.

        Returns:
            success, message.
        """
        return service.abort()

    @mcp.tool()
    def incubator_acknowledge_error() -> dict[str, Any]:
        """
        Acknowledge and clear the current error state.

        Transitions out of ERROR without a full reconnect. Use once the
        underlying condition has been resolved.

        Returns:
            success, message.
        """
        return service.acknowledge_error()

    @mcp.tool()
    def incubator_release_e_stop(simulator: bool = False) -> dict[str, Any]:
        """
        Clear the latched emergency-stop state so the incubator can reconnect.

        incubator_stop() latches E_STOP and drops the driver session, and
        nothing clears that latch on its own. Confirm the hardware is safe
        first: this clears the software latch only. Call incubator_connect()
        afterwards.

        Returns:
            success, message.
        """
        return service.release_e_stop(simulator=simulator)

    _log.info("Registered incubator MCP tools")


def create_incubator_mcp_server() -> FastMCP:
    """
    Create an MCP server for the incubator ExNode.

    Ensures the executor is running, registers all tools, and returns the
    configured FastMCP instance.
    """
    if not FASTMCP_AVAILABLE:
        raise ImportError(
            'FastMCP is required for MCP adapters. Install with: pip install -e ".[mcp]"'
        )

    # Every unit operation runs on this one executor thread (docs/ARCHITECTURE.md §5).
    executor = get_executor()
    if not executor.is_running:
        executor.start()

    mcp = FastMCP(name="incubator-exnode")
    register_incubator_tools(mcp)
    return mcp


def main() -> None:
    """Run the incubator MCP server over stdio."""
    import sys

    if not FASTMCP_AVAILABLE:
        sys.stderr.write(
            "ERROR: FastMCP is required. Install with: "
            'pip install -e ".[mcp]" or pip install "fastmcp>=0.1.0"\n'
        )
        raise SystemExit(1)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        stream=sys.stderr,
    )

    # Load repo .env (DATABASE_URL, SCILA_IP) when cwd is the project root
    try:
        from pathlib import Path

        from dotenv import load_dotenv

        for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parents[5] / ".env"):
            if candidate.exists():
                load_dotenv(candidate)
                _log.info("Loaded environment from %s", candidate)
                break
    except ImportError:
        pass

    mcp = create_incubator_mcp_server()
    _log.info("Starting Incubator (Inheco) MCP server...")
    mcp.run()


if __name__ == "__main__":
    main()
