"""
Centrifuge ExNode - REST Adapter
> ExNodeFactory

FastAPI REST adapter for the Centrifuge ExNode Type.
REQUIRED for ExNodeFactory UI integration.

Supports multiple drivers (mock, plus any you register) through driver selection
at connect time.

Usage:
  from execution_node.ex_node_types.centrifuge.adapters.rest import router
  app.include_router(router, prefix="/centrifuge", tags=["centrifuge"])
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from execution_node.adapters.rest import (
    BaseUnitOpRequest,
    CommandResponse,
    ConnectRequest,
    DisconnectRequest,
    ExNodeRouterConfig,
    ExNodeState,
    StopRequest,
    create_exnode_router,
)

from .. import service
from ..drivers import list_drivers
from ..models import (
    CentrifugeConnectRequest,
    CentrifugeStatusResponse,
    DoorRequest,
    PlateRequest,
    ResourceForceSetRequest,
    ResourceOccupyRequest,
    ResourceReleaseRequest,
    SpinRequest,
    SwitchDriverRequest,
)
from ..resource_manager import ResourceConflictError

if TYPE_CHECKING:
    from pydantic import BaseModel

# =============================================================================
# Handler Functions
# =============================================================================


def _to_command_response(operation: str, result: dict[str, Any]) -> CommandResponse:
    """Map service result dict to standard REST command response."""
    return CommandResponse(
        success=result.get("success", False),
        message=result.get("message", "Unknown"),
        operation=operation,
        simulator=result.get("simulator", False),
        simulator_status=result.get("simulator_status"),
        driver=result.get("driver"),
        fallback=result.get("fallback"),  # lint_adapters: allow — pass-through
    )


async def status_handler() -> CentrifugeStatusResponse:
    """Get centrifuge status."""
    # Run on thread pool — get_status uses the hardware executor; never block the event loop
    # (otherwise long load_plate/spin calls freeze all HTTP endpoints on a single worker).
    status = await asyncio.to_thread(service.get_status)

    state_map = {
        0: ExNodeState.DISCONNECTED,
        1: ExNodeState.IDLE,
        2: ExNodeState.READY,
        3: ExNodeState.RUNNING,
        4: ExNodeState.ERROR,
        5: ExNodeState.E_STOP,
    }

    # Get messages from status
    messages = []
    last_msg = status.get("message") or status.get("last_message")
    if last_msg:
        messages = [str(last_msg)]

    return CentrifugeStatusResponse(
        exnode_type="centrifuge",
        state=state_map.get(status.get("state", 0), ExNodeState.DISCONNECTED),
        state_text=status.get("state_text", "UNKNOWN"),
        last_error=status.get("last_error"),
        last_messages=messages,
        # Connected driver's capability set (None when disconnected) so the UI can gate
        # its operation dropdown — e.g. a driver that never advertises "simple_spin".
        supported_operations=status.get("supported_operations"),
        # The service has always returned these three; the handler built a base
        # StatusResponse and dropped them, which left CentrifugeStatusResponse
        # declared but never constructed and the UI unable to show which driver is
        # connected or which buckets hold plates.
        driver=status.get("driver"),
        profile=status.get("profile"),
        buckets=status.get("buckets"),
    )


async def connect_handler(request: ConnectRequest) -> CommandResponse:
    """Connect to centrifuge with driver selection from device type."""
    _log = logging.getLogger(__name__)

    # Extract parameters from request
    device_id = getattr(request, "device_id", None)
    driver = getattr(request, "driver", None)
    profile = getattr(request, "profile", "default")
    timeout_s = getattr(request, "timeout_s", 60.0)

    _log.info(
        f"connect_handler: device_id={device_id}, driver={driver}, profile={profile}, "
        f"request={request}"
    )

    # If device_id provided, driver is auto-selected from database
    result = await asyncio.to_thread(
        service.initialize,
        driver=driver,
        profile=profile,
        timeout_s=timeout_s,
        device_id=device_id,
        simulator=getattr(request, "simulator", False),
    )
    return _to_command_response("connect", result)


async def disconnect_handler(request: DisconnectRequest) -> CommandResponse:
    """Disconnect from centrifuge."""
    simulator = getattr(request, "simulator", False)

    def _run() -> dict[str, Any]:
        try:
            from execution_node.core.executor import get_executor

            ex = get_executor()
            if ex.is_running:
                return ex.call(
                    lambda: service.disconnect(simulator=simulator),
                    timeout_s=20.0,
                )
        except TimeoutError:
            _log.warning("disconnect timed out on executor; dropping session")
        except Exception as exc:
            _log.warning("disconnect failed (%s); dropping session", exc)
        return service.drop_session(simulator=simulator)

    result = await asyncio.to_thread(_run)
    return _to_command_response("disconnect", result)


async def stop_handler(request: StopRequest) -> CommandResponse:
    """Emergency stop (P0)."""
    result = await asyncio.to_thread(
        service.stop,
        simulator=getattr(request, "simulator", False),
    )
    return _to_command_response("stop", result)


async def unit_op_handler(operation: str, request: BaseModel) -> CommandResponse:
    """Handle unit operations."""
    params = request.model_dump()
    timeout = params.pop("timeout_s", 60)
    params.pop("priority", None)
    simulator = params.pop("simulator", False)

    # Map operation names to service functions
    op_map = {
        "spin": lambda: service.spin(
            velocity_percent=params["velocity_percent"],
            time_seconds=params["time_seconds"],
            accel_percent=params.get("accel_percent", 50),
            decel_percent=params.get("decel_percent", 50),
            timeout_s=timeout,
            simulator=simulator,
        ),
        "spin_cycle": lambda: service.spin_cycle(
            velocity_percent=params["velocity_percent"],
            time_seconds=params["time_seconds"],
            accel_percent=params.get("accel_percent", 50),
            decel_percent=params.get("decel_percent", 50),
            timeout_s=timeout,
            simulator=simulator,
        ),
        "door_open": lambda: service.door_open(
            bucket_number=params.get("bucket_number", 1),
            timeout_s=timeout,
            simulator=simulator,
        ),
        "door_close": lambda: service.door_close(timeout_s=timeout, simulator=simulator),
        "load_plate": lambda: service.load_plate(
            bucket_number=params.get("bucket_number", 1),
            gripper_offset=params.get("gripper_offset", 8.0),
            plate_height=params.get("plate_height", 15.0),
            speed=params.get("speed", 0),
            options=params.get("options", 0),
            timeout_s=timeout,
            simulator=simulator,
        ),
        "unload_plate": lambda: service.unload_plate(
            bucket_number=params.get("bucket_number", 1),
            gripper_offset=params.get("gripper_offset", 8.0),
            plate_height=params.get("plate_height", 15.0),
            speed=params.get("speed", 0),
            options=params.get("options", 0),
            timeout_s=timeout,
            simulator=simulator,
        ),
    }

    handler = op_map.get(operation)
    if not handler:
        return CommandResponse(
            success=False,
            message=f"Unknown operation: {operation}",
            operation=operation,
        )

    try:
        result = await asyncio.to_thread(handler)
        return _to_command_response(operation, result)
    except Exception as e:
        return CommandResponse(
            success=False,
            message=str(e),
            operation=operation,
        )


# =============================================================================
# Create Router
# =============================================================================

config = ExNodeRouterConfig(
    exnode_name="centrifuge",
    unit_operations={
        "spin": SpinRequest,
        "spin_cycle": SpinRequest,
        "door_open": DoorRequest,
        "door_close": BaseUnitOpRequest,
        "load_plate": PlateRequest,
        "unload_plate": PlateRequest,
    },
    status_handler=status_handler,
    status_response_model=CentrifugeStatusResponse,
    # connect_handler is NOT set - we define a custom /connect endpoint below
    # that uses CentrifugeConnectRequest with device_id and driver fields
    disconnect_handler=disconnect_handler,
    stop_handler=stop_handler,
    unit_op_handler=unit_op_handler,
)

router = create_exnode_router(config)

# Remove the default /connect endpoint so we can replace it with our custom one
# that uses CentrifugeConnectRequest with device_id and driver fields
router.routes = [r for r in router.routes if not (hasattr(r, "path") and r.path == "/connect")]

# =============================================================================
# Custom /connect using CentrifugeConnectRequest (with device_id, driver)
# =============================================================================

_log = logging.getLogger(__name__)


@router.post("/connect", response_model=CommandResponse)
async def connect_with_driver_selection(request: CentrifugeConnectRequest):
    """
    Connect to centrifuge with driver selection.

    If device_id is provided, the driver is auto-selected from the device type in the database.
    The service will try the real driver first and fall back to mock if it fails.
    """
    _log.info(
        f"connect: device_id={request.device_id}, driver={request.driver}, "
        f"profile={request.profile}"
    )

    result = await asyncio.to_thread(
        service.initialize,
        driver=request.driver,
        profile=request.profile,
        timeout_s=request.timeout_s,
        device_id=request.device_id,
        simulator=request.simulator,
    )
    return _to_command_response("connect", result)


# =============================================================================
# Custom Endpoints
# =============================================================================


@router.post("/home", response_model=CommandResponse)
async def home(request: BaseUnitOpRequest = BaseUnitOpRequest()):
    """Home the centrifuge to reference positions."""
    result = service.home(timeout_s=float(request.timeout_s), simulator=request.simulator)
    return _to_command_response("home", result)


@router.post("/park", response_model=CommandResponse)
async def park(request: BaseUnitOpRequest = BaseUnitOpRequest()):
    """Move centrifuge to parking position."""
    result = service.park(timeout_s=float(request.timeout_s), simulator=request.simulator)
    return _to_command_response("park", result)


@router.post("/stop_spin", response_model=CommandResponse)
async def stop_spin(bucket_number: int = 1):
    """Stop current spin cycle (P0 - Emergency)."""
    result = service.stop_spin(bucket_number=bucket_number)
    return CommandResponse(
        success=result.get("success", False),
        message=result.get("message", "Unknown"),
        operation="stop_spin",
    )


@router.post("/abort", response_model=CommandResponse)
async def abort():
    """Abort current task and clear error state."""
    result = service.abort()
    return CommandResponse(
        success=result.get("success", False),
        message=result.get("message", "Unknown"),
        operation="abort",
    )


@router.post("/acknowledge_error", response_model=CommandResponse)
async def acknowledge_error():
    """Acknowledge and clear error state."""
    result = service.acknowledge_error()
    return CommandResponse(
        success=result.get("success", False),
        message=result.get("message", "Unknown"),
        operation="acknowledge_error",
    )


@router.post("/release_e_stop", response_model=CommandResponse)
async def release_e_stop(request: BaseUnitOpRequest = BaseUnitOpRequest()):
    """Clear software emergency latch and drop the driver session (re-Connect or switch driver)."""
    try:
        result = await asyncio.to_thread(service.release_e_stop, request.simulator)
    except Exception as exc:
        return CommandResponse(
            success=False,
            message=str(exc) or type(exc).__name__,
            operation="release_e_stop",
        )
    return _to_command_response("release_e_stop", result)


@router.get("/ready", response_model=dict)
async def get_ready_status():
    """Get detailed ready status including database connection and available drivers."""
    return await asyncio.to_thread(service.get_ready_status)


@router.get("/drivers", response_model=list[str])
async def get_available_drivers():
    """Get list of available centrifuge drivers."""
    return await asyncio.to_thread(list_drivers)


@router.post("/switch_driver", response_model=CommandResponse)
async def switch_driver(request: SwitchDriverRequest):
    """
    Switch to a different driver.

    Disconnects the current driver and connects with the specified one.
    No fallback to mock when explicitly switching drivers.
    """
    result = service.switch_driver(
        driver=request.driver,
        profile=request.profile,
        timeout_s=request.timeout_s,
    )
    return CommandResponse(
        success=result.get("success", False),
        message=result.get("message", "Unknown"),
        operation="switch_driver",
    )


# =============================================================================
# Resource Management Endpoints
# =============================================================================


@router.get("/resources", response_model=dict)
async def get_resources():
    """Get current state of all centrifuge resources (transfer_station, plate_1, plate_2)."""
    return await asyncio.to_thread(service.get_resources)


@router.post("/resources/occupy", response_model=dict)
async def occupy_resource(request: ResourceOccupyRequest):
    """Mark a resource as occupied (e.g. robot placed plate on transfer station)."""
    try:
        return service.occupy_resource(
            resource_name=request.resource_name,
            occupied_by=request.occupied_by,
        )
    except ResourceConflictError as e:
        return {"success": False, "message": str(e), "resource": request.resource_name}
    except (ValueError, RuntimeError) as e:
        return {"success": False, "message": str(e)}


@router.post("/resources/release", response_model=dict)
async def release_resource(request: ResourceReleaseRequest):
    """Mark a resource as empty (e.g. robot picked plate from transfer station)."""

    def _run():
        try:
            return service.release_resource(resource_name=request.resource_name)
        except ResourceConflictError as e:
            return {"success": False, "message": str(e), "resource": request.resource_name}
        except (ValueError, RuntimeError) as e:
            return {"success": False, "message": str(e)}

    return await asyncio.to_thread(_run)


@router.post("/resources/force_set", response_model=dict)
async def force_set_resource(request: ResourceForceSetRequest):
    """Force-set a resource state (for recovery / manual override)."""

    def _run():
        try:
            return service.force_set_resource(
                resource_name=request.resource_name,
                is_occupied=request.is_occupied,
                occupied_by=request.occupied_by,
                plate_barcode=request.plate_barcode,
            )
        except (ValueError, RuntimeError) as e:
            return {"success": False, "message": str(e)}

    return await asyncio.to_thread(_run)


@router.post("/resources/reset", response_model=dict)
async def reset_resources():
    """Reset all resources to empty (for recovery)."""

    def _run():
        try:
            return service.reset_resources()
        except RuntimeError as e:
            return {"success": False, "message": str(e)}

    return await asyncio.to_thread(_run)
