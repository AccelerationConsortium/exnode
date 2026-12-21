"""
Sensor telemetry: the wire format, and the incubator's mapping into it
> ExNodeFactory

The format is a CONTRACT with the publishers and consumers that share it: a
dashboard routes on ``sensor_type`` and charts ``data``. A
renamed key or a changed ``sensor_type`` does not fail loudly; the reading simply
stops appearing where operators look for it. So it is pinned here field by field,
against no broker and no network.
"""

from __future__ import annotations

from typing import ClassVar

import pytest

from execution_node.core.mqtt_publisher import MqttConfig, MqttTelemetrySink
from execution_node.core.telemetry import (
    QUALITY_INVALID,
    QUALITY_VALID,
    SensorTelemetry,
    local_timestamp,
)
from execution_node.ex_node_types.incubator.telemetry import (
    DEFAULT_SENSOR_TYPE,
    build_climate_telemetry,
    sensor_type_for,
)


class TestWireFormat:
    """Every field the shared sensor handler expects, spelled as it expects it."""

    def _telemetry(self, **overrides) -> SensorTelemetry:
        defaults = {
            "client_id": "incubator-1",
            "sensor_type": "Scila-Environmental",
            "data": {"temperature": 37.0, "humidity": 95.0, "co2": 5.0},
            "set_points": {"temperature": 37.0},
            "location": "Lab Room 101",
            "ip_address": "192.0.2.10",
            "interval_s": 60,
        }
        return SensorTelemetry(**{**defaults, **overrides})

    def test_every_expected_key_is_present(self):
        message = self._telemetry().to_message()
        for key in (
            "client_id",
            "data_quality",
            "location",
            "ip_address",
            "mac_address",
            "sensor_type",
            "interval",
            "timestamp",
            "set_points",
            "thresholds",
            "data",
        ):
            assert key in message, f"missing wire key: {key}"

    def test_no_unexpected_keys_creep_in(self):
        """A consumer parsing strictly would break on an extra field."""
        assert set(self._telemetry().to_message()) == {
            "client_id",
            "data_quality",
            "location",
            "ip_address",
            "mac_address",
            "sensor_type",
            "interval",
            "timestamp",
            "set_points",
            "thresholds",
            "data",
        }

    def test_location_is_prefixed_with_the_device(self):
        """The existing publishers' convention: "<device>: <location>"."""
        assert self._telemetry().to_message()["location"] == "incubator-1: Lab Room 101"

    def test_location_falls_back_to_the_device_alone(self):
        assert self._telemetry(location=None).to_message()["location"] == "incubator-1"

    def test_data_quality_reflects_whether_anything_was_measured(self):
        assert self._telemetry().to_message()["data_quality"] == QUALITY_VALID
        assert self._telemetry(data={}).to_message()["data_quality"] == QUALITY_INVALID

    def test_the_interval_is_the_publish_cadence(self):
        assert self._telemetry(interval_s=60).to_message()["interval"] == 60

    def test_metadata_is_absent_unless_supplied(self):
        """A consumer that does not know the key never sees it on devices lacking it."""
        assert "metadata" not in self._telemetry().to_message()
        assert "metadata" in self._telemetry(metadata={"gate_open": True}).to_message()

    def test_the_message_does_not_alias_the_source_dicts(self):
        """A caller mutating its reading afterwards must not alter a sent message."""
        telemetry = self._telemetry()
        message = telemetry.to_message()
        telemetry.data["temperature"] = 99.0
        assert message["data"]["temperature"] == 37.0

    def test_the_timestamp_is_offset_aware_local_time(self):
        """The existing publishers stamp lab-local time, not UTC."""
        stamp = local_timestamp()
        assert "T" in stamp
        assert stamp.endswith(("+00:00",)) or "+" in stamp or "-" in stamp.split("T")[1]

    def test_the_configured_zone_is_used(self, monkeypatch):
        """The same POSTGRES_TIMEZONE the database session uses, so a reading
        and the log rows beside it agree. No zone is built into the code."""
        monkeypatch.delenv("POSTGRES_SESSION_TIMEZONE", raising=False)
        monkeypatch.setenv("POSTGRES_TIMEZONE", "Asia/Tokyo")

        assert local_timestamp().endswith("+09:00")

    @pytest.mark.parametrize("value", [None, "auto", "Not/AZone"])
    def test_without_a_usable_zone_it_is_the_hosts(self, monkeypatch, value):
        from datetime import datetime

        monkeypatch.delenv("POSTGRES_SESSION_TIMEZONE", raising=False)
        if value is None:
            monkeypatch.delenv("POSTGRES_TIMEZONE", raising=False)
        else:
            monkeypatch.setenv("POSTGRES_TIMEZONE", value)

        host_offset = datetime.now().astimezone().isoformat()[-6:]
        assert local_timestamp()[-6:] == host_offset


class TestIncubatorMapping:
    """Two vocabularies meet here, and getting it wrong is silent."""

    SCILA_READING: ClassVar[dict[str, object]] = {
        "temperature_c": 37.0,
        "setpoint_c": 37.5,
        "temperature_control_enabled": True,
    }

    def test_measured_values_land_under_their_wire_names(self):
        telemetry = build_climate_telemetry(
            self.SCILA_READING, device_name="scila", driver_type="PLR_inheco"
        )
        assert telemetry is not None
        assert telemetry.data == {"temperature": 37.0}

    def test_setpoints_are_separated_from_measurements(self):
        """A consumer charts one and annotates with the other; merging them lies."""
        telemetry = build_climate_telemetry(
            self.SCILA_READING, device_name="scila", driver_type="PLR_inheco"
        )
        assert telemetry.set_points == {"temperature": 37.5}
        assert "setpoint_c" not in telemetry.data

    def test_a_scila_publishes_only_what_it_measures(self):
        """No humidity sensor means no humidity key -- not a null to plot as zero."""
        telemetry = build_climate_telemetry(
            {"temperature_c": 37.0, "setpoint_c": 37.0},
            device_name="scila",
            driver_type="PLR_inheco",
        )
        assert telemetry.data == {"temperature": 37.0}
        assert "humidity" not in telemetry.data
        assert "co2" not in telemetry.data

    def test_the_shipped_drivers_share_one_sensor_type(self):
        """The mock reports as the hardware it simulates, so a dashboard routes it alike."""
        assert sensor_type_for("PLR_inheco") == "Scila-Environmental"
        assert sensor_type_for("mock") == "Scila-Environmental"

    def test_an_unmapped_driver_is_visible_rather_than_blank(self):
        assert sensor_type_for("my_driver") == DEFAULT_SENSOR_TYPE
        assert sensor_type_for(None) == DEFAULT_SENSOR_TYPE
        telemetry = build_climate_telemetry(
            {"temperature_c": 37.0, "temperature_control_enabled": True},
            device_name="incubator-1",
            driver_type="my_driver",
        )
        assert telemetry.data == {"temperature": 37.0}
        assert telemetry.metadata["temperature_control_enabled"] is True

    def test_nothing_measurable_publishes_nothing(self):
        """A message of all-nulls tells a consumer only that the node is alive."""
        assert build_climate_telemetry({}, device_name="x", driver_type="PLR_inheco") is None
        assert build_climate_telemetry(None, device_name="x", driver_type="PLR_inheco") is None
        assert (
            build_climate_telemetry(
                {"temperature_control_enabled": True}, device_name="x", driver_type="PLR_inheco"
            )
            is None
        )


class TestSinkIsOffAndSafeByDefault:
    def test_publishing_is_disabled_unless_asked_for(self, monkeypatch):
        """Two publishers on one topic duplicate readings, so this must be opt-in."""
        monkeypatch.delenv("MQTT_ENABLED", raising=False)
        assert MqttConfig.from_env().enabled is False

    def test_a_disabled_sink_publishes_nothing_and_does_not_raise(self):
        sink = MqttTelemetrySink(MqttConfig(enabled=False))
        telemetry = SensorTelemetry(client_id="x", sensor_type="X", data={"temperature": 1.0})
        assert sink.publish(telemetry) is False

    def test_a_disabled_sink_never_touches_the_network(self):
        """Constructing one on a node with no broker must cost nothing."""
        sink = MqttTelemetrySink(MqttConfig(enabled=False))
        sink.publish(SensorTelemetry(client_id="x", sensor_type="X", data={"t": 1.0}))
        assert sink._client is None

    def test_an_unreachable_broker_is_reported_false_not_raised(self):
        """A broker being down must cost a telemetry message, nothing more."""
        sink = MqttTelemetrySink(MqttConfig(enabled=True, host="127.0.0.1", port=1))
        result = sink.publish(SensorTelemetry(client_id="x", sensor_type="X", data={"t": 1.0}))
        assert result is False

    def test_env_var_names_match_the_existing_publishers(self, monkeypatch):
        """So an operator can carry an existing .env across unchanged."""
        monkeypatch.setenv("MQTT_ENABLED", "true")
        monkeypatch.setenv("MQTT_BROKER", "broker.lab")
        monkeypatch.setenv("MQTT_PORT", "8883")
        monkeypatch.setenv("MQTT_OUTPUT_TOPIC", "sensor/data")
        config = MqttConfig.from_env()
        assert (config.enabled, config.host, config.port, config.topic) == (
            True,
            "broker.lab",
            8883,
            "sensor/data",
        )

    @pytest.mark.parametrize("raw", ["1", "true", "TRUE", "yes", "on"])
    def test_truthy_spellings_all_enable(self, monkeypatch, raw):
        monkeypatch.setenv("MQTT_ENABLED", raw)
        assert MqttConfig.from_env().enabled is True

    @pytest.mark.parametrize("raw", ["0", "false", "no", "off", ""])
    def test_everything_else_leaves_it_disabled(self, monkeypatch, raw):
        monkeypatch.setenv("MQTT_ENABLED", raw)
        assert MqttConfig.from_env().enabled is False

    def test_a_nonsense_port_falls_back_instead_of_crashing_the_node(self, monkeypatch):
        monkeypatch.setenv("MQTT_PORT", "not-a-port")
        assert MqttConfig.from_env().port == 1883
