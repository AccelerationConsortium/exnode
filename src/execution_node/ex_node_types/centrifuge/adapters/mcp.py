"""
Centrifuge ExNode - MCP Adapter

Exposes centrifuge unit operations as MCP tools for AI agent integration.
This extends the generic MCP adapter with centrifuge-specific tool definitions
that have proper parameter typing for better AI understanding.

Usage with Cursor (project ``.cursor/mcp.json``) or Claude Desktop:
    {
        "mcpServers": {
            "centrifuge": {
                "type": "stdio",
                "command": "/path/to/your/venv/bin/python",
                "args": ["-m", "execution_node.ex_node_types.centrifuge.adapters.mcp"],
                "cwd": "${workspaceFolder}",
                "env": {"PYTHONPATH": "${workspaceFolder}/src"},
                "envFile": "${workspaceFolder}/.env"
            }
        }
    }

    Run manually: python -m execution_node.ex_node_types.centrifuge.adapters.mcp

AI agents can then use tools like:
    - centrifuge_status()
    - centrifuge_connect(device_id=<the centrifuge's devices row>)
    - centrifuge_spin(velocity_percent=50, time_seconds=60)
    - centrifuge_load_plate(bucket_number=1)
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

from execution_node.core.executor import Executor, get_executor, set_executor

from .. import service

# =============================================================================
# Input validation
# =============================================================================
#
# Validating input is one of the three things the adapter contract allows an
# adapter to do (scripts/lint_adapters.py). REST gets this from its Pydantic
# request models; the MCP surface had nothing, so an agent asking for
# velocity_percent=500 or bucket_number=99 created a task row and reached the
# executor before the driver refused it. These mirror the REST bounds in
# centrifuge/models.py exactly rather than inventing stricter ones, so the two
# surfaces agree on what a valid request is.


def _require_range(name: str, value: float, low: float | None, high: float | None) -> None:
    """Reject a numeric argument outside its documented range."""
    if low is not None and value < low:
        raise ValueError(f"{name} must be >= {low}, got {value}")
    if high is not None and value > high:
        raise ValueError(f"{name} must be <= {high}, got {value}")


def _require_a_real_target(device_id: int | None, simulator: bool) -> None:
    """Refuse a real connect that names no device.

    With no device_id and no driver, ``service.initialize`` resolves to the mock
    driver and reports success, so every later spin "succeeds" while the
    centrifuge never moves. The Prefect flows refuse the same case (centrifuge_spin_flow.py).
    ``simulator=True`` with no device is someone deliberately asking for a dry run.
    """
    if device_id is None and not simulator:
        raise ValueError(
            "device_id is required to connect to real hardware. Without it the "
            "centrifuge falls back to the mock driver and nothing moves, while every "
            "operation reports success. Pass the centrifuge's device_id from the "
            "devices table, or pass simulator=True if a dry run is what you meant."
        )


def _check_spin_params(
    velocity_percent: int, time_seconds: int, accel_percent: int, decel_percent: int
) -> None:
    """Bounds shared by spin and spin_cycle (models.SpinRequest)."""
    _require_range("velocity_percent", velocity_percent, 0, 100)
    _require_range("time_seconds", time_seconds, 1, None)
    _require_range("accel_percent", accel_percent, 0, 100)
    _require_range("decel_percent", decel_percent, 0, 100)


def register_centrifuge_tools(mcp: FastMCP) -> None:
    """
    Register centrifuge-specific MCP tools with proper typing.

    This provides more specific tool definitions than the generic
    auto-discovery, giving AI agents better parameter information.
    """

    @mcp.tool()
    def centrifuge_status() -> dict[str, Any]:
        """
        Get the current status of the centrifuge.

        Returns the execution state, whether the device is ready,
        current profile, and any error messages.

        Returns:
            state: Current state (DISCONNECTED, IDLE, READY, RUNNING, ERROR, E_STOP)
            state_text: Human-readable state description
            is_ready: Whether the centrifuge is ready for operations
            profile: Currently loaded device profile
            last_error: Last error message if any
        """
        return service.get_status()

    @mcp.tool()
    def centrifuge_connect(
        device_id: int | None = None,
        profile: str = "default",
        timeout_seconds: int = 30,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Connect to the centrifuge hardware.

        device_id is required unless simulator=True: it picks the driver and
        profile from the device's row in the database. A connect with neither
        is refused, because it would attach the mock driver and report success.

        Args:
            device_id:       The centrifuge's id in the devices table. Look it up;
                             ids differ between databases.
            profile:         Device profile name (default: "default").
                             Only needed to override the profile in the device row.
            timeout_seconds: Maximum time to wait for connection (1-300, default: 30).
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether connection succeeded.
            message: Status message.
        """
        _require_range("timeout_seconds", timeout_seconds, 1, 300)
        _require_a_real_target(device_id, simulator)
        return service.initialize(
            profile=profile,
            timeout_s=timeout_seconds,
            device_id=device_id,
            simulator=simulator,
        )

    @mcp.tool()
    def centrifuge_disconnect(simulator: bool = False) -> dict[str, Any]:
        """
        Disconnect from the centrifuge hardware.

        Safely releases the hardware connection. The centrifuge should
        be idle before disconnecting.

        Returns:
            success: Whether disconnection succeeded
            message: Status message
        """
        return service.disconnect(simulator=simulator)

    @mcp.tool()
    def centrifuge_home(timeout_seconds: int = 30, simulator: bool = False) -> dict[str, Any]:
        """
        Home the centrifuge to its reference position.

        Moves all axes to their home positions. The centrifuge must
        be connected before homing.

        Args:
            timeout_seconds: Maximum time to wait (default: 30)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether homing completed
            message: Status message
        """
        return service.home(timeout_s=timeout_seconds, simulator=simulator)

    @mcp.tool()
    def centrifuge_park(timeout_seconds: int = 30, simulator: bool = False) -> dict[str, Any]:
        """
        Move the centrifuge to parking position.

        Moves the centrifuge to a safe parking position, typically
        used before shutdown or maintenance.

        Args:
            timeout_seconds: Maximum time to wait (default: 30)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether parking completed
            message: Status message
        """
        return service.park(timeout_s=timeout_seconds, simulator=simulator)

    @mcp.tool()
    def centrifuge_door_open(
        bucket_number: int = 1,
        timeout_seconds: int = 30,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Open the centrifuge door to access a specific bucket.

        Rotates the rotor to position the specified bucket at the
        door opening and opens the door for plate access.

        Args:
            bucket_number: Which bucket to access (1 or 2)
            timeout_seconds: Maximum time to wait (default: 30)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether door opened successfully
            message: Status message
        """
        _require_range("bucket_number", bucket_number, 1, 2)
        return service.door_open(
            bucket_number=bucket_number, timeout_s=timeout_seconds, simulator=simulator
        )

    @mcp.tool()
    def centrifuge_door_close(timeout_seconds: int = 30, simulator: bool = False) -> dict[str, Any]:
        """
        Close the centrifuge door.

        Closes the door after plate loading/unloading operations.
        The door must be closed before spinning.

        Args:
            timeout_seconds: Maximum time to wait (default: 30)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether door closed successfully
            message: Status message
        """
        return service.door_close(timeout_s=timeout_seconds, simulator=simulator)

    @mcp.tool()
    def centrifuge_load_plate(
        bucket_number: int = 1,
        gripper_offset: float = 8.0,
        plate_height: float = 15.0,
        timeout_seconds: int = 60,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Load a plate into the centrifuge bucket.

        Loads a microplate into the specified bucket position.
        The door should be open before calling this.

        Args:
            bucket_number: Target bucket (1 or 2)
            gripper_offset: Gripper offset in mm (default: 8.0)
            plate_height: Plate height in mm (default: 15.0)
            timeout_seconds: Maximum time to wait (default: 60)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether plate was loaded
            message: Status message
        """
        _require_range("bucket_number", bucket_number, 1, 2)
        return service.load_plate(
            bucket_number=bucket_number,
            gripper_offset=gripper_offset,
            plate_height=plate_height,
            timeout_s=timeout_seconds,
            simulator=simulator,
        )

    @mcp.tool()
    def centrifuge_unload_plate(
        bucket_number: int = 1,
        gripper_offset: float = 8.0,
        plate_height: float = 15.0,
        timeout_seconds: int = 60,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Unload a plate from the centrifuge bucket.

        Removes a microplate from the specified bucket position.
        The door should be open before calling this.

        Args:
            bucket_number: Source bucket (1 or 2)
            gripper_offset: Gripper offset in mm (default: 8.0)
            plate_height: Plate height in mm (default: 15.0)
            timeout_seconds: Maximum time to wait (default: 60)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether plate was unloaded
            message: Status message
        """
        _require_range("bucket_number", bucket_number, 1, 2)
        return service.unload_plate(
            bucket_number=bucket_number,
            gripper_offset=gripper_offset,
            plate_height=plate_height,
            timeout_s=timeout_seconds,
            simulator=simulator,
        )

    @mcp.tool()
    def centrifuge_spin(
        velocity_percent: int,
        time_seconds: int,
        accel_percent: int = 50,
        decel_percent: int = 50,
        timeout_seconds: int = 300,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Run a spin cycle on the centrifuge.

        Spins the loaded plates at the specified velocity for the
        given duration. The door must be closed and plates must be
        balanced between buckets.

        Args:
            velocity_percent: Spin velocity as percentage of max (0-100)
            time_seconds: Spin duration in seconds (minimum: 1)
            accel_percent: Acceleration rate percentage (0-100, default: 50)
            decel_percent: Deceleration rate percentage (0-100, default: 50)
            timeout_seconds: Maximum time to wait for completion (default: 300)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether spin completed successfully
            message: Status message with spin details

        Example:
            # Spin at 50% velocity for 60 seconds
            centrifuge_spin(velocity_percent=50, time_seconds=60)

            # High-speed spin with slow deceleration
            centrifuge_spin(velocity_percent=100, time_seconds=120, decel_percent=20)
        """
        _check_spin_params(velocity_percent, time_seconds, accel_percent, decel_percent)
        return service.spin(
            velocity_percent=velocity_percent,
            time_seconds=time_seconds,
            accel_percent=accel_percent,
            decel_percent=decel_percent,
            timeout_s=timeout_seconds,
            simulator=simulator,
        )

    @mcp.tool()
    def centrifuge_spin_cycle(
        velocity_percent: int,
        time_seconds: int,
        accel_percent: int = 50,
        decel_percent: int = 50,
        timeout_seconds: int = 300,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Run a full spin cycle on the centrifuge.

        Loads plate 1 from the transfer station, spins at the specified velocity
        for the given duration, then unloads — a single compound operation. This is
        the spin you almost always want on a plate-loading centrifuge. (The separate
        centrifuge_spin tool is a reserved standalone rotor spin for hardware that offers one.)

        Args:
            velocity_percent: Spin velocity as percentage of max (0-100)
            time_seconds: Spin duration in seconds (minimum: 1)
            accel_percent: Acceleration rate percentage (0-100, default: 50)
            decel_percent: Deceleration rate percentage (0-100, default: 50)
            timeout_seconds: Maximum time to wait for completion (default: 300)
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success: Whether the spin cycle completed successfully
            message: Status message with spin details

        Example:
            # Full cycle at 50% velocity for 60 seconds
            centrifuge_spin_cycle(velocity_percent=50, time_seconds=60)
        """
        _check_spin_params(velocity_percent, time_seconds, accel_percent, decel_percent)
        return service.spin_cycle(
            velocity_percent=velocity_percent,
            time_seconds=time_seconds,
            accel_percent=accel_percent,
            decel_percent=decel_percent,
            timeout_s=timeout_seconds,
            simulator=simulator,
        )

    # =========================================================================
    # Safety
    # =========================================================================

    @mcp.tool()
    def centrifuge_stop_spin(
        bucket_number: int = 1,
        simulator: bool = False,
    ) -> dict[str, Any]:
        """
        Stop the current spin cycle immediately (P0 — emergency).

        Halts the rotor as quickly as possible and opens the specified bucket
        for access. Use this when a running spin must be interrupted.
        For a full hardware-level power cut, use centrifuge_stop() instead.

        Args:
            bucket_number: Bucket to open after stopping (1 or 2, default: 1).
            simulator:       Dry run: validate and record the operation but skip the
                             physical command. Use to rehearse a sequence safely.

        Returns:
            success:       Whether the spin was stopped.
            message:       Status message.
            bucket_number: The bucket that was opened.
        """
        _require_range("bucket_number", bucket_number, 1, 2)
        return service.stop_spin(bucket_number=bucket_number, simulator=simulator)

    @mcp.tool()
    def centrifuge_stop(simulator: bool = False) -> dict[str, Any]:
        """
        EMERGENCY STOP — immediately cuts power to the centrifuge.

        Use only when safety requires an immediate halt. Re-initialisation
        (centrifuge_connect) is required before further use.

        For stopping a running spin while keeping the device powered,
        use centrifuge_stop_spin() instead.

        Returns:
            success: Whether the stop command was sent.
            message: Status message.
        """
        return service.stop(simulator=simulator)

    @mcp.tool()
    def centrifuge_abort() -> dict[str, Any]:
        """
        Abort the current centrifuge operation (controlled stop).

        Halts any in-progress operation and keeps the device connected.
        Call centrifuge_home() afterward to return to a known safe position.

        For a hardware-level emergency stop, use centrifuge_stop() instead.

        Returns:
            success: Whether abort was acknowledged.
            message: Status message.
        """
        return service.abort()

    # =========================================================================
    # Recovery
    # =========================================================================

    @mcp.tool()
    def centrifuge_acknowledge_error() -> dict[str, Any]:
        """
        Acknowledge and clear the current error state.

        Transitions the device out of ERROR state without a full reconnect.
        Use when the error condition has been resolved manually and the
        device is in a known safe position.

        After acknowledging, call centrifuge_home() before resuming operations.

        Returns:
            success: Whether the error was cleared.
            message: Status message.
        """
        return service.acknowledge_error()

    @mcp.tool()
    def centrifuge_release_e_stop(simulator: bool = False) -> dict[str, Any]:
        """
        Clear the latched emergency-stop state so the device can be reconnected.

        centrifuge_stop() latches E_STOP and drops the driver session. Nothing
        clears that latch on its own, so without this an MCP client can stop the
        centrifuge but never bring it back -- recovery needed a REST call or the UI.

        Confirm the hardware is physically safe first: this only clears the
        software latch. Call centrifuge_connect() afterwards to attach a fresh
        driver, then centrifuge_home() before resuming operations.

        Returns:
            success: Whether the latch was cleared.
            message: Status message.
        """
        return service.release_e_stop(simulator=simulator)

    # =========================================================================
    # Resources
    # =========================================================================

    @mcp.tool()
    def centrifuge_get_resources() -> dict[str, Any]:
        """
        Get the current state of all centrifuge resources (buckets and
        transfer station).

        Use this to check which slots are occupied before planning a
        load or unload operation.

        Returns:
            resources: Dict mapping resource_name → state details.
        """
        return service.get_resources()

    _log.info("Registered centrifuge-specific MCP tools")


def create_centrifuge_mcp_server() -> FastMCP:
    """
    Create an MCP server specifically for the centrifuge ExNode.

    This provides a more focused tool set compared to the generic
    ExNodeFactory server.

    Returns:
        FastMCP server configured for centrifuge operations
    """
    if not FASTMCP_AVAILABLE:
        raise ImportError("FastMCP is required. Install with: pip install fastmcp")

    # Ensure executor is running
    try:
        executor = get_executor()
        if not executor.is_running:
            executor.start()
    except Exception:
        executor = Executor()
        executor.start()
        set_executor(executor)

    mcp = FastMCP(
        name="Centrifuge ExNode",
        version="1.0.0",
    )

    register_centrifuge_tools(mcp)

    return mcp


def main() -> None:
    """Run the centrifuge MCP server on stdio."""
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

    # Load repo .env (DATABASE_URL, etc.) when cwd is the project root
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

    mcp = create_centrifuge_mcp_server()
    _log.info("Starting Centrifuge MCP server...")
    mcp.run()


if __name__ == "__main__":
    main()
