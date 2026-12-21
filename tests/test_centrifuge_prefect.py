"""
Centrifuge Prefect Adapter Tests
> ExNodeFactory

Unit tests for centrifuge Prefect tasks.
No Prefect server or hardware required — tasks run as plain Python functions
when prefect is not installed (PREFECT_AVAILABLE=False).
ExNodeAPIClient is mocked; only HTTP call shape and error propagation are tested.
"""

from unittest.mock import MagicMock

import pytest

# =============================================================================
# Helpers
# =============================================================================


def _make_client(post_return=None, get_return=None):
    from execution_node.adapters.prefect import ExNodeAPIClient

    client = MagicMock(spec=ExNodeAPIClient)
    client.post.return_value = post_return or {"success": True, "message": "ok"}
    client.get.return_value = get_return or {"state": "IDLE", "state_text": "IDLE"}
    return client


def _failure(message="device error"):
    return {"success": False, "message": message}


# =============================================================================
# Connection tasks
# =============================================================================


class TestCentrifugeConnectTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_connect

        client = _make_client()
        centrifuge_connect.fn(client)
        client.post.assert_called_once_with(
            "centrifuge/connect",
            {"profile": "default", "timeout_s": 60.0, "simulator": False},
        )

    def test_custom_profile_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_connect

        client = _make_client()
        centrifuge_connect.fn(client, profile="my_profile", timeout_s=90.0)
        body = client.post.call_args[0][1]
        assert body["profile"] == "my_profile"
        assert body["timeout_s"] == 90.0

    def test_simulator_flag_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_connect

        client = _make_client()
        centrifuge_connect.fn(client, simulator=True)
        assert client.post.call_args[0][1]["simulator"] is True

    def test_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_connect

        client = _make_client(post_return=_failure("port busy"))
        with pytest.raises(ExNodeAPIError):
            centrifuge_connect.fn(client)

    def test_returns_api_response(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_connect

        client = _make_client(post_return={"success": True, "message": "connected"})
        result = centrifuge_connect.fn(client)
        assert result["success"] is True


class TestCentrifugeDisconnectTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_disconnect

        client = _make_client()
        centrifuge_disconnect.fn(client)
        client.post.assert_called_once_with("centrifuge/disconnect", {"simulator": False})

    def test_does_not_raise_on_failure(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_disconnect

        client = _make_client(post_return=_failure())
        result = centrifuge_disconnect.fn(client)
        assert result["success"] is False


class TestCentrifugeStatusTask:
    def test_calls_get_not_post(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_status

        client = _make_client()
        centrifuge_status.fn(client)
        client.get.assert_called_once_with("centrifuge/status")
        client.post.assert_not_called()

    def test_returns_status_dict(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_status

        client = _make_client(get_return={"state": "READY", "driver_initialized": True})
        result = centrifuge_status.fn(client)
        assert result["state"] == "READY"


# =============================================================================
# Movement tasks
# =============================================================================


class TestCentrifugeHomeTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_home

        client = _make_client()
        centrifuge_home.fn(client)
        client.post.assert_called_once_with(
            "centrifuge/home", {"timeout_s": 60.0, "simulator": False}
        )

    def test_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_home

        client = _make_client(post_return=_failure("arm stuck"))
        with pytest.raises(ExNodeAPIError):
            centrifuge_home.fn(client)


class TestCentrifugeParkTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_park

        client = _make_client()
        centrifuge_park.fn(client)
        client.post.assert_called_once_with(
            "centrifuge/park", {"timeout_s": 30.0, "simulator": False}
        )

    def test_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_park

        client = _make_client(post_return=_failure())
        with pytest.raises(ExNodeAPIError):
            centrifuge_park.fn(client)


# =============================================================================
# Door tasks
# =============================================================================


class TestCentrifugeDoorTasks:
    def test_door_open_default_bucket(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_door_open

        client = _make_client()
        centrifuge_door_open.fn(client)
        body = client.post.call_args[0][1]
        assert body["bucket_number"] == 1

    def test_door_open_bucket_two(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_door_open

        client = _make_client()
        centrifuge_door_open.fn(client, bucket_number=2)
        assert client.post.call_args[0][1]["bucket_number"] == 2

    def test_door_open_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_door_open

        client = _make_client(post_return=_failure())
        with pytest.raises(ExNodeAPIError):
            centrifuge_door_open.fn(client)

    def test_door_close_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_door_close

        client = _make_client()
        centrifuge_door_close.fn(client)
        assert client.post.call_args[0][0] == "centrifuge/door_close"

    def test_door_close_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_door_close

        client = _make_client(post_return=_failure())
        with pytest.raises(ExNodeAPIError):
            centrifuge_door_close.fn(client)


# =============================================================================
# Plate tasks
# =============================================================================


class TestCentrifugePlateTasks:
    def test_load_plate_default_params(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_load_plate

        client = _make_client()
        centrifuge_load_plate.fn(client)
        body = client.post.call_args[0][1]
        assert body["bucket_number"] == 1
        assert body["gripper_offset"] == 8.0
        assert body["plate_height"] == 15.0

    def test_load_plate_custom_bucket(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_load_plate

        client = _make_client()
        centrifuge_load_plate.fn(client, bucket_number=2)
        assert client.post.call_args[0][1]["bucket_number"] == 2

    def test_load_plate_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_load_plate

        client = _make_client(post_return=_failure("gripper blocked"))
        with pytest.raises(ExNodeAPIError):
            centrifuge_load_plate.fn(client)

    def test_unload_plate_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_unload_plate

        client = _make_client()
        centrifuge_unload_plate.fn(client, bucket_number=1)
        assert client.post.call_args[0][0] == "centrifuge/unload_plate"

    def test_unload_plate_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_unload_plate

        client = _make_client(post_return=_failure())
        with pytest.raises(ExNodeAPIError):
            centrifuge_unload_plate.fn(client)


# =============================================================================
# Spin tasks
# =============================================================================


class TestCentrifugeSpinTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin

        client = _make_client()
        centrifuge_spin.fn(client, velocity_percent=50, time_seconds=60)
        assert client.post.call_args[0][0] == "centrifuge/spin"

    def test_velocity_and_duration_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin

        client = _make_client()
        centrifuge_spin.fn(client, velocity_percent=75, time_seconds=120)
        body = client.post.call_args[0][1]
        assert body["velocity_percent"] == 75
        assert body["time_seconds"] == 120

    def test_accel_decel_defaults(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin

        client = _make_client()
        centrifuge_spin.fn(client, velocity_percent=50, time_seconds=30)
        body = client.post.call_args[0][1]
        assert body["accel_percent"] == 50
        assert body["decel_percent"] == 50

    def test_custom_accel_decel(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin

        client = _make_client()
        centrifuge_spin.fn(
            client, velocity_percent=50, time_seconds=30, accel_percent=30, decel_percent=20
        )
        body = client.post.call_args[0][1]
        assert body["accel_percent"] == 30
        assert body["decel_percent"] == 20

    def test_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin

        client = _make_client(post_return=_failure("spin timeout"))
        with pytest.raises(ExNodeAPIError):
            centrifuge_spin.fn(client, velocity_percent=50, time_seconds=60)

    def test_simulator_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin

        client = _make_client()
        centrifuge_spin.fn(client, velocity_percent=50, time_seconds=10, simulator=True)
        assert client.post.call_args[0][1]["simulator"] is True


class TestCentrifugeSpinCycleTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin_cycle

        client = _make_client()
        centrifuge_spin_cycle.fn(client, velocity_percent=50, time_seconds=60)
        assert client.post.call_args[0][0] == "centrifuge/spin_cycle"

    def test_velocity_and_duration_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin_cycle

        client = _make_client()
        centrifuge_spin_cycle.fn(client, velocity_percent=75, time_seconds=120)
        body = client.post.call_args[0][1]
        assert body["velocity_percent"] == 75
        assert body["time_seconds"] == 120

    def test_accel_decel_defaults(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin_cycle

        client = _make_client()
        centrifuge_spin_cycle.fn(client, velocity_percent=50, time_seconds=30)
        body = client.post.call_args[0][1]
        assert body["accel_percent"] == 50
        assert body["decel_percent"] == 50

    def test_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin_cycle

        client = _make_client(post_return=_failure("spin cycle timeout"))
        with pytest.raises(ExNodeAPIError):
            centrifuge_spin_cycle.fn(client, velocity_percent=50, time_seconds=60)

    def test_simulator_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_spin_cycle

        client = _make_client()
        centrifuge_spin_cycle.fn(client, velocity_percent=50, time_seconds=10, simulator=True)
        assert client.post.call_args[0][1]["simulator"] is True


class TestCentrifugeStopSpinTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_stop_spin

        client = _make_client()
        centrifuge_stop_spin.fn(client)
        client.post.assert_called_once_with(
            "centrifuge/stop_spin", {"bucket_number": 1, "simulator": False}
        )

    def test_default_bucket_number(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_stop_spin

        client = _make_client()
        centrifuge_stop_spin.fn(client)
        assert client.post.call_args[0][1]["bucket_number"] == 1

    def test_custom_bucket_number(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_stop_spin

        client = _make_client()
        centrifuge_stop_spin.fn(client, bucket_number=2)
        assert client.post.call_args[0][1]["bucket_number"] == 2

    def test_does_not_raise_on_failure(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_stop_spin

        client = _make_client(post_return=_failure())
        result = centrifuge_stop_spin.fn(client)
        assert result["success"] is False


class TestCentrifugeEmergencyStopTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import (
            centrifuge_emergency_stop,
        )

        client = _make_client()
        centrifuge_emergency_stop.fn(client)
        client.post.assert_called_once_with("centrifuge/stop", {"simulator": False})

    def test_does_not_raise_on_failure(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import (
            centrifuge_emergency_stop,
        )

        client = _make_client(post_return=_failure())
        result = centrifuge_emergency_stop.fn(client)
        assert result["success"] is False


# =============================================================================
# Recovery and resource tasks
# =============================================================================


class TestCentrifugeAbortTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_abort

        client = _make_client()
        centrifuge_abort.fn(client)
        client.post.assert_called_once_with("centrifuge/abort", {"simulator": False})

    def test_does_not_raise_on_failure(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_abort

        client = _make_client(post_return=_failure())
        result = centrifuge_abort.fn(client)
        assert result["success"] is False

    def test_simulator_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_abort

        client = _make_client()
        centrifuge_abort.fn(client, simulator=True)
        assert client.post.call_args[0][1]["simulator"] is True


class TestCentrifugeAcknowledgeErrorTask:
    def test_calls_correct_endpoint(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import (
            centrifuge_acknowledge_error,
        )

        client = _make_client()
        centrifuge_acknowledge_error.fn(client)
        client.post.assert_called_once_with("centrifuge/acknowledge_error", {"simulator": False})

    def test_raises_on_failure(self):
        from execution_node.adapters.prefect import ExNodeAPIError
        from execution_node.ex_node_types.centrifuge.adapters.prefect import (
            centrifuge_acknowledge_error,
        )

        client = _make_client(post_return=_failure("driver not connected"))
        with pytest.raises(ExNodeAPIError):
            centrifuge_acknowledge_error.fn(client)

    def test_returns_result_on_success(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import (
            centrifuge_acknowledge_error,
        )

        client = _make_client(post_return={"success": True, "message": "cleared"})
        result = centrifuge_acknowledge_error.fn(client)
        assert result["success"] is True


class TestCentrifugeGetResourcesTask:
    def test_calls_get_not_post(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import (
            centrifuge_get_resources,
        )

        client = _make_client()
        centrifuge_get_resources.fn(client)
        client.get.assert_called_once_with("centrifuge/resources")
        client.post.assert_not_called()

    def test_returns_resources_dict(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import (
            centrifuge_get_resources,
        )

        payload = {"resources": {"bucket_1": "empty", "bucket_2": "occupied"}}
        client = _make_client(get_return=payload)
        result = centrifuge_get_resources.fn(client)
        assert result is payload


class TestTaskAnnotationsResolve:
    """C5: the spin-cycle task's annotations must resolve via get_type_hints.

    Under ``from __future__ import annotations`` a name used but not imported
    (e.g. ``Dict`` with only ``Any`` imported) raises NameError when Prefect/
    tooling introspects the signature — invisible to py_compile.
    """

    def test_spin_cycle_hints_resolve(self):
        import typing

        from execution_node.ex_node_types.centrifuge.adapters import prefect as pf

        # Unwrap the Prefect Task to its underlying function when installed.
        fn = getattr(pf.centrifuge_spin_cycle, "fn", pf.centrifuge_spin_cycle)
        typing.get_type_hints(fn)  # raises NameError on an unimported name


class TestSpinFlowPreflight:
    """M-CF4: the shipped spin flow failed four steps in when the shelf was empty.

    load_plate moves a plate FROM the transfer station INTO a bucket -- it cannot
    put one there. The centrifuge has no sensor on that shelf; it goes by its
    resource records, hydrated from storage_locations when connect builds the
    resource manager. So the flow CAN run on hardware, but only if whoever placed
    the plate recorded it. Previously nothing said so, and the run died inside
    load_plate with a resource conflict after connecting, homing and opening the
    door.
    """

    @staticmethod
    def _flow_module():
        import sys

        sys.path.insert(0, ".")
        from flows import centrifuge_spin_flow

        return centrifuge_spin_flow

    def _patch_resources(self, monkeypatch, station: dict | None):
        """Control what the resources task reports.

        centrifuge_get_resources is a Prefect @task -- the helper calls it as a
        task on purpose, so the check is tracked like any other step in the run.
        That means it needs a server outside a flow, so tests substitute it.
        """
        from execution_node.ex_node_types.centrifuge.constants import TRANSFER_STATION

        mod = self._flow_module()
        resources = {} if station is None else {TRANSFER_STATION: station}
        calls = []

        def _fake(client):
            calls.append(client)
            return {"resources": resources}

        monkeypatch.setattr(mod, "centrifuge_get_resources", _fake)
        return mod, calls

    def test_an_empty_shelf_stops_the_run_before_the_device_is_touched(self, monkeypatch):
        mod, _ = self._patch_resources(monkeypatch, {"is_occupied": False, "occupied_by": None})

        with pytest.raises(RuntimeError) as exc:
            mod._require_plate_on_transfer_station(MagicMock(), simulator=False)

        message = str(exc.value)
        assert "transfer station is empty" in message
        assert "resources/occupy" in message, "the error must say how to fix it"

    def test_the_shelf_is_read_under_the_name_the_resource_manager_uses(self, monkeypatch):
        """A real loaded shelf, reported the way GET /resources reports it.

        The resource manager keys its state by location name, and nothing else
        reaches the flow. The check once looked the shelf up as
        ``transfer_station``, found nothing, and refused every real run with a
        plate on the shelf.
        """
        from execution_node.ex_node_types.centrifuge.constants import NAME_TO_LOCATION_NUMBER
        from execution_node.ex_node_types.centrifuge.resource_manager import (
            CentrifugeResourceManager,
        )

        manager = CentrifugeResourceManager(device_id=None)
        # Location 0 is the shelf a plate is loaded from (constants.DEFAULT_RESOURCES).
        name = next(n for n, number in NAME_TO_LOCATION_NUMBER.items() if number == 0)
        manager.occupy(name, occupied_by=42)
        mod = self._flow_module()
        monkeypatch.setattr(
            mod, "centrifuge_get_resources", lambda client: {"resources": manager.get_all()}
        )

        mod._require_plate_on_transfer_station(MagicMock(), simulator=False)  # must not raise

    def test_the_fix_it_tells_the_operator_names_a_real_shelf(self, monkeypatch):
        """Following the error's own advice must work: the resource_name it
        quotes has to be one the centrifuge's occupy endpoint accepts."""
        import json
        import re

        from execution_node.ex_node_types.centrifuge.constants import NAME_TO_LOCATION_NUMBER

        mod, _ = self._patch_resources(monkeypatch, {"is_occupied": False})
        with pytest.raises(RuntimeError) as exc:
            mod._require_plate_on_transfer_station(MagicMock(), simulator=False)

        body = json.loads(re.search(r"\{.*?\}", str(exc.value)).group(0))
        assert body["resource_name"] in NAME_TO_LOCATION_NUMBER

    def test_a_loaded_shelf_lets_the_run_proceed(self, monkeypatch):
        mod, _ = self._patch_resources(monkeypatch, {"is_occupied": True, "occupied_by": 42})

        mod._require_plate_on_transfer_station(MagicMock(), simulator=False)  # must not raise

    def test_a_missing_resource_entry_is_treated_as_empty(self, monkeypatch):
        """Fail closed: no record of the shelf is not evidence of a plate."""
        mod, _ = self._patch_resources(monkeypatch, None)

        with pytest.raises(RuntimeError):
            mod._require_plate_on_transfer_station(MagicMock(), simulator=False)

    def test_simulator_runs_skip_the_check(self, monkeypatch):
        """A dry run has no physical plate, so requiring one would block rehearsal."""
        mod, calls = self._patch_resources(monkeypatch, {"is_occupied": False})

        mod._require_plate_on_transfer_station(MagicMock(), simulator=True)  # must not raise
        assert not calls, "a dry run should not even query resources"

    def test_the_flow_checks_before_it_homes(self):
        """Order matters: the point is to fail before moving anything."""
        import inspect

        mod = self._flow_module()
        body = inspect.getsource(mod.spin_flow)
        for check_name in ("_require_plate_on_transfer_station", "_require_a_balanced_rotor"):
            check = body.index(check_name)
            assert check < body.index("centrifuge_home("), f"{check_name} must precede home"
            assert check < body.index("centrifuge_spin_cycle("), f"{check_name} must precede spin"
            assert body.index("centrifuge_connect(") < check, "checks need connect's hydrated state"

    def test_the_precondition_is_documented_for_whoever_runs_it(self):
        mod = self._flow_module()
        doc = mod.spin_flow.__doc__ or ""
        assert "PRECONDITION" in doc
        assert "resources/occupy" in doc
        assert "simulator:" in doc, "the dry-run option must be discoverable too"


class TestCentrifugeConnectTaskDeviceId:
    def test_device_id_is_forwarded(self):
        from execution_node.ex_node_types.centrifuge.adapters.prefect import centrifuge_connect

        client = _make_client()
        centrifuge_connect.fn(client, device_id=12)

        assert client.post.call_args[0][1]["device_id"] == 12


class _DevicesClient:
    """Answers GET /db/devices with the given rows, or raises when rows is None."""

    def __init__(self, rows: list[dict] | None):
        self.rows = rows

    def get(self, path):
        assert path == "/db/devices", "the device lookup must not use /db/discovery"
        if self.rows is None:
            raise RuntimeError("API unreachable")
        return {"devices": self.rows}


_CENTRIFUGE = {"id": 12, "name": "centrifuge-1", "category": "centrifuge", "location": "Room 1"}
_INCUBATOR = {"id": 9, "name": "scila", "category": "incubator", "location": "Room 1"}


class TestSpinFlowNeedsARealDevice:
    """A real run with no device could connect the mock and report a spin that
    never happened, so the flows that connect refuse it; the default device is
    this PC's one centrifuge from /db/devices, and the tags name it."""

    _flow_module = staticmethod(TestSpinFlowPreflight._flow_module)

    def test_a_real_run_without_a_device_is_refused(self):
        mod = self._flow_module()

        with pytest.raises(ValueError, match="device_id is required"):
            mod._require_a_real_target(None, simulator=False)

    def test_a_dry_run_or_a_named_device_is_allowed(self):
        mod = self._flow_module()

        mod._require_a_real_target(None, simulator=True)
        mod._require_a_real_target(12, simulator=False)

    @pytest.mark.parametrize("flow_name", ["spin_flow", "connect_flow"])
    def test_the_connecting_flows_refuse_before_calling_the_api(self, monkeypatch, flow_name):
        mod = self._flow_module()
        made = []
        monkeypatch.setattr(mod, "ExNodeAPIClient", lambda **kw: made.append(kw))

        with pytest.raises(ValueError, match="device_id is required"):
            getattr(mod, flow_name).fn(device_id=None, simulator=False)
        assert made == [], "no API client should be built for a refused run"

    def test_the_default_is_the_one_centrifuge_on_this_pc(self):
        mod = self._flow_module()

        assert mod._default_device_id(_DevicesClient([_INCUBATOR, _CENTRIFUGE])) == 12

    @pytest.mark.parametrize(
        "rows", [[], [_INCUBATOR], [_CENTRIFUGE, {**_CENTRIFUGE, "id": 13}], None]
    )
    def test_no_default_when_it_cannot_be_one_centrifuge(self, rows):
        """None, two, or an unreadable list: guessing would spin the wrong one."""
        mod = self._flow_module()

        assert mod._default_device_id(_DevicesClient(rows)) is None

    def test_a_labs_alias_for_the_category_is_honoured(self, monkeypatch):
        from execution_node.core import database

        mod = self._flow_module()
        monkeypatch.setitem(database.CATEGORY_SYNONYMS, "centrifuge", ("centrifuge", "spinner"))
        row = {**_CENTRIFUGE, "category": "Spinner"}

        assert mod._default_device_id(_DevicesClient([row])) == 12

    def test_tags_name_the_device_the_way_the_dashboard_filters(self):
        mod = self._flow_module()

        found = mod._device_tags(_DevicesClient([_CENTRIFUGE]), 12)

        assert {"device_tag:12", "device_id:12", "centrifuge-1", "Room 1"} <= set(found)

    def test_an_unknown_device_is_tagged_xx(self):
        mod = self._flow_module()

        assert mod._device_tags(_DevicesClient([]), None) == ["device_tag:xx"]


def _shelf_and_buckets(shelf: bool, bucket_1: bool, bucket_2: bool) -> dict:
    from execution_node.ex_node_types.centrifuge.constants import (
        PLATE_1,
        PLATE_2,
        TRANSFER_STATION,
    )

    return {
        TRANSFER_STATION: {"is_occupied": shelf},
        PLATE_1: {"is_occupied": bucket_1},
        PLATE_2: {"is_occupied": bucket_2},
    }


class TestSpinFlowRunsTheCompoundCycle:
    """spin_cycle loads the shelf plate into bucket 1, spins and returns it. The
    flow used to load bucket 1 itself first and then call spin_cycle, which the
    service always refused (validate_spin): bucket 1 was no longer empty, and with
    no counterweight in bucket 2 the rotor would have spun a single plate."""

    _flow_module = staticmethod(TestSpinFlowPreflight._flow_module)

    def _rotor_check(self, monkeypatch, resources: dict):
        mod = self._flow_module()
        monkeypatch.setattr(mod, "centrifuge_get_resources", lambda c: {"resources": resources})
        return lambda: mod._require_a_balanced_rotor(MagicMock(), simulator=False)

    def test_an_occupied_bucket_1_is_refused(self, monkeypatch):
        check = self._rotor_check(monkeypatch, _shelf_and_buckets(True, True, True))

        with pytest.raises(RuntimeError, match="plate_1 already holds a plate"):
            check()

    def test_a_missing_counterweight_is_refused(self, monkeypatch):
        check = self._rotor_check(monkeypatch, _shelf_and_buckets(True, False, False))

        with pytest.raises(RuntimeError, match="counterweight into bucket 2"):
            check()

    def test_a_rotor_the_flow_accepts_is_one_the_service_accepts(self, monkeypatch):
        """The flow's check and the service's validate_spin agree, so a run that
        passes the check up front is not refused later, mid-run."""
        from execution_node.ex_node_types.centrifuge.constants import PLATE_2, TRANSFER_STATION
        from execution_node.ex_node_types.centrifuge.resource_manager import (
            CentrifugeResourceManager,
        )

        manager = CentrifugeResourceManager(device_id=None)
        manager.occupy(PLATE_2, occupied_by=2)
        manager.occupy(TRANSFER_STATION, occupied_by=1)
        self._rotor_check(monkeypatch, manager.get_all())()  # must not raise

        manager.validate_spin()  # must not raise either

    def test_the_flow_spins_without_loading_bucket_1_itself(self, monkeypatch):
        import logging

        mod = self._flow_module()
        calls = []
        for task in (
            "centrifuge_connect",
            "centrifuge_home",
            "centrifuge_spin_cycle",
            "centrifuge_disconnect",
            "centrifuge_load_plate",
        ):
            monkeypatch.setattr(mod, task, lambda *a, _t=task, **kw: calls.append(_t) or {})
        monkeypatch.setattr(mod, "centrifuge_status", lambda c: {"state": "idle"})
        monkeypatch.setattr(
            mod,
            "centrifuge_get_resources",
            lambda c: {"resources": _shelf_and_buckets(True, False, True)},
        )
        monkeypatch.setattr(mod, "_device_tags", lambda c, d: ["device_tag:12"])
        monkeypatch.setattr(mod, "get_run_logger", lambda: logging.getLogger("test"))

        mod.spin_flow.fn(device_id=12, time_seconds=1)

        assert calls == [
            "centrifuge_connect",
            "centrifuge_home",
            "centrifuge_spin_cycle",
            "centrifuge_disconnect",
        ]
