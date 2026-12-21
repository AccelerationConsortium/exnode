"""
FastAPI REST Adapter for {EXNODE_NAME}
> ExNodeFactory Template

This module provides the HTTP/REST API endpoints for the ExNode.
Adapters are strictly translation layers: they validate inputs and
delegate to the service layer. They MUST NOT access hardware directly.

Built on the shared router (``create_exnode_router``), which generates the
standard routes every ExNode answers, so they cannot be forgotten:

    GET  /status          status_handler
    POST /connect         connect_handler, with NodeConnectRequest
    POST /disconnect      disconnect_handler
    POST /stop            stop_handler (P0)
    POST /release_e_stop  release_handler (P0 recovery; the header's RELEASE)
    GET  /ready           ready_handler (which device this session holds)
    POST /<operation>     one per entry in ``unit_operations``, via unit_op_handler

All blocking service calls MUST be wrapped with ``asyncio.to_thread()``
to avoid blocking the FastAPI event loop.

TODO: Replace {EXNODE_NAME} / {exnode_name} with your device name.
TODO: Add your device-specific unit operations (see the bottom of this file).
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from execution_node.adapters.rest import (
    BaseUnitOpRequest,
    CommandResponse,
    ExNodeRouterConfig,
    ExNodeState,
    OperationResponse,
    StatusResponse,
    create_exnode_router,
)

from .. import EXNODE_TYPE_NAME, service
from ..models import NodeConnectRequest

if TYPE_CHECKING:
    from collections.abc import Callable

    from execution_node.adapters.rest import DisconnectRequest, StopRequest

_log = logging.getLogger(__name__)

# Maps the service layer's integer state to the standard ExNodeState enum.
_STATE_MAP = {
    0: ExNodeState.DISCONNECTED,
    1: ExNodeState.IDLE,
    2: ExNodeState.READY,
    3: ExNodeState.RUNNING,
    4: ExNodeState.ERROR,
    5: ExNodeState.E_STOP,
}


def _to_command_response(operation: str, result: dict) -> OperationResponse:
    """Map a service result onto the reply, keeping what the operation returned.

    The standard fields come from the result as usual. The result's other keys
    (a connect's ``device_id`` and ``profile``, a read's values) are added on
    top, because ``OperationResponse`` keeps extra fields where the plain
    ``CommandResponse`` would drop them. A key named like a standard field is
    not copied twice, so it can never change that field's value.
    """
    extras = {k: v for k, v in result.items() if k not in CommandResponse.model_fields}
    return OperationResponse(
        success=result.get("success", False),
        message=result.get("message", ""),
        operation=operation,
        simulator=result.get("simulator", False),
        simulator_status=result.get("simulator_status"),
        # Which driver actually connected, and whether a mock stood in for it,
        # so a caller never has to assume the real hardware answered.
        driver=result.get("driver"),
        fallback=result.get("fallback"),
        **extras,
    )


async def _call(operation: str, fn: Callable[..., dict], **kwargs: Any) -> OperationResponse:
    """Run a blocking service call off the event loop and answer with its result.

    A refused or failed operation is an answer, not a server fault: it comes
    back as ``success: false`` with the reason instead of an HTTP 500, the way
    every real ExNode Type's routes report it.
    """
    try:
        result = await asyncio.to_thread(fn, **kwargs)
    except Exception as exc:
        return OperationResponse(success=False, message=str(exc), operation=operation)
    return _to_command_response(operation, result)


# =============================================================================
# Standard Handlers (the router mounts these on the standard paths)
# =============================================================================


async def status_handler() -> StatusResponse:
    """Get current device status (non-blocking).

    Build the response explicitly; do NOT splat the raw service dict into
    StatusResponse. The service returns an integer ``state`` and no
    ``exnode_type``, while StatusResponse requires ``exnode_type`` and an
    ``ExNodeState`` enum, so ``StatusResponse(**status)`` raises ValidationError
    (HTTP 500) on the most-polled endpoint.
    """
    status = await asyncio.to_thread(service.get_status)

    messages = []
    last_msg = status.get("message") or status.get("last_message")
    if last_msg:
        messages = [str(last_msg)]

    return StatusResponse(
        exnode_type=EXNODE_TYPE_NAME,
        state=_STATE_MAP.get(status.get("state", 0), ExNodeState.DISCONNECTED),
        state_text=status.get("state_text", "UNKNOWN"),
        last_error=status.get("last_error"),
        last_messages=messages,
        supported_operations=status.get("supported_operations"),
    )


async def connect_handler(request: NodeConnectRequest) -> OperationResponse:
    """Connect to the device.

    Forward ``driver`` and ``device_id``. Dropping them is how every connect
    becomes a mock: the service never sees the device row, so it never learns
    the real driver or binds the session to the device the UI scopes on.
    """
    return await _call(
        "connect",
        service.initialize,
        driver=request.driver,
        profile=request.profile,
        timeout_s=float(request.timeout_s),
        device_id=request.device_id,
        fallback_to_mock=request.fallback_to_mock,
        simulator=request.simulator,
    )


async def disconnect_handler(request: DisconnectRequest) -> OperationResponse:
    """Disconnect from the device."""
    return await _call("disconnect", service.disconnect, simulator=request.simulator)


async def stop_handler(request: StopRequest) -> OperationResponse:
    """Emergency stop (P0, bypasses the executor queue). Written never to raise."""
    result = await asyncio.to_thread(service.stop, simulator=request.simulator)
    return _to_command_response("stop", result)


async def release_handler(request: BaseUnitOpRequest) -> OperationResponse:
    """Clear the E_STOP latch. REQUIRED: the shared header's RELEASE posts here.

    The header offers RELEASE for every ExNode it can latch, so a node with a
    /stop and no /release_e_stop leaves an operator stuck on a 404.
    """
    result = await asyncio.to_thread(service.release_e_stop, simulator=request.simulator)
    return _to_command_response("release_e_stop", result)


async def ready_handler() -> dict[str, Any]:
    """Which device this session holds; the UI scopes its listings on it."""
    return await asyncio.to_thread(service.get_ready_status)


# =============================================================================
# Unit Operations
#
# One entry per operation in both places: the request model it accepts, and the
# service call it makes. The router generates ``POST /<name>`` for each, and
# every one goes through ``_call``.
# =============================================================================

_UNIT_OP_REQUESTS: dict[str, type[BaseUnitOpRequest]] = {
    "home": BaseUnitOpRequest,
    "park": BaseUnitOpRequest,
    "abort": BaseUnitOpRequest,
    "acknowledge_error": BaseUnitOpRequest,
    # TODO: add yours, e.g. "shake_for": ShakeForRequest (defined in models.py)
}

_UNIT_OP_CALLS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "home": lambda r: {"fn": service.home, "timeout_s": float(r.timeout_s)},
    "park": lambda r: {"fn": service.park, "timeout_s": float(r.timeout_s)},
    "abort": lambda _r: {"fn": service.abort},
    "acknowledge_error": lambda _r: {"fn": service.acknowledge_error},
    # TODO: add the matching call, e.g.
    #   "shake_for": lambda r: {
    #       "fn": service.<shake_for>, "duration_s": r.duration_s, "rpm": r.rpm,
    #       "timeout_s": float(r.timeout_s),
    #   },
}


async def unit_op_handler(operation: str, request: BaseUnitOpRequest) -> OperationResponse:
    """Dispatch a generated ``POST /<operation>`` to its service call."""
    build = _UNIT_OP_CALLS.get(operation)
    if build is None:
        return OperationResponse(
            success=False, message=f"Unknown operation: {operation}", operation=operation
        )
    kwargs = build(request)
    fn = kwargs.pop("fn")
    return await _call(operation, fn, simulator=request.simulator, **kwargs)


# =============================================================================
# Router (mounted by the core API at /{exnode_name})
# =============================================================================

router = create_exnode_router(
    ExNodeRouterConfig(
        exnode_name=EXNODE_TYPE_NAME,
        unit_operations=_UNIT_OP_REQUESTS,
        unit_op_response_model=OperationResponse,
        status_handler=status_handler,
        connect_handler=connect_handler,
        connect_request_model=NodeConnectRequest,
        connect_response_model=OperationResponse,
        disconnect_handler=disconnect_handler,
        stop_handler=stop_handler,
        release_handler=release_handler,
        release_response_model=OperationResponse,
        ready_handler=ready_handler,
        unit_op_handler=unit_op_handler,
    )
)

# =============================================================================
# Device-Specific Endpoints (only for what a unit operation cannot express)
# =============================================================================

# Most device operations belong in _UNIT_OP_REQUESTS above. Mount a route by hand
# only when it is not an operation, such as a read-only listing. Anything that
# touches hardware or writes a task is a POST; a GET only reads memory.
#
# @router.get("/your_listing", response_model=dict)
# async def your_listing():
#     return await asyncio.to_thread(service.<your_listing>)


# =============================================================================
# Resource Management Endpoints (optional)
# =============================================================================

# TODO: If your device uses a resource manager, add endpoints for:
#   GET  /resources           - query all resource states
#   POST /resources/occupy    - mark resource as occupied
#   POST /resources/release   - mark resource as empty
#   POST /resources/force_set - manual override for recovery
#   POST /resources/reset     - reset all to empty
#
# See centrifuge/adapters/rest.py for a full reference implementation.
