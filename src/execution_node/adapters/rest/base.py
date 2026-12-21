"""
Generic FastAPI REST Adapter for ExNode Types

This module provides a factory function to create REST API routers for any ExNode Type.
The UI requires these endpoints to communicate with ExNode instances.

Standard Endpoints (generated automatically):
  GET  /status           - Get current ExNode status
  POST /connect          - Connect to hardware
  POST /disconnect       - Disconnect from hardware
  POST /stop             - Emergency stop
  POST /{unit_operation} - Execute a unit operation

Custom Endpoints:
  ExNode Types can extend the router with additional endpoints specific to their devices.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

# =============================================================================
# Common Models (used by all ExNode Types)
# =============================================================================


class ExNodeState(str, Enum):
    """Standard ExNode execution states per ARCHITECTURE.md"""

    DISCONNECTED = "disconnected"
    IDLE = "idle"
    READY = "ready"
    RUNNING = "running"
    ERROR = "error"
    E_STOP = "e_stop"


class StatusResponse(BaseModel):
    """Standard status response for all ExNode Types"""

    exnode_type: str
    exnode_instance_id: str | None = None
    state: ExNodeState
    state_text: str
    current_operation: str | None = None
    last_error: str | None = None
    last_messages: list[str] = []
    # Unit Operation names the connected driver supports; None when unknown/disconnected.
    # The UI uses this to gate its operation dropdown to the driver's capabilities.
    supported_operations: list[str] | None = None

    class Config:
        use_enum_values = True


class CommandResponse(BaseModel):
    """Standard response for command endpoints"""

    success: bool
    message: str
    operation: str | None = None
    duration_ms: int | None = None
    simulator: bool = False
    simulator_status: str | None = None
    # Driver actually connected (e.g. after connect). Lets callers detect when a
    # mock was substituted for a requested real driver instead of assuming the
    # real hardware connected: ``fallback`` True when a mock stood in. lint_adapters: allow
    # The service decides that; the adapter only reports it. lint_adapters: allow
    driver: str | None = None
    fallback: bool | None = None  # lint_adapters: allow — field, not logic


class OperationResponse(CommandResponse):
    """A command response that keeps the fields the operation returned.

    FastAPI filters a response to its declared model, so a route declaring
    ``CommandResponse`` silently drops everything a service result carries
    beyond the standard fields: a measured value, a list of names, the drawers
    still open after a close. Nothing is logged, and the caller sees a success
    with no data. ``extra="allow"`` lets those fields through, and a new
    operation's fields arrive without a model change.

    Declare it (or a subclass named for the type) on any route whose operation
    returns more than "it worked". Copy only the result's non-standard keys onto
    it, so a result key that happens to share a standard field's name never
    changes that field's value.
    """

    model_config = ConfigDict(extra="allow")


class ConnectRequest(BaseModel):
    """Standard connect request"""

    profile: str = Field(default="default", description="Device profile to use")
    timeout_s: int = Field(default=30, ge=1, le=300, description="Connection timeout")
    simulator: bool = Field(
        default=False,
        description="If true, acknowledge command from executor but skip physical device command",
    )
    driver: str | None = Field(
        default=None, description="Driver to use (auto-selected from DB if omitted)"
    )
    device_id: int | None = Field(
        default=None, description="Device ID from database (for auto-driver selection)"
    )


class DisconnectRequest(BaseModel):
    """Standard disconnect request"""

    timeout_s: int = Field(default=30, ge=1, le=300)
    simulator: bool = Field(
        default=False,
        description="If true, acknowledge command from executor but skip physical device command",
    )


class StopRequest(BaseModel):
    """Emergency stop request (P0 priority)"""

    reason: str | None = Field(default=None, description="Reason for stop")
    simulator: bool = Field(
        default=False,
        description="If true, acknowledge command from executor but skip physical device command",
    )


class BaseUnitOpRequest(BaseModel):
    """Base class for unit operation requests"""

    timeout_s: int = Field(default=60, ge=1, le=3600, description="Operation timeout")
    priority: int = Field(
        default=2, ge=0, le=3, description="Priority: 0=E_STOP, 1=Manual, 2=Auto, 3=Sensor"
    )
    simulator: bool = Field(
        default=False,
        description="If true, acknowledge command from executor but skip physical device command",
    )


# =============================================================================
# Router Configuration
# =============================================================================


@dataclass
class ExNodeRouterConfig:
    """Configuration for creating an ExNode REST router"""

    exnode_name: str | None = None

    # Unit operations: name -> request model class
    # If None, uses BaseUnitOpRequest
    unit_operations: dict[str, type[BaseModel] | None] = None

    #: Response model for the generated unit-operation routes.
    #:
    #: Defaults to ``CommandResponse``, which carries only success/message/
    #: operation/simulator/driver. FastAPI FILTERS the response to this model, so
    #: an ExNode Type whose operations return a payload -- measured values, a list
    #: of names, an XML document -- must supply a model that keeps those fields,
    #: or they are dropped between the service and the caller with nothing logged.
    #: The plate reader does exactly that (its reads return image folder paths and
    #: its data operations return results); see ``PlateReaderOperationResponse``.
    unit_op_response_model: type[BaseModel] | None = None

    # Optional: Custom endpoint handlers
    # These override the default stub implementations
    status_handler: Callable | None = None
    #: Response model for GET /status. Override when an ExNode Type returns a
    #: StatusResponse SUBCLASS with extra fields — FastAPI filters the response
    #: to the declared model, so leaving this at the base silently drops them.
    status_response_model: type[StatusResponse] = StatusResponse
    connect_handler: Callable | None = None
    #: Request and response models for POST /connect. A type whose connect takes
    #: more than the core fields (a host and port, a mock opt-in) subclasses
    #: ConnectRequest and sets it here, instead of deleting the generated route
    #: and writing its own. Leaving both unset keeps the route exactly as before.
    connect_request_model: type[BaseModel] = ConnectRequest
    connect_response_model: type[BaseModel] | None = None
    disconnect_handler: Callable | None = None
    stop_handler: Callable | None = None
    #: Handler for POST /release_e_stop, which clears an E_STOP latch. The shared
    #: header shows RELEASE for every node it can latch, so a node with /stop and
    #: no release strands the operator on a 404. Set it and the route is
    #: generated next to /stop. Left unset, no route is added, which keeps the
    #: types that mount their own release route exactly as they are.
    release_handler: Callable | None = None
    release_response_model: type[BaseModel] | None = None
    #: Handler for GET /ready, which the UI polls to learn which device each
    #: session holds (``session_device_id``). Generated only when set.
    ready_handler: Callable | None = None
    unit_op_handler: Callable | None = None  # Generic handler for unit ops

    def __post_init__(self):
        if not self.exnode_name:
            raise ValueError("ExNodeRouterConfig requires exnode_name")
        if self.unit_operations is None:
            self.unit_operations = {}


# =============================================================================
# Router Factory
# =============================================================================


def _add_optional_session_routes(router: APIRouter, config: ExNodeRouterConfig) -> None:
    """POST /release_e_stop and GET /ready, each only when its handler is set.

    Opt-in so that a type which mounts its own versions of these routes keeps
    them unchanged: generating a second route on the same path would shadow it.
    """
    if config.release_handler:
        release_handler = config.release_handler

        @router.post(
            "/release_e_stop", response_model=config.release_response_model or CommandResponse
        )
        async def release_e_stop(request: BaseUnitOpRequest = BaseUnitOpRequest()):
            """Clear the E_STOP latch. The shared header's RELEASE button posts here."""
            return await release_handler(request)

    if config.ready_handler:
        ready_handler = config.ready_handler

        @router.get("/ready", response_model=dict)
        async def get_ready_status():
            """Which device this session holds; the UI scopes its listings on it."""
            return await ready_handler()


def create_exnode_router(config: ExNodeRouterConfig) -> APIRouter:
    """
    Create a FastAPI router for an ExNode Type.

    This generates standard endpoints that the UI expects:
      GET  /status
      POST /connect
      POST /disconnect
      POST /stop
      POST /{unit_operation} for each registered unit operation

    Args:
        config: Router configuration with ExNode name and unit operations

    Returns:
        FastAPI APIRouter with all endpoints configured

    Example:
        config = ExNodeRouterConfig(
            exnode_name="centrifuge",
            unit_operations={
                "spin": SpinRequest,
                "load_plate": PlateRequest,
            }
        )
        router = create_exnode_router(config)
        app.include_router(router, prefix="/centrifuge")
    """

    router = APIRouter()
    exnode_name = config.exnode_name

    # -------------------------------------------------------------------------
    # GET /status
    # -------------------------------------------------------------------------
    @router.get("/status", response_model=config.status_response_model)
    async def get_status():
        """Get current ExNode status."""
        if config.status_handler:
            return await config.status_handler()

        # Default stub response
        return StatusResponse(
            exnode_type=exnode_name,
            state=ExNodeState.DISCONNECTED,
            state_text="Not connected (stub implementation)",
            last_messages=[f"This is a template for {exnode_name}. Implement status_handler."],
        )

    # -------------------------------------------------------------------------
    # POST /connect
    # -------------------------------------------------------------------------
    def create_connect_endpoint(req_model: type[BaseModel]):
        # Built in a closure so the request annotation can be the configured
        # model; FastAPI reads it to validate the body and publish its schema.
        @router.post("/connect", response_model=config.connect_response_model or CommandResponse)
        async def connect(request: req_model):
            """Connect to hardware."""
            if config.connect_handler:
                return await config.connect_handler(request)

            return CommandResponse(
                success=False,
                message=f"Connect not implemented for {exnode_name}. Implement connect_handler.",
                operation="connect",
            )

        return connect

    create_connect_endpoint(config.connect_request_model)

    # -------------------------------------------------------------------------
    # POST /disconnect
    # -------------------------------------------------------------------------
    @router.post("/disconnect", response_model=CommandResponse)
    async def disconnect(request: DisconnectRequest = DisconnectRequest()):
        """Disconnect from hardware."""
        if config.disconnect_handler:
            return await config.disconnect_handler(request)

        return CommandResponse(
            success=False,
            message=f"Disconnect not implemented for {exnode_name}. Implement disconnect_handler.",
            operation="disconnect",
        )

    # -------------------------------------------------------------------------
    # POST /stop (P0 - Emergency)
    # -------------------------------------------------------------------------
    @router.post("/stop", response_model=CommandResponse)
    async def stop(request: StopRequest = StopRequest()):
        """Emergency stop (P0 priority). Bypasses all queues."""
        if config.stop_handler:
            return await config.stop_handler(request)

        return CommandResponse(
            success=False,
            message=f"Stop not implemented for {exnode_name}. Implement stop_handler.",
            operation="stop",
        )

    _add_optional_session_routes(router, config)

    # -------------------------------------------------------------------------
    # Unit Operation Endpoints
    # -------------------------------------------------------------------------
    for op_name, request_model in config.unit_operations.items():
        # Use provided model or default to BaseUnitOpRequest
        model = request_model or BaseUnitOpRequest

        # Create endpoint for this unit operation
        def create_unit_op_endpoint(operation: str, req_model: type[BaseModel]):
            @router.post(
                f"/{operation}",
                response_model=config.unit_op_response_model or CommandResponse,
                description=f"Execute {operation} unit operation on {exnode_name}.",
            )
            async def execute_unit_op(request: req_model):
                # No docstring on purpose: the per-operation OpenAPI description is
                # passed to @router.post above. FastAPI snapshots the description
                # when the decorator runs, so assigning __doc__ afterwards is too
                # late -- it only worked because include_router re-derives an empty
                # description from endpoint.__doc__ when it re-creates the route.
                if config.unit_op_handler:
                    return await config.unit_op_handler(operation, request)

                return CommandResponse(
                    success=False,
                    message=f"Unit operation '{operation}' not implemented for {exnode_name}. "
                    "Implement unit_op_handler.",
                    operation=operation,
                )

            # __name__/__doc__ are deliberately not set: include_router passes both
            # name= and description= explicitly when it re-creates each route, so
            # assigning them here had no effect on the published operationId.
            return execute_unit_op

        create_unit_op_endpoint(op_name, model)

    return router


# =============================================================================
# Helper: Create router from ExNode Type metadata
# =============================================================================


def create_router_from_exnode_type(exnode_type_module) -> APIRouter:
    """
    Create a router directly from an ExNode Type module.

    The module must define:
      - EXNODE_TYPE_NAME: str
      - UNIT_OPERATIONS: list[str]

    Example:
        from execution_node.ex_node_types import centrifuge
        router = create_router_from_exnode_type(centrifuge)
    """
    name = getattr(
        exnode_type_module, "EXNODE_TYPE_NAME", exnode_type_module.__name__.split(".")[-1]
    )
    ops = getattr(exnode_type_module, "UNIT_OPERATIONS", [])

    config = ExNodeRouterConfig(exnode_name=name, unit_operations=dict.fromkeys(ops))

    return create_exnode_router(config)
