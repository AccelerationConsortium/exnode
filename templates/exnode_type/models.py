"""
Pydantic Models for {EXNODE_NAME}
> ExNodeFactory Template

This module defines request and response models for the FastAPI endpoints.

TODO: Replace {EXNODE_NAME} with your device name
TODO: Add your device-specific request models
"""

from __future__ import annotations

import platform
import struct
import sys

from pydantic import BaseModel, Field

from execution_node.adapters.rest import ConnectRequest

# =============================================================================
# System Info Models
# =============================================================================


class HealthResponse(BaseModel):
    """Health check response."""

    status: str = "ok"


class InfoResponse(BaseModel):
    """System information response."""

    python_executable: str
    python_version: str
    python_bits: int
    platform: str

    @staticmethod
    def build() -> InfoResponse:
        """Build an InfoResponse with current system info."""
        return InfoResponse(
            python_executable=sys.executable,
            python_version=sys.version,
            python_bits=struct.calcsize("P") * 8,
            platform=platform.platform(),
        )


# =============================================================================
# Ready Status Models
# =============================================================================


class ReadyResponse(BaseModel):
    """Detailed ready status for the agent."""

    ready: bool = Field(..., description="True if driver is initialized")
    fully_ready: bool = Field(..., description="True if driver + DB + device discovered")
    driver_initialized: bool = Field(default=False)
    db_connected: bool = Field(default=False)
    device_discovered: bool = Field(default=False)
    device_id: int | None = Field(default=None, description="Discovered device ID")
    pc_id: int | None = Field(default=None, description="Discovered PC ID")
    error: str | None = Field(default=None, description="Error message if any")


# =============================================================================
# Status Models
# =============================================================================


class StatusResponse(BaseModel):
    """Device status response."""

    state: int = Field(
        ..., description="0=disconnected, 1=idle, 2=ready, 3=running, 4=error, 5=e_stop"
    )
    state_text: str = Field(..., description="Human-readable state name")
    profile: str | None = Field(default=None, description="Active configuration profile")
    last_error: str | None = Field(default=None, description="Last error message")
    is_ready: bool = Field(default=False, description="True if ready for operations")
    is_running: bool = Field(default=False, description="True if operation in progress")
    # Device info from database discovery
    device_id: int | None = Field(default=None, description="Discovered device ID from DB")
    pc_id: int | None = Field(default=None, description="Discovered PC ID from DB")


# =============================================================================
# Command Response Models
# =============================================================================


class MessageResponse(BaseModel):
    """Standard command response."""

    message: str
    success: bool = True


# =============================================================================
# Common Request Models
# =============================================================================


class TimeoutRequest(BaseModel):
    """Request with timeout parameter."""

    timeout_s: float = Field(
        default=30.0, ge=0.5, le=600.0, description="Operation timeout in seconds"
    )


class InitializeRequest(BaseModel):
    """Initialize/connect request."""

    profile: str = Field(..., description="Configuration profile name")
    timeout_s: float = Field(
        default=30.0, ge=0.5, le=600.0, description="Operation timeout in seconds"
    )


class NodeConnectRequest(ConnectRequest):
    """Connect request: the core fields (driver, device_id, profile, ...) plus the
    mock opt-in. Rename it for your device, e.g. ShakerConnectRequest."""

    fallback_to_mock: bool = Field(
        default=False,
        description=(
            "Connect the mock if the real driver fails. Off by default: a mock "
            "reports success while the instrument does nothing."
        ),
    )


# =============================================================================
# Device-Specific Request Models
# =============================================================================

# TODO: Add your device-specific request models here
# Example for a centrifuge:
#
# class SpinCycleRequest(BaseModel):
#     """Spin cycle parameters."""
#     velocity_percent: float = Field(..., ge=0, le=100, description="Spin speed percentage")
#     time_seconds: int = Field(default=1, ge=1, description="Duration in seconds")
#     accel_percent: float = Field(default=50, ge=0, le=100, description="Acceleration percentage")
#     decel_percent: float = Field(default=50, ge=0, le=100, description="Deceleration percentage")
#     timeout_s: float = Field(default=300.0, ge=0.5, le=7200.0, description="Operation timeout")
#
# class DoorRequest(BaseModel):
#     """Door operation parameters."""
#     bucket_number: int = Field(1, ge=1, le=2, description="Bucket/slot number")
#     timeout_s: float = Field(default=30.0, ge=0.5, le=600.0, description="Operation timeout")


# =============================================================================
# Resource Management Models (Optional)
# =============================================================================

# TODO: If your device uses a resource manager (see service.py and resource_manager.py),
# add request models for external resource updates.
# See centrifuge/models.py for a full reference implementation.
#
# class ResourceOccupyRequest(BaseModel):
#     """Request to mark a resource as occupied (e.g. robot placed plate)."""
#     resource_name: str = Field(description="Resource name (e.g. 'Transfer-Station')")
#     occupied_by: Optional[str] = Field(default=None, description="Plate barcode or identifier")
#
# class ResourceReleaseRequest(BaseModel):
#     """Request to mark a resource as empty (e.g. robot picked plate)."""
#     resource_name: str = Field(description="Resource name (e.g. 'Transfer-Station')")
#
# class ResourceForceSetRequest(BaseModel):
#     """Force-set resource state (recovery / manual override)."""
#     resource_name: str = Field(description="Resource name")
#     is_occupied: bool = Field(description="New occupancy state")
#     occupied_by: Optional[str] = Field(default=None, description="Plate identifier")

# =============================================================================
# Database Models — intentionally absent
# =============================================================================
#
# The /db/* endpoints (status, discovery, bootstrap, logs, tasks) are served by
# the CORE app in execution_node/api.py, not by an ExNode Type. No real ExNode
# Type defines Db* models, and the copies that used to live here were unused by
# this template's own REST adapter -- so every scaffolded node inherited a set of
# response schemas that nothing served and that would silently drift from the
# ones core actually returns.
#
# If you need database access from your ExNode Type, use the managers
# (TaskManager / LogManager / StatusManager) as service.py already does.
