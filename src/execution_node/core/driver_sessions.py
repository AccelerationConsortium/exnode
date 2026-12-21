"""
Resolve which DB device rows have an active driver session (connected ExNode).

Used by ``GET /db/resources`` so the UI lists storage for connected hardware only,
not every device linked to the PC in ``pc_device_connections``.
"""

from __future__ import annotations

import importlib
import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

_log = logging.getLogger(__name__)


def _exnode_service_modules() -> list[tuple[str, Any]]:
    """Every discovered ExNode Type's service module, in a stable order.

    Discovered rather than listed. A hardcoded tuple of three module paths meant a
    newly added ExNode Type was invisible here until someone remembered to edit
    this file, so its resources would not be listed however connected it was.
    """
    try:
        from execution_node.ex_node_types import registry
    except ImportError:  # pragma: no cover - registry ships with the package
        _log.warning("ExNode Type registry not available")
        return []

    modules: list[tuple[str, Any]] = []
    for name in sorted(registry.list_names()):
        try:
            modules.append(
                (name, importlib.import_module(f"execution_node.ex_node_types.{name}.service"))
            )
        except Exception as exc:
            _log.debug("Could not import service for ExNode Type %s: %s", name, exc)
    return modules


def _session_device_id_from_service(name: str, mod: Any) -> int | None:
    """Return device_id for the active driver session, if any.

    Reads only the public ``get_ready_status()`` contract. This used to fall back
    to ``mod._RESOURCE_MANAGER._device_id`` -- reaching through two layers of a
    private into another package -- which was both an abstraction leak and an
    unsynchronized read of a global the executor thread reassigns. Every shipped
    service already reports ``session_device_id``, so the fallback was dead code
    that would have masked the omission if one ever stopped.
    """
    try:
        ready = mod.get_ready_status()
    except Exception as exc:
        _log.debug("get_ready_status failed for %s: %s", name, exc)
        return None
    if not ready.get("driver_initialized"):
        return None

    session_id = ready.get("session_device_id")
    if session_id is None:
        # Connected but unattributable: warn, because the resources of a live
        # device silently not being listed is hard to trace back to here.
        _log.warning(
            "ExNode Type %s reports a live driver but no session_device_id; "
            "its resources will not be listed. get_ready_status() must include it.",
            name,
        )
        return None
    try:
        return int(session_id)
    except (TypeError, ValueError):
        _log.warning(
            "ExNode Type %s reported a non-integer session_device_id: %r", name, session_id
        )
        return None


def driver_connected_device_ids() -> list[int]:
    """Unique device IDs with ``driver_initialized`` and a known session ``device_id``."""
    seen: set[int] = set()
    out: list[int] = []
    for name, mod in _exnode_service_modules():
        did = _session_device_id_from_service(name, mod)
        if did is not None and did not in seen:
            seen.add(did)
            out.append(did)
    return out


def resolve_listing_device_filter(
    scope: str,
    *,
    pc_connected_device_ids: Callable[[], list[int]],
    explicit_device_id: int | None = None,
) -> tuple[list[int] | None, str]:
    """Resolve device_id filter for Resources / Tasks / Logs list endpoints.

    ``auto`` (default): all rows when no driver session; only connected session
    device(s) when an ExNode driver is initialized on Controls.

    Returns:
        ``device_ids`` — ``None`` means no SQL filter (all devices);
        ``[]`` means return no rows; non-empty list means ``IN`` filter.
        ``scope_label`` — echoed to the UI for banners.
    """
    scope_key = (scope or "auto").strip().lower()

    if scope_key == "auto":
        connected = driver_connected_device_ids()
        if connected:
            device_ids: list[int] | None = connected
            scope_label = "driver_connected"
        else:
            device_ids = None
            scope_label = "all"
    elif scope_key == "driver_connected":
        ids = driver_connected_device_ids()
        device_ids = ids if ids else []
        scope_label = "driver_connected" if ids else "driver_connected_none"
    elif scope_key in ("connected_devices", "pc"):
        ids = pc_connected_device_ids()
        device_ids = ids if ids else None
        scope_label = "connected_devices" if ids else "all"
    elif scope_key == "all":
        device_ids = None
        scope_label = "all"
    else:
        return resolve_listing_device_filter(
            "auto",
            pc_connected_device_ids=pc_connected_device_ids,
            explicit_device_id=explicit_device_id,
        )

    if explicit_device_id is not None:
        # An explicit device_id always overrides any auto filter — the user
        # deliberately picked a specific device, so honor it unconditionally.
        device_ids = [explicit_device_id]
        scope_label = "device_explicit"

    return device_ids, scope_label


def driver_connected_exnodes() -> list[dict[str, Any]]:
    """Per ExNode type: whether a driver is connected and which ``device_id`` session."""
    rows: list[dict[str, Any]] = []
    for exnode_type, mod in _exnode_service_modules():
        try:
            ready = mod.get_ready_status()
        except Exception as exc:
            rows.append(
                {
                    "exnode_type": exnode_type,
                    "driver_initialized": False,
                    "device_id": None,
                    "error": str(exc),
                }
            )
            continue
        rows.append(
            {
                "exnode_type": exnode_type,
                "driver_initialized": bool(ready.get("driver_initialized")),
                "device_id": _session_device_id_from_service(exnode_type, mod)
                if ready.get("driver_initialized")
                else None,
                "driver_type": ready.get("driver_type"),
            }
        )
    return rows
