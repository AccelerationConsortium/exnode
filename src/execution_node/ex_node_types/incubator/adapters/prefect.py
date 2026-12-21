"""
Incubator ExNode - Prefect Adapter (HTTP)
> ExNodeFactory

Prefect 3 tasks that call the incubator ExNode REST API over HTTP. Runs in a
separate Docker container — never imports the service layer directly.

Adapter contract (strictly followed):
    validate input → call exactly one REST endpoint → return result
    NO retries, NO batching, NO branching on outcome.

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


def _log_info(msg: str, *args: Any) -> None:
    if PREFECT_AVAILABLE:
        get_run_logger().info(msg, *args)


def _check(result: dict[str, Any], endpoint: str) -> dict[str, Any]:
    if not result.get("success", True):
        raise ExNodeAPIError(endpoint, 200, result.get("message", "unknown"))
    return result


# =============================================================================
# Incubator tasks
# =============================================================================


@_task("incubator-connect")
def incubator_connect(
    client: ExNodeAPIClient,
    device_id: int | None = None,
    driver: str | None = None,
    profile: str = "default",
    timeout_s: float = 30.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """Connect the incubator. POST /incubator/connect."""
    _log_info("Connecting incubator (device_id=%s driver=%s)", device_id, driver)
    body: dict[str, Any] = {"profile": profile, "timeout_s": timeout_s, "simulator": simulator}
    if device_id is not None:
        body["device_id"] = device_id
    if driver is not None:
        body["driver"] = driver
    return _check(client.post("incubator/connect", body), "incubator/connect")


@_task("incubator-disconnect")
def incubator_disconnect(client: ExNodeAPIClient, simulator: bool = False) -> dict[str, Any]:
    """Disconnect the incubator. POST /incubator/disconnect."""
    return _check(
        client.post("incubator/disconnect", {"simulator": simulator}), "incubator/disconnect"
    )


@_task("incubator-status")
def incubator_status(client: ExNodeAPIClient) -> dict[str, Any]:
    """GET /incubator/status."""
    return client.get("incubator/status")


@_task("incubator-access-state")
def incubator_access_state(client: ExNodeAPIClient) -> dict[str, Any]:
    """GET /incubator/access_state (hardware-free, poll-safe)."""
    return client.get("incubator/access_state")


@_task("incubator-open-drawer")
def incubator_open_drawer(
    client: ExNodeAPIClient,
    drawer_id: int,
    timeout_s: float = 60.0,
    reserved: bool = False,
    plate_id: int | None = None,
    simulator: bool = False,
) -> dict[str, Any]:
    """Open a drawer. POST /incubator/open_drawer."""
    _log_info("Opening drawer %s", drawer_id)
    body: dict[str, Any] = {
        "drawer_id": drawer_id,
        "timeout_s": timeout_s,
        "reserved": reserved,
        "plate_id": plate_id,
        "simulator": simulator,
    }
    return _check(client.post("incubator/open_drawer", body), "incubator/open_drawer")


@_task("incubator-close-drawer")
def incubator_close_drawer(
    client: ExNodeAPIClient,
    drawer_id: int,
    timeout_s: float = 60.0,
    plate_id: int | None = None,
    simulator: bool = False,
) -> dict[str, Any]:
    """Close a drawer by id. POST /incubator/close_drawer.

    Refused if a different drawer is the open one.
    """
    _log_info("Closing drawer %s", drawer_id)
    body: dict[str, Any] = {
        "drawer_id": drawer_id,
        "timeout_s": timeout_s,
        "plate_id": plate_id,
        "simulator": simulator,
    }
    return _check(client.post("incubator/close_drawer", body), "incubator/close_drawer")


@_task("incubator-set-temperature")
def incubator_set_temperature(
    client: ExNodeAPIClient,
    celsius: float,
    timeout_s: float = 15.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """Set the temperature setpoint. POST /incubator/set_temperature."""
    body = {"celsius": celsius, "timeout_s": timeout_s, "simulator": simulator}
    return _check(client.post("incubator/set_temperature", body), "incubator/set_temperature")


@_task("incubator-stop-temperature-control")
def incubator_stop_temperature_control(
    client: ExNodeAPIClient,
    timeout_s: float = 15.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """Disable heating/cooling. POST /incubator/stop_temperature_control."""
    body = {"timeout_s": timeout_s, "simulator": simulator}
    return _check(
        client.post("incubator/stop_temperature_control", body),
        "incubator/stop_temperature_control",
    )


@_task("incubator-read-environment")
def incubator_read_environment(
    client: ExNodeAPIClient,
    timeout_s: float = 10.0,
    simulator: bool = False,
) -> dict[str, Any]:
    """Read environment. POST /incubator/read_environment."""
    body = {"timeout_s": timeout_s, "simulator": simulator}
    return _check(client.post("incubator/read_environment", body), "incubator/read_environment")


# =============================================================================
# Incubator recovery tasks
# =============================================================================


@_task("incubator-abort")
def incubator_abort(client: ExNodeAPIClient) -> dict[str, Any]:
    """Abort the current operation (controlled stop). POST /incubator/abort."""
    return _check(client.post("incubator/abort", {}), "incubator/abort")


@_task("incubator-acknowledge-error")
def incubator_acknowledge_error(client: ExNodeAPIClient) -> dict[str, Any]:
    """Clear the ERROR state without reconnecting. POST /incubator/acknowledge_error."""
    return _check(client.post("incubator/acknowledge_error", {}), "incubator/acknowledge_error")


@_task("incubator-release-e-stop")
def incubator_release_e_stop(client: ExNodeAPIClient, simulator: bool = False) -> dict[str, Any]:
    """Clear the incubator's latched E_STOP. POST /incubator/release_e_stop.

    ``incubator_stop`` latches E_STOP and drops the driver session; a flow needs
    this before it can reconnect.
    """
    return _check(
        client.post("incubator/release_e_stop", {"simulator": simulator}),
        "incubator/release_e_stop",
    )
