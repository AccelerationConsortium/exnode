"""
Sensor Telemetry: the message, and where it can go
> ExNodeFactory Core

The FORMAT of a published sensor reading, separated from any transport that
carries it. ``docs/SENSOR_PIPELINE.md`` describes the Sensor Manager as publishing
"to a message broker **or** to the Database Manager"
-- so the destination is pluggable by design, and the manager should not know
which one it has. :class:`TelemetrySink` is that seam.

Keeping the message here rather than beside the MQTT client has a practical
payoff: the wire format is the part most likely to break a consumer, and the
part hardest to notice breaking. Here it is a pure dataclass with a pure
``to_message()``, so every field can be asserted in a unit test with no broker,
no network and no optional dependency installed.

WIRE FORMAT IS A CONTRACT, NOT A CHOICE
---------------------------------------
This envelope is a shared sensor-handler format: other publishers in a lab can
emit it too, and a dashboard subscribing to it routes a reading to a display
section by its ``sensor_type`` string:

    {
      "client_id":    "incubator-1",              # device name
      "sensor_type":  "Scila-Environmental",      # dashboards route on THIS
      "data_quality": "valid" | "invalid",
      "location":     "incubator-1: Lab Room 101", # "<device>: <location>"
      "ip_address":   "192.0.2.10",
      "mac_address":  null,
      "interval":     60,                          # publish cadence, seconds
      "timestamp":    "2026-08-10T11:09:17-04:00", # see local_timestamp()
      "data":         {"temperature": 37.0},
      "set_points":   {"temperature": 37.0},
      "thresholds":   {}
    }

Renaming a key renames it for every existing subscriber; changing
``sensor_type`` makes the reading vanish from the dashboard. An ExNode taking
over publishing for a device must emit what that device's previous publisher
emitted, or the migration silently removes telemetry the lab already had.
"""

from __future__ import annotations

import logging
import os
import socket
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

_log = logging.getLogger(__name__)

#: Where the timezone for message timestamps comes from: the same variables the
#: database session reads (core/database.py), so a reading and the log rows
#: written beside it agree. Deliberately local rather than UTC: these are read
#: alongside wall-clock lab records. Unset or "auto" means the host's own zone.
TELEMETRY_TIMEZONE_ENVS = ("POSTGRES_TIMEZONE", "POSTGRES_SESSION_TIMEZONE")

#: Data-quality vocabulary of the shared sensor-handler format.
QUALITY_VALID = "valid"
QUALITY_INVALID = "invalid"


class TelemetrySink(Protocol):
    """Somewhere a reading can be published.

    Structural, not inherited, so an implementation need not import this module
    -- and so a test can pass a list-appending stub without any ceremony.
    """

    @property
    def is_enabled(self) -> bool:
        """False when this sink is not configured. Callers skip the work entirely."""
        ...

    def publish(self, telemetry: SensorTelemetry) -> bool:
        """Publish one reading. MUST NOT raise; returns whether it was delivered."""
        ...


@dataclass
class SensorTelemetry:
    """One reading, in the shape the shared sensor-handler format expects."""

    client_id: str
    sensor_type: str
    data: dict[str, float]
    set_points: dict[str, float] = field(default_factory=dict)
    thresholds: dict[str, Any] = field(default_factory=dict)
    location: str | None = None
    ip_address: str | None = None
    mac_address: str | None = None
    interval_s: int = 60
    #: Extra device context (drawer states, valve positions, ...). Carried under
    #: its own key so it cannot collide with a measured value in ``data``.
    metadata: dict[str, Any] | None = None

    def to_message(self, *, timestamp: str | None = None) -> dict[str, Any]:
        """Render the wire message. Read the module docstring before editing keys."""
        message: dict[str, Any] = {
            "client_id": self.client_id,
            "data_quality": QUALITY_VALID if self.data else QUALITY_INVALID,
            "location": self._formatted_location(),
            "ip_address": self.ip_address,
            "mac_address": self.mac_address,
            "sensor_type": self.sensor_type,
            "interval": self.interval_s,
            "timestamp": timestamp or local_timestamp(),
            "set_points": dict(self.set_points),
            "thresholds": dict(self.thresholds),
            "data": dict(self.data),
        }
        # Only present when a device has something to add, so a consumer that
        # does not know the key never sees it on devices lacking the concept.
        if self.metadata:
            message["metadata"] = dict(self.metadata)
        return message

    def _formatted_location(self) -> str:
        """``"<device>: <location>"`` -- the existing publishers' convention."""
        if self.location:
            return f"{self.client_id}: {self.location}"
        return self.client_id


def _configured_zone() -> ZoneInfo | None:
    """The IANA zone set in TELEMETRY_TIMEZONE_ENVS, or None for the host's zone."""
    raw = next((v.strip() for v in map(os.getenv, TELEMETRY_TIMEZONE_ENVS) if v), "")
    if not raw or raw.lower() == "auto":
        return None
    try:
        return ZoneInfo(raw)
    except Exception as exc:  # unknown name, or missing tzdata on a stripped image
        _log.warning("Timezone %r unavailable (%s); using the host's local time", raw, exc)
        return None


def local_timestamp(now: datetime | None = None) -> str:
    """ISO-8601, offset-aware timestamp in the configured zone, else the host's."""
    if now is not None:
        return now.isoformat()
    zone = _configured_zone()
    if zone is None:
        return datetime.now().astimezone().isoformat()
    return datetime.now(zone).isoformat()


def local_ip_address() -> str | None:
    """Best-effort primary IPv4 of this host, for the ``ip_address`` field.

    Uses a UDP socket that is never sent on, purely to ask the OS which local
    interface would route outward. Returns None rather than raising -- an absent
    address is a cosmetic gap in a telemetry message, not a failure.
    """
    probe = None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(0.2)
        probe.connect(("8.8.8.8", 80))
        return probe.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return None
    finally:
        if probe is not None:
            probe.close()
