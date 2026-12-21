"""
MQTT Telemetry Sink
> ExNodeFactory Core

One implementation of :class:`~execution_node.core.telemetry.TelemetrySink`:
publishes sensor readings to an MQTT broker so consumers are pushed values
rather than polling for them. Complements the DB log trail rather than replacing
it -- the database keeps the history, MQTT carries the live value.

Transport only. The message FORMAT lives in ``core/telemetry.py``, because that
format is a contract shared with the lab's existing publishers and is worth
testing without a broker, a network, or this optional dependency installed.

Why here and not under ``adapters/``: the adapters in this repo are INBOUND
translators -- validate a request, enqueue one unit operation, return -- and
``scripts/lint_adapters.py`` enforces that by forbidding retries and loops. A
broker client legitimately needs reconnect behaviour, so it would fail that lint
for being the wrong shape rather than for being wrong. This is core
infrastructure the Sensor Manager hands readings to.

DISABLED UNTIL CONFIGURED
-------------------------
Off unless ``MQTT_ENABLED`` says otherwise. Two publishers on one topic with the
same ``client_id`` produce duplicate readings and a dashboard shows whichever
landed last, so moving a device onto this sink has to be a deliberate act --
stop the old publisher, start this one -- and not something that happens the
moment a node is redeployed.

NEVER FATAL
-----------
Runs on the sensor thread, at background priority, beside operations that move
plates. A broker that is down, slow, or misconfigured must cost nothing more
than a missing telemetry message: every failure is caught and logged, and
``publish`` returns False rather than raising.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .telemetry import SensorTelemetry

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MqttConfig:
    """Broker connection and topic. Env var names match the existing publishers.

    ``MQTT_BROKER`` / ``MQTT_PORT`` / ``MQTT_USERNAME`` / ``MQTT_PASSWORD`` /
    ``MQTT_OUTPUT_TOPIC`` are reused verbatim so an operator moving a device onto
    the ExNode can carry its existing ``.env`` across unchanged. ``MQTT_ENABLED``
    is the one addition, and it defaults to off.
    """

    enabled: bool = False
    host: str = "localhost"
    port: int = 1883
    username: str | None = None
    password: str | None = None
    topic: str = "sensor/data"
    keepalive_s: int = 60

    @classmethod
    def from_env(cls) -> MqttConfig:
        return cls(
            enabled=_env_flag("MQTT_ENABLED", default=False),
            host=os.getenv("MQTT_BROKER", "localhost"),
            port=_env_int("MQTT_PORT", 1883),
            username=os.getenv("MQTT_USERNAME") or None,
            password=os.getenv("MQTT_PASSWORD") or None,
            topic=os.getenv("MQTT_OUTPUT_TOPIC", "sensor/data"),
        )


def _env_flag(name: str, *, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        _log.warning("%s=%r is not an integer; using %d", name, raw, default)
        return default


class MqttTelemetrySink:
    """Publishes telemetry to MQTT. Safe to call, and cheap, when disabled.

    Connects lazily on first publish, so constructing one on a node with no
    broker costs nothing and cannot fail.
    """

    def __init__(self, config: MqttConfig | None = None):
        self._config = config or MqttConfig.from_env()
        self._client: Any = None
        self._lock = threading.Lock()
        #: Set once a connect attempt has failed, so a node with no broker logs
        #: the problem once instead of on every poll for the rest of the day.
        self._connect_failed = False

    @property
    def config(self) -> MqttConfig:
        return self._config

    @property
    def is_enabled(self) -> bool:
        return self._config.enabled

    def publish(self, telemetry: SensorTelemetry) -> bool:
        """Publish one reading. Returns whether it reached the broker.

        Never raises. False means "not published", which callers treat as
        unremarkable: the reading is already in the DB log either way.
        """
        if not self._config.enabled:
            return False
        client = self._ensure_client()
        if client is None:
            return False
        try:
            result = client.publish(self._config.topic, json.dumps(telemetry.to_message()))
        except Exception as exc:
            _log.warning("MQTT publish to %s failed: %s", self._config.topic, exc)
            return False
        # paho reports delivery by return code rather than by raising.
        if getattr(result, "rc", 0) != 0:
            _log.warning("MQTT publish to %s rejected (rc=%s)", self._config.topic, result.rc)
            return False
        _log.debug("Published %s telemetry to %s", telemetry.sensor_type, self._config.topic)
        return True

    def close(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is None:
            return
        try:
            client.loop_stop()
            client.disconnect()
        except Exception as exc:
            _log.debug("MQTT disconnect raised: %s", exc)

    def _ensure_client(self) -> Any:
        with self._lock:
            if self._client is not None or self._connect_failed:
                return self._client
            self._client = self._connect()
            if self._client is None:
                self._connect_failed = True
            return self._client

    def _connect(self) -> Any:
        # Lazy import: paho is the optional `mqtt` extra, so a node that does not
        # publish need not install it. Matches the driver-level guards elsewhere.
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            _log.warning(
                "MQTT_ENABLED is set but paho-mqtt is not installed, so telemetry "
                "will not be published. Install it with: uv sync --extra mqtt"
            )
            return None

        try:
            # paho 2.x requires an explicit callback API version and warns
            # without one; 1.x has no such argument. We only publish, so the
            # newer callback signatures cost nothing. The existing lab publisher
            # omits this and takes the deprecation warning -- matching its WIRE
            # FORMAT is required, matching its deprecated call is not.
            if hasattr(mqtt, "CallbackAPIVersion"):
                client = mqtt.Client(
                    callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                    protocol=mqtt.MQTTv5,
                )
            else:  # pragma: no cover - paho 1.x
                client = mqtt.Client(protocol=mqtt.MQTTv5)
            if self._config.username and self._config.password:
                client.username_pw_set(self._config.username, self._config.password)
            client.connect(self._config.host, self._config.port, self._config.keepalive_s)
            # Background network loop: keeps the connection alive and retries
            # delivery without the sensor thread ever waiting on the socket.
            client.loop_start()
        except Exception as exc:
            _log.error(
                "Could not connect to the MQTT broker at %s:%s (%s); telemetry will "
                "not be published this session",
                self._config.host,
                self._config.port,
                exc,
            )
            return None
        _log.info(
            "MQTT telemetry sink connected to %s:%s, topic %s",
            self._config.host,
            self._config.port,
            self._config.topic,
        )
        return client


_sink: MqttTelemetrySink | None = None
_sink_lock = threading.Lock()


def get_mqtt_sink() -> MqttTelemetrySink:
    """Process-wide sink, built from the environment on first use.

    A singleton because one broker connection per process is the point: several
    ExNode types on one node share it rather than each opening a socket.
    """
    global _sink
    with _sink_lock:
        if _sink is None:
            _sink = MqttTelemetrySink()
        return _sink


def set_mqtt_sink(sink: MqttTelemetrySink | None) -> None:
    """Override the singleton (tests)."""
    global _sink
    with _sink_lock:
        _sink = sink
