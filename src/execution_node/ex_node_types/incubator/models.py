"""
Pydantic Models for Scila (Inheco Scila Incubator)
> ExNodeFactory
"""

from __future__ import annotations

import platform
import struct
import sys

from pydantic import BaseModel, Field

from execution_node.adapters.rest import OperationResponse

from .constants import SETPOINT_MODEL_MAX_C, SETPOINT_MODEL_MIN_C, TIMEOUT_MAINTENANCE

# =============================================================================
# System Info Models
# =============================================================================


class HealthResponse(BaseModel):
    status: str = "ok"


class InfoResponse(BaseModel):
    python_executable: str
    python_version: str
    python_bits: int
    platform: str

    @staticmethod
    def build() -> InfoResponse:
        return InfoResponse(
            python_executable=sys.executable,
            python_version=sys.version,
            python_bits=struct.calcsize("P") * 8,
            platform=platform.platform(),
        )


# =============================================================================
# Ready / Status Models
# =============================================================================


class ReadyResponse(BaseModel):
    ready: bool
    fully_ready: bool
    driver_initialized: bool = False
    db_connected: bool = False
    device_discovered: bool = False
    device_id: int | None = None
    pc_id: int | None = None
    error: str | None = None


class StatusResponse(BaseModel):
    state: int
    state_text: str
    profile: str | None = None
    last_error: str | None = None
    is_ready: bool = False
    is_running: bool = False
    temperature_c: float | None = None
    setpoint_c: float | None = None
    drawer_open: dict[int, bool] | None = None
    device_id: int | None = None
    pc_id: int | None = None


# =============================================================================
# Command Response
# =============================================================================


class MessageResponse(BaseModel):
    message: str
    success: bool = True


# =============================================================================
# Request Models
# =============================================================================


class TimeoutRequest(BaseModel):
    timeout_s: float = Field(default=30.0, ge=0.5, le=600.0)


class MaintenanceRequest(BaseModel):
    # Capped at the default so a caller cannot ask for longer than the UO guard
    # allows; the guard would kill the operation before the device answered.
    timeout_s: float = Field(default=TIMEOUT_MAINTENANCE, ge=0.5, le=TIMEOUT_MAINTENANCE)


class InitializeRequest(BaseModel):
    profile: str = Field(default="default")
    timeout_s: float = Field(default=30.0, ge=0.5, le=600.0)


class SetTemperatureRequest(BaseModel):
    # Bounds come from constants so this edge and service._validate_setpoint
    # cannot drift apart (M-IN1). REST rejects an out-of-range value early with a
    # 422; the service check still stands for callers that skip this model.
    celsius: float = Field(
        ...,
        ge=SETPOINT_MODEL_MIN_C,
        le=SETPOINT_MODEL_MAX_C,
        description="Temperature setpoint in Celsius",
    )
    timeout_s: float = Field(default=30.0, ge=0.5, le=600.0)


class DrawerRequest(BaseModel):
    drawer_id: int = Field(..., ge=1, le=4, description="Drawer id (1-4)")
    timeout_s: float = Field(default=20.0, ge=0.5, le=600.0)
    reserved: bool = Field(
        default=False,
        description="If true, reserve this drawer for plate_id (status → Reserved). "
        "If false, clear any existing reservation.",
    )
    plate_id: int | None = Field(
        default=None,
        description="Plate id to reserve this drawer for (required when reserved=true).",
    )


class CloseDrawerRequest(BaseModel):
    drawer_id: int = Field(
        ...,
        ge=1,
        le=4,
        description="Drawer id (1-4) to close. Refused if a different drawer is the open one.",
    )
    timeout_s: float = Field(default=60.0, ge=0.5, le=600.0)
    plate_id: int | None = Field(
        default=None,
        description="Plate id being loaded. Reserved drawers accept only their "
        "reserved plate; unreserved drawers accept any plate not reserved elsewhere.",
    )


class ReadEnvironmentRequest(BaseModel):
    timeout_s: float = Field(default=10.0, ge=0.5, le=60.0)


class IncubatorOperationResponse(OperationResponse):
    """Command response that keeps the fields the service result carries.

    FastAPI filters a response to its model, so the base ``CommandResponse``
    silently dropped everything else a service returned: the drawers still open
    after a close, the climate after a setpoint. ``extra="allow"`` lets those
    through, and a new operation's fields arrive without a model change here.
    """


# =============================================================================
# Resource Management Models
# =============================================================================


class ResourceOccupyRequest(BaseModel):
    resource_name: str = Field(description="Resource name (e.g. 'drawer_1')")
    occupied_by: str | None = Field(default=None, description="Plate barcode or identifier")


class ResourceReleaseRequest(BaseModel):
    resource_name: str


class ResourceForceSetRequest(BaseModel):
    resource_name: str
    is_occupied: bool
    occupied_by: int | str | None = Field(
        default=None,
        description=(
            "Plate identity. An int is a plate_id; a str is treated as a barcode "
            "for backward compatibility. Prefer plate_barcode for barcodes."
        ),
    )
    plate_barcode: str | None = Field(
        default=None,
        description=(
            "Barcode of the plate in this slot. Its own field because a plate has "
            "BOTH an id and a barcode, and storage_locations has a column for each "
            "-- overloading occupied_by cannot carry both at once."
        ),
    )
