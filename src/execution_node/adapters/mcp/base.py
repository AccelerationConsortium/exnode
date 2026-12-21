"""
Generic MCP Adapter Base for ExNode Types
> ExNodeFactory Adapters

Provides a factory for creating MCP servers that expose ExNode Unit Operations
as AI-callable tools. Uses FastMCP for minimal boilerplate.

MCP (Model Context Protocol) is Anthropic's protocol for AI tool integration.
This adapter allows AI agents to:
- Discover available ExNode Types and their operations
- Execute Unit Operations with validated parameters
- Monitor ExNode status

Standard Tools (generated automatically):
  - {exnode_type}_status      - Get ExNode status
  - {exnode_type}_connect     - Connect to hardware
  - {exnode_type}_disconnect  - Disconnect from hardware
  - {exnode_type}_stop        - Emergency stop (P0)
  - {exnode_type}_{operation}(...) - Execute unit operation

Example:
    from execution_node.adapters.mcp import create_exnode_mcp_server

    mcp = create_exnode_mcp_server()
    mcp.run()  # Starts MCP server on stdio
"""

from __future__ import annotations

import importlib
import inspect
import logging
import platform
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from execution_node.core.executor import Executor, set_executor
from execution_node.ex_node_types import registry

if TYPE_CHECKING:
    from collections.abc import Callable

_log = logging.getLogger(__name__)

# Try to import FastMCP
try:
    from fastmcp import FastMCP

    FASTMCP_AVAILABLE = True
except ImportError:
    FASTMCP_AVAILABLE = False
    FastMCP = None  # type: ignore


@dataclass
class ExNodeMCPConfig:
    """Configuration for an ExNode MCP server."""

    # Server metadata
    name: str = "ExNodeFactory"
    version: str = "1.0.0"
    description: str = "Laboratory Execution Node control via MCP"

    # ExNode Types to expose (empty = auto-discover all)
    exnode_types: list[str] = field(default_factory=list)

    # Optional: Custom tool handlers (override defaults)
    status_handler: Callable | None = None
    connect_handler: Callable | None = None
    disconnect_handler: Callable | None = None
    stop_handler: Callable | None = None


def create_exnode_mcp_server(config: ExNodeMCPConfig | None = None) -> FastMCP:
    """
    Create an MCP server exposing ExNode operations as tools.

    This automatically discovers ExNode Types and generates tools for each.

    Args:
        config: Optional server configuration

    Returns:
        FastMCP server instance

    Example:
        mcp = create_exnode_mcp_server()
        mcp.run()
    """
    if not FASTMCP_AVAILABLE:
        raise ImportError(
            "FastMCP is required for MCP adapters. " "Install with: pip install fastmcp"
        )

    config = config or ExNodeMCPConfig()

    mcp = FastMCP(
        name=config.name,
        version=config.version,
    )

    # Register core tools
    _register_core_tools(mcp, config)

    # Discover and register ExNode Type tools
    register_exnode_tools(mcp, config.exnode_types)

    _log.info(f"Created MCP server: {config.name} v{config.version}")
    return mcp


def _register_core_tools(mcp: FastMCP, config: ExNodeMCPConfig) -> None:
    """Register core system tools."""

    @mcp.tool()
    def list_exnode_types() -> dict[str, Any]:
        """
        List all available ExNode Types and their capabilities.

        Returns information about each registered ExNode Type including
        supported unit operations and device roles.
        """
        try:
            registry.refresh()

            types = [
                {
                    "name": info.name,
                    "unit_operations": info.unit_operations,
                    "device_roles": info.device_roles,
                    "has_adapters": info.has_adapters,
                }
                for info in registry.get_all().values()
            ]

            return {
                "success": True,
                "exnode_types": types,
                "total": len(types),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    @mcp.tool()
    def get_system_info() -> dict[str, Any]:
        """
        Get ExNodeFactory system information.

        Returns Python version, platform, and available ExNode Types.
        """
        return {
            "success": True,
            "system": {
                "python_version": sys.version,
                "python_bits": 64 if sys.maxsize > 2**32 else 32,
                "platform": platform.platform(),
            },
            "exnode_factory": {
                "name": config.name,
                "version": config.version,
            },
        }


def register_exnode_tools(
    mcp: FastMCP,
    exnode_types: list[str] | None = None,
) -> None:
    """
    Register MCP tools for ExNode Types.

    For each ExNode Type, creates tools for:
    - Status checking
    - Connect/disconnect
    - Emergency stop
    - All unit operations

    Args:
        mcp: FastMCP server instance
        exnode_types: List of ExNode Types to register (None = all)
    """
    try:
        registry.refresh()

        all_types = registry.get_all()
        types_to_register = exnode_types or list(all_types.keys())

        for type_name in types_to_register:
            if type_name not in all_types:
                _log.warning(f"ExNode Type not found: {type_name}")
                continue

            info = all_types[type_name]
            _register_exnode_type_tools(mcp, type_name, info)
            _log.info(f"Registered MCP tools for ExNode Type: {type_name}")

    except ImportError as e:
        _log.warning(f"Could not load ExNode Types: {e}")


def _register_exnode_type_tools(mcp: FastMCP, type_name: str, info: Any) -> None:
    """Register tools for a specific ExNode Type."""

    # Import the service module for this ExNode Type
    service = None
    try:
        service_module = importlib.import_module(
            f"execution_node.ex_node_types.{type_name}.service"
        )
        service = service_module
    except ImportError:
        _log.debug(f"No service module for {type_name}, using stubs")

    # Status tool
    @mcp.tool(
        name=f"{type_name}_status",
        description=(
            f"Get the current status of the {type_name} ExNode.\n\n"
            "Returns the execution state (DISCONNECTED, IDLE, READY, RUNNING, ERROR, "
            "E_STOP), whether the device is ready, and any error messages."
        ),
    )
    def get_status() -> dict[str, Any]:
        """Status of this ExNode. Per-type text is the ``description=`` above."""
        if service and hasattr(service, "get_status"):
            return service.get_status()
        return {
            "state": "DISCONNECTED",
            "state_text": "Not implemented",
            "message": f"Service not available for {type_name}",
        }

    # Connect tool
    @mcp.tool(
        name=f"{type_name}_connect",
        description=(
            f"Connect the {type_name} ExNode to its hardware.\n\n"
            "Args:\n"
            '    profile: Device profile to use (default: "default")\n'
            "    timeout_seconds: Connection timeout in seconds (default: 30)\n\n"
            "Returns success status and connection message."
        ),
    )
    def connect(profile: str = "default", timeout_seconds: int = 30) -> dict[str, Any]:
        """Connect this ExNode. Per-type text is the ``description=`` above."""
        if service and hasattr(service, "initialize"):
            return service.initialize(profile, timeout_s=timeout_seconds)
        return {"success": False, "message": f"Connect not implemented for {type_name}"}

    # Disconnect tool
    @mcp.tool(
        name=f"{type_name}_disconnect",
        description=(
            f"Disconnect the {type_name} ExNode from its hardware.\n\n"
            "Safely releases all hardware connections."
        ),
    )
    def disconnect() -> dict[str, Any]:
        """Disconnect this ExNode. Per-type text is the ``description=`` above."""
        if service and hasattr(service, "disconnect"):
            return service.disconnect()
        return {"success": False, "message": f"Disconnect not implemented for {type_name}"}

    # Stop tool (P0 Emergency)
    @mcp.tool(
        name=f"{type_name}_stop",
        description=(
            f"EMERGENCY STOP the {type_name} ExNode.\n\n"
            "A P0 priority command that bypasses all queues and immediately places the "
            "hardware in a safe state. Use only in emergencies.\n\n"
            "Args:\n"
            "    reason: Reason for the emergency stop"
        ),
    )
    def emergency_stop(reason: str = "MCP emergency stop") -> dict[str, Any]:
        """Emergency stop. Per-type text is the ``description=`` above."""
        _log.critical(f"MCP Emergency Stop for {type_name}: {reason}")
        if service and hasattr(service, "get_or_create_driver"):
            try:
                driver = service.get_or_create_driver()
                driver.emergency_stop()
                return {"success": True, "message": "Emergency stop executed"}
            except Exception as e:
                return {"success": False, "error": str(e)}
        return {"success": False, "message": f"Stop not implemented for {type_name}"}

    _register_unit_op_tools(mcp, type_name, info, service)


# Registered above as core tools for every ExNode Type. Most Types also declare
# them as unit operations, and registering both left FastMCP logging "Component
# already exists" and silently keeping whichever won. The core tool is the one to
# keep: it is the shape every Type exposes.
_CORE_TOOL_OPS = frozenset({"disconnect", "stop"})


def _register_unit_op_tools(mcp: FastMCP, type_name: str, info: Any, service: Any) -> None:
    """Register one tool per declared unit operation, skipping core-tool names."""
    unit_ops = info.unit_operations or {}
    for op_name in unit_ops:
        if op_name in _CORE_TOOL_OPS:
            _log.debug("Skipping unit-op tool %s_%s: already a core tool", type_name, op_name)
            continue
        spec = unit_ops.get(op_name) if isinstance(unit_ops, dict) else None
        _register_unit_op_tool(mcp, type_name, op_name, service, spec)


def _accepts_timeout_s(fn: Any) -> bool:
    """True if ``fn`` accepts a ``timeout_s`` keyword argument.

    Used at tool-registration time so ``execute_operation`` passes ``timeout_s``
    only to service functions that declare it — instead of probing with a call
    and retrying on ``TypeError`` (which would re-execute a partially completed
    operation). A ``**kwargs`` catch-all counts as accepting it. If the signature
    cannot be inspected (e.g. some C callables), default to not passing it.
    """
    if fn is None:
        return False
    try:
        params = inspect.signature(fn).parameters
    except (ValueError, TypeError):
        return False
    return "timeout_s" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


_PARAM_TYPES: dict[str, type] = {
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "dict": dict,
    "list": list,
}


def _unit_op_signature(spec: dict[str, Any]) -> tuple[inspect.Signature, dict[str, Any]]:
    """Build a real call signature for one unit operation from its declared schema.

    The registry publishes each operation's parameters with types, defaults and a
    required flag, so a generated tool can name them instead of taking an opaque
    bag. That is the difference between a model seeing ``velocity_percent: int
    (required)`` and seeing ``parameters: object``.

    FastMCP reads ``__signature__``, so a synthesised one suffices -- verified
    against fastmcp 3.3.1, which derives both the JSON schema and the required
    list from it.
    """
    params: list[inspect.Parameter] = [
        inspect.Parameter(
            "timeout_seconds", inspect.Parameter.KEYWORD_ONLY, default=60, annotation=int
        )
    ]
    annotations: dict[str, Any] = {"timeout_seconds": int, "return": dict}

    for name, raw_meta in (spec.get("parameters") or {}).items():
        if name == "timeout_seconds":  # ours wins; an op cannot shadow it
            continue
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        annotation = _PARAM_TYPES.get(str(meta.get("type", "")), Any)
        required = bool(meta.get("required", False))
        default = inspect.Parameter.empty if required else meta.get("default")
        # An optional parameter with no declared default still needs one, or every
        # call would have to supply it -- the opposite of optional.
        if not required and default is inspect.Parameter.empty:
            default = None
        params.append(
            inspect.Parameter(
                name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation
            )
        )
        annotations[name] = annotation

    # Required parameters must precede defaulted ones.
    params.sort(key=lambda prm: prm.default is not inspect.Parameter.empty)
    return inspect.Signature(params), annotations


def _unit_op_description(type_name: str, op_name: str, spec: dict[str, Any]) -> str:
    """Tool description an LLM reads to decide whether and how to call this."""
    summary = spec.get("description") or f"Execute the {op_name} unit operation"
    text = f"{summary} on the {type_name} ExNode."
    if spec.get("priority"):
        text += f" Priority {spec['priority']}."
    text += "\n\nThe device must be connected and READY."
    text += "\n\nArgs:\n    timeout_seconds: Maximum time to wait for completion (default: 60)"
    for name, raw_meta in (spec.get("parameters") or {}).items():
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        bits = [str(meta.get("type", "any"))]
        if meta.get("required"):
            bits.append("required")
        elif meta.get("default") is not None:
            bits.append(f"default {meta['default']}")
        if meta.get("min") is not None or meta.get("max") is not None:
            bits.append(f"range {meta.get('min', '-')}..{meta.get('max', '-')}")
        text += f"\n    {name}: {', '.join(bits)}"
    return text


def _register_unit_op_tool(
    mcp: FastMCP,
    type_name: str,
    op_name: str,
    service: Any,
    spec: dict[str, Any] | None = None,
) -> None:
    """Register a tool for a specific unit operation."""

    tool_name = f"{type_name}_{op_name}"
    spec = spec or {}

    # Get the service function if available
    service_fn = None
    if service and hasattr(service, op_name):
        service_fn = getattr(service, op_name)

    # Decide ONCE, at registration, whether the service function accepts a
    # ``timeout_s`` parameter. Probing this by catching ``TypeError`` from the
    # call would be unsafe: a ``TypeError`` raised *inside* the operation (after
    # it has already moved hardware) is indistinguishable from a signature
    # mismatch, so we do not retry: the operation would run twice. Deciding
    # from the signature means we call the function exactly once.
    accepts_timeout = _accepts_timeout_s(service_fn)

    def execute_operation(**kwargs: Any) -> dict[str, Any]:
        """Execute one unit operation.

        Written with ``**kwargs`` but exposed through the synthesised
        ``__signature__`` below, which names the parameters the operation really
        takes. FastMCP rejects a function whose *visible* signature has ``**kwargs``
        ("Functions with **kwargs are not supported as tools") -- that is what made
        this factory unconstructible.
        """
        timeout_seconds = kwargs.pop("timeout_seconds", 60)
        if service_fn:
            call_kwargs = dict(kwargs)
            if accepts_timeout:
                call_kwargs["timeout_s"] = timeout_seconds
            try:
                # Called exactly once — no retry that could re-run a partially
                # executed operation (see _accepts_timeout_s above).
                return service_fn(**call_kwargs)
            except Exception as e:
                return {"success": False, "error": str(e)}

        return {
            "success": False,
            "message": f"Operation {op_name} not implemented for {type_name}",
        }

    signature, annotations = _unit_op_signature(spec)
    execute_operation.__signature__ = signature  # type: ignore[attr-defined]
    execute_operation.__annotations__ = annotations
    execute_operation.__name__ = tool_name

    # Name and description go to the decorator. FastMCP snapshots both when it
    # runs, so assigning __doc__ afterwards -- as this used to -- has no effect,
    # which is why every generated tool shipped with description=None.
    mcp.tool(name=tool_name, description=_unit_op_description(type_name, op_name, spec))(
        execute_operation
    )


# =============================================================================
# Entry point for running as standalone MCP server
# =============================================================================


def main():
    """Run the ExNodeFactory MCP server."""
    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    if not FASTMCP_AVAILABLE:
        logging.getLogger(__name__).error("FastMCP is required. Install with: pip install fastmcp")
        sys.exit(1)

    # Start executor for hardware operations
    executor = Executor()
    executor.start()
    set_executor(executor)

    try:
        # Create and run MCP server
        mcp = create_exnode_mcp_server()
        _log.info("Starting ExNodeFactory MCP server...")
        mcp.run()
    finally:
        executor.stop()


if __name__ == "__main__":
    main()
