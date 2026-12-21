"""
Pydantic Models for Centrifuge ExNode
> ExNodeFactory

Request and response models for the Centrifuge REST API.
Used by adapters/rest.py and can be shared by other adapters (e.g. MCP).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from execution_node.adapters.rest import BaseUnitOpRequest, StatusResponse

# =============================================================================
# Connect Request
# =============================================================================


class CentrifugeConnectRequest(BaseModel):
    """Request model for centrifuge connect operation."""

    device_id: int | None = Field(
        default=None, description="Device ID from database (for auto-driver selection)"
    )
    driver: str | None = Field(
        default=None,
        description="Driver to use (e.g. mock) - auto-selected if device_id provided",
    )
    profile: str = Field(default="default", description="Device profile name (driver-specific)")
    timeout_s: float = Field(
        default=60.0, ge=1.0, le=300.0, description="Connection timeout in seconds"
    )
    simulator: bool = Field(
        default=False,
        description="If true, acknowledge executor reply but do not send command to physical "
        "device",
    )


# =============================================================================
# Unit Operation Request Models
# =============================================================================


class SpinRequest(BaseUnitOpRequest):
    """Request model for spin unit operation."""

    velocity_percent: int = Field(
        ge=0, le=100, description="Spin velocity as percentage of maximum (0-100)"
    )
    time_seconds: int = Field(ge=1, description="Spin duration in seconds")
    accel_percent: int = Field(
        default=50, ge=0, le=100, description="Acceleration rate percentage (0-100)"
    )
    decel_percent: int = Field(
        default=50, ge=0, le=100, description="Deceleration rate percentage (0-100)"
    )


class DoorRequest(BaseUnitOpRequest):
    """Request model for door operations."""

    bucket_number: int = Field(
        default=1, ge=1, le=2, description="Bucket number to access (1 or 2)"
    )


class PlateRequest(BaseUnitOpRequest):
    """Request model for plate load/unload operations."""

    bucket_number: int = Field(default=1, ge=1, le=2, description="Target bucket number (1 or 2)")
    gripper_offset: float = Field(
        default=8.0, ge=2.6, le=21.1, description="Gripper offset in mm (2.6-21.1)"
    )
    plate_height: float = Field(
        default=15.0, ge=2.6, le=48.3, description="Plate height in mm (2.6-48.3)"
    )
    speed: int = Field(default=0, ge=0, le=2, description="Loading speed: 0=slow, 1=medium, 2=fast")
    options: int = Field(default=0, ge=0, le=7, description="Loading options bitmask (0-7)")


# =============================================================================
# Status Response
# =============================================================================


class CentrifugeStatusResponse(StatusResponse):
    """Extended status response for Centrifuge."""

    driver: str | None = Field(default=None, description="Current driver type")
    profile: str | None = Field(default=None, description="Current profile")
    buckets: dict[str, Any] | None = Field(default=None, description="Bucket plate presence status")


# =============================================================================
# Custom Endpoint Request Models
# =============================================================================


class SwitchDriverRequest(BaseModel):
    """Request model for driver switch operation."""

    driver: str = Field(description="Driver to switch to (e.g. mock)")
    profile: str = Field(default="default", description="Device profile name")
    timeout_s: float = Field(
        default=60.0, ge=1.0, le=300.0, description="Connection timeout in seconds"
    )


# =============================================================================
# Resource Management Models
# =============================================================================


class ResourceOccupyRequest(BaseModel):
    """Request to mark a resource as occupied (e.g. robot placed plate)."""

    resource_name: str = Field(
        description="Resource to occupy: 'Transfer-Station', 'plate_1', or 'plate_2'"
    )
    occupied_by: int | None = Field(
        default=None, description="Plate ID (integer reference to external plate/sample)"
    )


class ResourceReleaseRequest(BaseModel):
    """Request to mark a resource as empty (e.g. robot picked plate)."""

    resource_name: str = Field(
        description="Resource to release: 'Transfer-Station', 'plate_1', or 'plate_2'"
    )


class ResourceForceSetRequest(BaseModel):
    """Request to force-set a resource state (recovery / manual override)."""

    resource_name: str = Field(
        description="Resource to update: 'Transfer-Station', 'plate_1', or 'plate_2'"
    )
    is_occupied: bool = Field(description="New occupancy state")
    occupied_by: int | None = Field(
        default=None, description="Plate ID (only used when is_occupied=True)"
    )
    plate_barcode: str | None = Field(
        default=None, description="Plate barcode (only used when is_occupied=True)"
    )


# =============================================================================
# Exports
# =============================================================================

__all__ = [
    "CentrifugeConnectRequest",
    "CentrifugeStatusResponse",
    "DoorRequest",
    "PlateRequest",
    "ResourceForceSetRequest",
    "ResourceOccupyRequest",
    "ResourceReleaseRequest",
    "SpinRequest",
    "SwitchDriverRequest",
]
