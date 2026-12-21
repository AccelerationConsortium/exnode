"""
Centrifuge ExNode - Prefect Adapter (HTTP)
> ExNodeFactory

Prefect 3 tasks that call the centrifuge ExNode REST API over HTTP.
Runs in a separate Docker container — never imports the service layer directly.

Architecture:
    Prefect task (Docker container)
        ↓  HTTP POST /centrifuge/...
    ExNode REST API (host:8881)
        ↓  centrifuge service layer
    Centrifuge hardware (via its driver)

Adapter contract (strictly followed):
    validate input → call exactly one REST endpoint → return result
    NO retries, NO batching, NO branching on outcome.
    Retries are a flow-level concern (configure on @flow or @task at the flow side).

Usage in a Prefect 3 flow:
    from execution_node.ex_node_types.centrifuge.adapters.prefect import (
        centrifuge_connect,
        centrifuge_spin,
        centrifuge_disconnect,
    )
    from execution_node.adapters.prefect import ExNodeAPIClient
    from prefect import flow

    @flow(name="centrifuge-spin-run")
    def spin_flow(velocity: int = 50, duration: int = 60):
        client = ExNodeAPIClient()
        centrifuge_connect(client)
        centrifuge_spin(client, velocity_percent=velocity, time_seconds=duration)
        centrifuge_disconnect(client)

Requirements:
    pip install -r docker/adapters/prefect/requirements.txt
"""

from __future__ import annotations

from typing import Any

try:
    from prefect import get_run_logger, task

    PREFECT_AVAILABLE = True
except ImportError:
    PREFECT_AVAILABLE = False
    task = None  # type: ignore
    get_run_logger = None  # type: ignore

from execution_node.adapters.prefect import ExNodeAPIClient, ExNodeAPIError


def _task(name: str):
    """Wrap in @task(name=...) when Prefect is available, else pass-through."""
    if PREFECT_AVAILABLE:
        return task(name=name)

    def _identity(fn):
        return fn

    return _identity


# =============================================================================
# Connection Tasks
# =============================================================================


@_task("centrifuge-connect")
def centrifuge_connect(
    client: ExNodeAPIClient,
    profile: str = "default",
    timeout_s: float = 60.0,
    simulator: bool = False,
    device_id: int | None = None,
) -> dict[str, Any]:
    """
    Prefect task: Connect and initialise the centrifuge.

    Calls POST /centrifuge/connect on the ExNode REST API.

    Args:
        client:    Shared ExNodeAPIClient for this flow run.
        profile:   Driver profile name (default: "default").
        timeout_s: Connection timeout passed to the service layer.
        device_id: The devices row to connect, which picks its configured
                   driver. Sent only when given, so the body is unchanged for
                   a caller that relies on discovery.

    Returns:
        API response dict with ``success`` and ``message`` keys.

    Raises:
        ExNodeAPIError: If the API returns a non-2xx response.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Connecting to centrifuge (profile=%s)", profile)
    body: dict[str, Any] = {"profile": profile, "timeout_s": timeout_s, "simulator": simulator}
    if device_id is not None:
        body["device_id"] = device_id
    result = client.post("centrifuge/connect", body)
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/connect", 200, result.get("message", "unknown"))
    return result


@_task("centrifuge-disconnect")
def centrifuge_disconnect(client: ExNodeAPIClient, simulator: bool = False) -> dict[str, Any]:
    """
    Prefect task: Disconnect the centrifuge.

    Calls POST /centrifuge/disconnect. Safe to call even if not connected.

    Args:
        client: Shared ExNodeAPIClient for this flow run.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Disconnecting centrifuge")
    return client.post("centrifuge/disconnect", {"simulator": simulator})


@_task("centrifuge-status")
def centrifuge_status(client: ExNodeAPIClient) -> dict[str, Any]:
    """
    Prefect task: Get centrifuge status (read-only, P3).

    Calls GET /centrifuge/status.

    Args:
        client: Shared ExNodeAPIClient for this flow run.

    Returns:
        Status dict with ``state``, ``message``, and ``driver_initialized`` keys.
    """
    return client.get("centrifuge/status")


# =============================================================================
# Movement Tasks
# =============================================================================


@_task("centrifuge-home")
def centrifuge_home(
    client: ExNodeAPIClient,
    timeout_s: float = 60.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Home the centrifuge (move to reference position).

    Args:
        client:    Shared ExNodeAPIClient.
        timeout_s: Operation timeout.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Homing centrifuge")
    result = client.post("centrifuge/home", {"timeout_s": timeout_s, "simulator": simulator})
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/home", 200, result.get("message", "unknown"))
    return result


@_task("centrifuge-park")
def centrifuge_park(
    client: ExNodeAPIClient,
    timeout_s: float = 30.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Park the centrifuge (safe storage position).

    Args:
        client:    Shared ExNodeAPIClient.
        timeout_s: Operation timeout.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Parking centrifuge")
    result = client.post("centrifuge/park", {"timeout_s": timeout_s, "simulator": simulator})
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/park", 200, result.get("message", "unknown"))
    return result


# =============================================================================
# Door Tasks
# =============================================================================


@_task("centrifuge-door-open")
def centrifuge_door_open(
    client: ExNodeAPIClient,
    bucket_number: int = 1,
    timeout_s: float = 30.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Open the centrifuge door to access a bucket.

    Args:
        client:        Shared ExNodeAPIClient.
        bucket_number: Bucket to access (1 or 2).
        timeout_s:     Operation timeout.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Opening centrifuge door (bucket %d)", bucket_number)
    result = client.post(
        "centrifuge/door_open",
        {"bucket_number": bucket_number, "timeout_s": timeout_s, "simulator": simulator},
    )
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/door_open", 200, result.get("message", "unknown"))
    return result


@_task("centrifuge-door-close")
def centrifuge_door_close(
    client: ExNodeAPIClient,
    timeout_s: float = 30.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Close the centrifuge door.

    Args:
        client:    Shared ExNodeAPIClient.
        timeout_s: Operation timeout.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Closing centrifuge door")
    result = client.post("centrifuge/door_close", {"timeout_s": timeout_s, "simulator": simulator})
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/door_close", 200, result.get("message", "unknown"))
    return result


# =============================================================================
# Plate Tasks
# =============================================================================


@_task("centrifuge-load-plate")
def centrifuge_load_plate(
    client: ExNodeAPIClient,
    bucket_number: int = 1,
    gripper_offset: float = 8.0,
    plate_height: float = 15.0,
    speed: int = 0,
    timeout_s: float = 60.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Load a microplate into the centrifuge bucket.

    Args:
        client:         Shared ExNodeAPIClient.
        bucket_number:  Target bucket (1 or 2).
        gripper_offset: Gripper offset in mm.
        plate_height:   Plate height in mm.
        speed:          Loading speed (0=slow, 1=medium, 2=fast).
        timeout_s:      Operation timeout.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Loading plate into centrifuge bucket %d", bucket_number)
    result = client.post(
        "centrifuge/load_plate",
        {
            "bucket_number": bucket_number,
            "gripper_offset": gripper_offset,
            "plate_height": plate_height,
            "speed": speed,
            "timeout_s": timeout_s,
            "simulator": simulator,
        },
    )
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/load_plate", 200, result.get("message", "unknown"))
    return result


@_task("centrifuge-unload-plate")
def centrifuge_unload_plate(
    client: ExNodeAPIClient,
    bucket_number: int = 1,
    gripper_offset: float = 8.0,
    plate_height: float = 15.0,
    speed: int = 0,
    timeout_s: float = 60.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Unload a microplate from the centrifuge bucket.

    Args:
        client:         Shared ExNodeAPIClient.
        bucket_number:  Source bucket (1 or 2).
        gripper_offset: Gripper offset in mm.
        plate_height:   Plate height in mm.
        speed:          Unloading speed (0=slow, 1=medium, 2=fast).
        timeout_s:      Operation timeout.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Unloading plate from centrifuge bucket %d", bucket_number)
    result = client.post(
        "centrifuge/unload_plate",
        {
            "bucket_number": bucket_number,
            "gripper_offset": gripper_offset,
            "plate_height": plate_height,
            "speed": speed,
            "timeout_s": timeout_s,
            "simulator": simulator,
        },
    )
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/unload_plate", 200, result.get("message", "unknown"))
    return result


# =============================================================================
# Spin Tasks
# =============================================================================


@_task("centrifuge-spin")
def centrifuge_spin(
    client: ExNodeAPIClient,
    velocity_percent: int,
    time_seconds: int,
    accel_percent: int = 50,
    decel_percent: int = 50,
    timeout_s: float = 300.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Execute a centrifugation spin cycle.

    Args:
        client:           Shared ExNodeAPIClient.
        velocity_percent: Spin velocity 0-100%.
        time_seconds:     Spin duration in seconds.
        accel_percent:    Acceleration ramp 0-100%.
        decel_percent:    Deceleration ramp 0-100%.
        timeout_s:        Operation timeout (should exceed spin duration + ramps).

    Returns:
        API response dict with ``success`` key.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Spinning centrifuge: %d%% for %ds", velocity_percent, time_seconds)
    body: dict[str, Any] = {
        "velocity_percent": velocity_percent,
        "time_seconds": time_seconds,
        "accel_percent": accel_percent,
        "decel_percent": decel_percent,
        "timeout_s": timeout_s,
        "simulator": simulator,
    }
    result = client.post("centrifuge/spin", body)
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/spin", 200, result.get("message", "unknown"))
    if PREFECT_AVAILABLE:
        get_run_logger().info("Centrifuge spin completed")
    return result


@_task("centrifuge-spin-cycle")
def centrifuge_spin_cycle(
    client: ExNodeAPIClient,
    velocity_percent: int,
    time_seconds: int,
    accel_percent: int = 50,
    decel_percent: int = 50,
    timeout_s: float = 300.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Execute a full centrifugation spin cycle.

    Loads plate 1 from the transfer station, spins, then unloads — the compound
    operation plate-loading centrifuges support. This is the spin flows should use; the
    standalone ``centrifuge_spin`` is reserved for hardware exposing a simple spin.

    Args:
        client:           Shared ExNodeAPIClient.
        velocity_percent: Spin velocity 0-100%.
        time_seconds:     Spin duration in seconds.
        accel_percent:    Acceleration ramp 0-100%.
        decel_percent:    Deceleration ramp 0-100%.
        timeout_s:        Operation timeout (should exceed spin duration + ramps).

    Returns:
        API response dict with ``success`` key.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Spin cycle: %d%% for %ds", velocity_percent, time_seconds)
    body: dict[str, Any] = {
        "velocity_percent": velocity_percent,
        "time_seconds": time_seconds,
        "accel_percent": accel_percent,
        "decel_percent": decel_percent,
        "timeout_s": timeout_s,
        "simulator": simulator,
    }
    result = client.post("centrifuge/spin_cycle", body)
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/spin_cycle", 200, result.get("message", "unknown"))
    if PREFECT_AVAILABLE:
        get_run_logger().info("Centrifuge spin cycle completed")
    return result


@_task("centrifuge-stop-spin")
def centrifuge_stop_spin(
    client: ExNodeAPIClient,
    bucket_number: int = 1,
    simulator: bool = False,
) -> dict[str, Any]:
    """
    Prefect task: Stop an in-progress spin (controlled stop).

    Args:
        client:        Shared ExNodeAPIClient.
        bucket_number: Bucket to open after stopping (1 or 2, default: 1).

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Stopping centrifuge spin")
    return client.post(
        "centrifuge/stop_spin",
        {"bucket_number": bucket_number, "simulator": simulator},
    )


@_task("centrifuge-emergency-stop")
def centrifuge_emergency_stop(client: ExNodeAPIClient, simulator: bool = False) -> dict[str, Any]:
    """
    Prefect task: Emergency stop (P0 — bypasses queue).

    Use only when safety requires immediate halt.
    Requires re-initialization before further operations.

    Args:
        client: Shared ExNodeAPIClient.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().warning("EMERGENCY STOP sent to centrifuge")
    return client.post("centrifuge/stop", {"simulator": simulator})


@_task("centrifuge-abort")
def centrifuge_abort(client: ExNodeAPIClient, simulator: bool = False) -> dict[str, Any]:
    """
    Prefect task: Abort the current centrifuge operation (controlled stop).

    Halts any in-progress operation and keeps the device connected.
    Does not raise on failure — abort is best-effort.

    Args:
        client: Shared ExNodeAPIClient.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Aborting centrifuge operation")
    return client.post("centrifuge/abort", {"simulator": simulator})


@_task("centrifuge-acknowledge-error")
def centrifuge_acknowledge_error(
    client: ExNodeAPIClient, simulator: bool = False
) -> dict[str, Any]:
    """
    Prefect task: Acknowledge and clear the current error state.

    Transitions the device out of ERROR state without a full reconnect.
    Call centrifuge_home() before resuming operations.

    Args:
        client: Shared ExNodeAPIClient.

    Returns:
        API response dict.
    """
    if PREFECT_AVAILABLE:
        get_run_logger().info("Acknowledging centrifuge error")
    result = client.post("centrifuge/acknowledge_error", {"simulator": simulator})
    if not result.get("success", True):
        raise ExNodeAPIError("centrifuge/acknowledge_error", 200, result.get("message", "unknown"))
    return result


@_task("centrifuge-get-resources")
def centrifuge_get_resources(client: ExNodeAPIClient) -> dict[str, Any]:
    """
    Prefect task: Get the current state of all centrifuge resources.

    Returns bucket and transfer station occupancy. Use before planning
    a load or unload to confirm the target slot is available.

    Args:
        client: Shared ExNodeAPIClient.

    Returns:
        API response dict with ``resources`` key.
    """
    return client.get("centrifuge/resources")
