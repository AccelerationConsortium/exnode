"""
FastAPI REST Adapter for Scila (Inheco Scila Incubator)
> ExNodeFactory

Translation layer only: validate inputs and delegate to the service layer.
All blocking service calls are wrapped with asyncio.to_thread().
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter

from execution_node.adapters.rest import (
    BaseUnitOpRequest,
    CommandResponse,
    ConnectRequest,
    DisconnectRequest,
    ExNodeState,
    StatusResponse,
    StopRequest,
)

from .. import models, service

router = APIRouter()


def _to_command_response(operation: str, result: dict) -> models.IncubatorOperationResponse:
    """Map a service result onto the REST response, keeping the result's fields.

    The standard fields are set exactly as before this response carried extras:
    ``success`` and ``message`` from the result, ``operation`` from the route,
    the rest at their defaults. A result key with a standard field's name (a
    connect result's ``driver``, a simulated run's ``simulator``) is therefore
    not copied, so no existing reply value changes; only new keys are added.
    """
    extras = {k: v for k, v in result.items() if k not in CommandResponse.model_fields}
    return models.IncubatorOperationResponse(
        success=result.get("success", False),
        message=result.get("message", ""),
        operation=operation,
        **extras,
    )


# =============================================================================
# Standard endpoints
# =============================================================================

_STATE_MAP = {
    0: ExNodeState.DISCONNECTED,
    1: ExNodeState.IDLE,
    2: ExNodeState.READY,
    3: ExNodeState.RUNNING,
    4: ExNodeState.ERROR,
    5: ExNodeState.E_STOP,
}


@router.get("/status", response_model=StatusResponse)
async def status_handler() -> StatusResponse:
    status = await asyncio.to_thread(service.get_status)
    last_msg = status.get("message") or status.get("last_message")
    return StatusResponse(
        exnode_type="incubator",
        state=_STATE_MAP.get(status.get("state", 0), ExNodeState.DISCONNECTED),
        state_text=status.get("state_text", "UNKNOWN"),
        last_error=status.get("last_error"),
        last_messages=[str(last_msg)] if last_msg else [],
        supported_operations=status.get("supported_operations"),
    )


@router.post("/connect", response_model=models.IncubatorOperationResponse)
async def connect_handler(request: ConnectRequest) -> CommandResponse:
    result = await asyncio.to_thread(
        service.initialize,
        driver=request.driver,
        profile=request.profile,
        timeout_s=float(request.timeout_s),
        device_id=request.device_id,
        simulator=request.simulator,
    )
    return _to_command_response("connect", result)


@router.post("/disconnect", response_model=models.IncubatorOperationResponse)
async def disconnect_handler(request: DisconnectRequest) -> CommandResponse:
    result = await asyncio.to_thread(
        service.disconnect,
        simulator=request.simulator,
    )
    return _to_command_response("disconnect", result)


@router.post("/stop", response_model=models.IncubatorOperationResponse)
async def stop_handler(request: StopRequest) -> CommandResponse:
    result = await asyncio.to_thread(
        service.stop,
        simulator=request.simulator,
    )
    return _to_command_response("stop", result)


@router.post("/abort", response_model=models.IncubatorOperationResponse)
async def abort_handler():
    result = await asyncio.to_thread(service.abort)
    return _to_command_response("abort", result)


@router.post("/acknowledge_error", response_model=models.IncubatorOperationResponse)
async def acknowledge_error_handler():
    result = await asyncio.to_thread(service.acknowledge_error)
    return _to_command_response("acknowledge_error", result)


@router.post("/release_e_stop", response_model=models.IncubatorOperationResponse)
async def release_e_stop_handler(request: BaseUnitOpRequest = BaseUnitOpRequest()):
    try:
        result = await asyncio.to_thread(service.release_e_stop, request.simulator)
    except Exception as exc:
        return CommandResponse(
            success=False,
            message=str(exc) or type(exc).__name__,
            operation="release_e_stop",
        )
    return _to_command_response("release_e_stop", result)


@router.get("/ready")
async def get_ready_status():
    return await asyncio.to_thread(service.get_ready_status)


@router.get("/drivers", response_model=list[str])
async def get_available_drivers(device_id: int | None = None):
    """Drivers an operator may choose, scoped to ``device_id`` when given.

    Unscoped (no ``device_id``) returns every registered driver, which is what
    a caller asking "what can this ExNode Type do" wants. The UI passes the
    selected device so it is only offered drivers declared for that machine.
    """
    return await asyncio.to_thread(service.available_drivers_for_device, device_id)


@router.get("/capabilities")
async def get_device_capabilities(device_id: int | None = None):
    """Unit Operations a device's machine has, WITHOUT connecting to it.

    ``/status`` can only speak for the driver currently connected, so a client
    rendering the page before Connect has nothing to go on. This answers from the
    device row instead -- see :func:`service.supported_operations_for_device`.

    ``supported_operations`` is ``null`` when the device does not identify a known
    machine: UNKNOWN, not "none". A client must keep offering the full set in that
    case rather than hide controls.
    """
    supported = await asyncio.to_thread(service.supported_operations_for_device, device_id)
    return {"device_id": device_id, "supported_operations": supported}


# =============================================================================
# Incubator endpoints
# =============================================================================


@router.get("/access_state")
async def access_state_handler():
    return await asyncio.to_thread(service.get_access_state)


@router.post("/set_temperature", response_model=models.IncubatorOperationResponse)
async def set_temperature_handler(request: models.SetTemperatureRequest):
    result = await asyncio.to_thread(
        service.set_temperature,
        celsius=request.celsius,
        timeout_s=float(request.timeout_s),
    )
    return _to_command_response("set_temperature", result)


@router.post("/stop_temperature_control", response_model=models.IncubatorOperationResponse)
async def stop_temperature_control_handler(
    request: models.TimeoutRequest = models.TimeoutRequest(),
):
    result = await asyncio.to_thread(
        service.stop_temperature_control,
        timeout_s=float(request.timeout_s),
    )
    return _to_command_response("stop_temperature_control", result)


@router.post("/maintenance", response_model=models.IncubatorOperationResponse)
async def maintenance_handler(
    request: models.MaintenanceRequest = models.MaintenanceRequest(),
):
    result = await asyncio.to_thread(
        service.maintenance,
        timeout_s=float(request.timeout_s),
    )
    return _to_command_response("maintenance", result)


@router.post("/open_drawer", response_model=models.IncubatorOperationResponse)
async def open_drawer_handler(request: models.DrawerRequest):
    result = await asyncio.to_thread(
        service.open_drawer,
        drawer_id=request.drawer_id,
        timeout_s=float(request.timeout_s),
        reserved=request.reserved,
        plate_id=request.plate_id,
    )
    return _to_command_response("open_drawer", result)


@router.post("/close_drawer", response_model=models.IncubatorOperationResponse)
async def close_drawer_handler(request: models.CloseDrawerRequest):
    result = await asyncio.to_thread(
        service.close_drawer,
        drawer_id=request.drawer_id,
        timeout_s=float(request.timeout_s),
        plate_id=request.plate_id,
    )
    return _to_command_response("close_drawer", result)


@router.post("/read_environment", response_model=models.IncubatorOperationResponse)
async def read_environment_handler(
    request: models.ReadEnvironmentRequest = models.ReadEnvironmentRequest(),
):
    result = await asyncio.to_thread(
        service.read_environment,
        timeout_s=float(request.timeout_s),
    )
    return _to_command_response("read_environment", result)


# =============================================================================
# Resource Management endpoints
# =============================================================================


@router.get("/resources")
async def get_resources_handler():
    return await asyncio.to_thread(service.get_resources)


@router.post("/resources/occupy", response_model=models.IncubatorOperationResponse)
async def occupy_resource_handler(request: models.ResourceOccupyRequest):
    result = await asyncio.to_thread(
        service.occupy_resource,
        resource_name=request.resource_name,
        occupied_by=request.occupied_by,
    )
    return _to_command_response("occupy_resource", result)


@router.post("/resources/release", response_model=models.IncubatorOperationResponse)
async def release_resource_handler(request: models.ResourceReleaseRequest):
    result = await asyncio.to_thread(
        service.release_resource,
        resource_name=request.resource_name,
    )
    return _to_command_response("release_resource", result)


@router.post("/resources/force_set", response_model=models.IncubatorOperationResponse)
async def force_set_resource_handler(request: models.ResourceForceSetRequest):
    result = await asyncio.to_thread(
        service.force_set_resource,
        resource_name=request.resource_name,
        is_occupied=request.is_occupied,
        occupied_by=request.occupied_by,
        plate_barcode=request.plate_barcode,
    )
    return _to_command_response("force_set_resource", result)


@router.post("/resources/reset", response_model=models.IncubatorOperationResponse)
async def reset_resources_handler():
    result = await asyncio.to_thread(service.reset_resources)
    return _to_command_response("reset_resources", result)
