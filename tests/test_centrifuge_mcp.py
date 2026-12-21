"""
Centrifuge MCP Adapter Tests
> ExNodeFactory

Unit tests for centrifuge MCP tools.
No FastMCP, Prefect server, or hardware required — register_centrifuge_tools
is called with a mock FastMCP instance and the service module is patched.
Only argument mapping and return-value pass-through are tested.
"""

from typing import ClassVar
from unittest.mock import MagicMock, patch

import pytest

# =============================================================================
# Helpers
# =============================================================================


def _make_tools():
    """
    Register centrifuge MCP tools against a mock FastMCP and return
    (tools_dict, mock_service).
    """
    registered = {}

    mock_mcp = MagicMock()
    mock_mcp.tool.return_value = lambda fn: registered.update({fn.__name__: fn}) or fn

    with patch("execution_node.ex_node_types.centrifuge.adapters.mcp.service") as svc:
        from execution_node.ex_node_types.centrifuge.adapters.mcp import (
            register_centrifuge_tools,
        )

        register_centrifuge_tools(mock_mcp)
        yield registered, svc


@pytest.fixture
def tools():
    yield from _make_tools()


class TestToolAnnotationsResolve:
    """C5: every registered tool's annotations must resolve via get_type_hints.

    The adapter runs under ``from __future__ import annotations``, so annotations
    are lazy strings; FastMCP resolves them with get_type_hints() when building the
    tool schema. A name used but not imported (e.g. ``Dict`` with only ``Any``
    imported) raises NameError only at that point — invisible to py_compile and to
    the mocked-decorator tests. This guards the whole module against that drift.
    """

    def test_all_tool_hints_resolve(self, tools):
        import typing

        registered, _ = tools
        assert registered, "no MCP tools registered"
        for fn in registered.values():
            typing.get_type_hints(fn)  # raises NameError on an unimported name


def _ok(**extra):
    return {"success": True, "message": "ok", **extra}


# =============================================================================
# Status tool
# =============================================================================


class TestStatusTool:
    def test_calls_get_status(self, tools):
        t, svc = tools
        svc.get_status.return_value = _ok()
        t["centrifuge_status"]()
        svc.get_status.assert_called_once_with()

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = {"state": 1, "state_text": "IDLE", "is_ready": True}
        svc.get_status.return_value = payload
        assert t["centrifuge_status"]() is payload


# =============================================================================
# Connection tools
# =============================================================================


class TestConnectTool:
    def test_profile_passed_as_keyword_not_positional(self, tools):
        """Regression: profile was incorrectly passed as first positional arg (driver)."""
        t, svc = tools
        svc.initialize.return_value = _ok()
        t["centrifuge_connect"](device_id=7, profile="custom_profile")
        kw = svc.initialize.call_args.kwargs
        assert kw["profile"] == "custom_profile"
        # driver must NOT receive the profile value
        assert kw.get("driver") != "custom_profile"

    def test_default_profile_and_timeout(self, tools):
        t, svc = tools
        svc.initialize.return_value = _ok()
        t["centrifuge_connect"](device_id=7)
        kw = svc.initialize.call_args.kwargs
        assert kw["profile"] == "default"
        assert kw["timeout_s"] == 30

    def test_device_id_forwarded(self, tools):
        t, svc = tools
        svc.initialize.return_value = _ok()
        t["centrifuge_connect"](device_id=1)
        assert svc.initialize.call_args.kwargs["device_id"] == 1

    def test_custom_timeout(self, tools):
        t, svc = tools
        svc.initialize.return_value = _ok()
        t["centrifuge_connect"](device_id=7, timeout_seconds=90)
        assert svc.initialize.call_args.kwargs["timeout_s"] == 90

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.initialize.return_value = payload
        assert t["centrifuge_connect"](device_id=7) is payload


class TestConnectRequiresADevice:
    """A real connect with no device_id attached the mock driver and reported success.

    service.initialize resolves no device and no driver to the mock, so an agent
    that called centrifuge_connect() got success=True and every later spin
    "succeeded" while the centrifuge never moved. The Prefect flows refuse this
    case; the MCP tool must too, and a dry run must stay possible.
    """

    def test_real_connect_without_device_is_refused_before_the_service(self, tools):
        t, svc = tools
        with pytest.raises(ValueError, match="device_id is required"):
            t["centrifuge_connect"]()
        svc.initialize.assert_not_called()

    def test_dry_run_without_device_is_allowed(self, tools):
        t, svc = tools
        svc.initialize.return_value = _ok()
        t["centrifuge_connect"](simulator=True)
        kw = svc.initialize.call_args.kwargs
        assert kw["device_id"] is None
        assert kw["simulator"] is True


class TestDisconnectTool:
    def test_calls_service_disconnect(self, tools):
        t, svc = tools
        svc.disconnect.return_value = _ok()
        t["centrifuge_disconnect"]()
        svc.disconnect.assert_called_once_with(simulator=False)

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.disconnect.return_value = payload
        assert t["centrifuge_disconnect"]() is payload


# =============================================================================
# Setup tools
# =============================================================================


class TestHomeTool:
    def test_default_timeout(self, tools):
        t, svc = tools
        svc.home.return_value = _ok()
        t["centrifuge_home"]()
        svc.home.assert_called_once_with(timeout_s=30, simulator=False)

    def test_custom_timeout(self, tools):
        t, svc = tools
        svc.home.return_value = _ok()
        t["centrifuge_home"](timeout_seconds=60)
        svc.home.assert_called_once_with(timeout_s=60, simulator=False)

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.home.return_value = payload
        assert t["centrifuge_home"]() is payload


class TestParkTool:
    def test_default_timeout(self, tools):
        t, svc = tools
        svc.park.return_value = _ok()
        t["centrifuge_park"]()
        svc.park.assert_called_once_with(timeout_s=30, simulator=False)

    def test_custom_timeout(self, tools):
        t, svc = tools
        svc.park.return_value = _ok()
        t["centrifuge_park"](timeout_seconds=45)
        svc.park.assert_called_once_with(timeout_s=45, simulator=False)


# =============================================================================
# Door tools
# =============================================================================


class TestDoorTools:
    def test_door_open_default_bucket(self, tools):
        t, svc = tools
        svc.door_open.return_value = _ok()
        t["centrifuge_door_open"]()
        svc.door_open.assert_called_once_with(bucket_number=1, timeout_s=30, simulator=False)

    def test_door_open_bucket_2(self, tools):
        t, svc = tools
        svc.door_open.return_value = _ok()
        t["centrifuge_door_open"](bucket_number=2)
        assert svc.door_open.call_args.kwargs["bucket_number"] == 2

    def test_door_open_custom_timeout(self, tools):
        t, svc = tools
        svc.door_open.return_value = _ok()
        t["centrifuge_door_open"](timeout_seconds=45)
        assert svc.door_open.call_args.kwargs["timeout_s"] == 45

    def test_door_close_default_timeout(self, tools):
        t, svc = tools
        svc.door_close.return_value = _ok()
        t["centrifuge_door_close"]()
        svc.door_close.assert_called_once_with(timeout_s=30, simulator=False)

    def test_door_close_custom_timeout(self, tools):
        t, svc = tools
        svc.door_close.return_value = _ok()
        t["centrifuge_door_close"](timeout_seconds=20)
        svc.door_close.assert_called_once_with(timeout_s=20, simulator=False)

    def test_door_tools_return_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.door_open.return_value = payload
        assert t["centrifuge_door_open"]() is payload


# =============================================================================
# Plate handling tools
# =============================================================================


class TestLoadPlateTool:
    def test_defaults(self, tools):
        t, svc = tools
        svc.load_plate.return_value = _ok()
        t["centrifuge_load_plate"]()
        kw = svc.load_plate.call_args.kwargs
        assert kw["bucket_number"] == 1
        assert kw["gripper_offset"] == 8.0
        assert kw["plate_height"] == 15.0
        assert kw["timeout_s"] == 60

    def test_bucket_2(self, tools):
        t, svc = tools
        svc.load_plate.return_value = _ok()
        t["centrifuge_load_plate"](bucket_number=2)
        assert svc.load_plate.call_args.kwargs["bucket_number"] == 2

    def test_custom_gripper_offset_and_plate_height(self, tools):
        t, svc = tools
        svc.load_plate.return_value = _ok()
        t["centrifuge_load_plate"](gripper_offset=10.0, plate_height=12.0)
        kw = svc.load_plate.call_args.kwargs
        assert kw["gripper_offset"] == 10.0
        assert kw["plate_height"] == 12.0

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.load_plate.return_value = payload
        assert t["centrifuge_load_plate"]() is payload


class TestUnloadPlateTool:
    def test_defaults(self, tools):
        t, svc = tools
        svc.unload_plate.return_value = _ok()
        t["centrifuge_unload_plate"]()
        kw = svc.unload_plate.call_args.kwargs
        assert kw["bucket_number"] == 1
        assert kw["gripper_offset"] == 8.0
        assert kw["plate_height"] == 15.0
        assert kw["timeout_s"] == 60

    def test_bucket_2(self, tools):
        t, svc = tools
        svc.unload_plate.return_value = _ok()
        t["centrifuge_unload_plate"](bucket_number=2)
        assert svc.unload_plate.call_args.kwargs["bucket_number"] == 2

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.unload_plate.return_value = payload
        assert t["centrifuge_unload_plate"]() is payload


# =============================================================================
# Spin tool
# =============================================================================


class TestSpinTool:
    def test_required_args_forwarded(self, tools):
        t, svc = tools
        svc.spin.return_value = _ok()
        t["centrifuge_spin"](velocity_percent=50, time_seconds=60)
        kw = svc.spin.call_args.kwargs
        assert kw["velocity_percent"] == 50
        assert kw["time_seconds"] == 60

    def test_accel_decel_defaults(self, tools):
        t, svc = tools
        svc.spin.return_value = _ok()
        t["centrifuge_spin"](velocity_percent=50, time_seconds=60)
        kw = svc.spin.call_args.kwargs
        assert kw["accel_percent"] == 50
        assert kw["decel_percent"] == 50

    def test_custom_accel_decel(self, tools):
        t, svc = tools
        svc.spin.return_value = _ok()
        t["centrifuge_spin"](
            velocity_percent=100, time_seconds=120, accel_percent=30, decel_percent=20
        )
        kw = svc.spin.call_args.kwargs
        assert kw["accel_percent"] == 30
        assert kw["decel_percent"] == 20

    def test_timeout_mapped_to_timeout_s(self, tools):
        t, svc = tools
        svc.spin.return_value = _ok()
        t["centrifuge_spin"](velocity_percent=50, time_seconds=60, timeout_seconds=400)
        assert svc.spin.call_args.kwargs["timeout_s"] == 400

    def test_default_timeout(self, tools):
        t, svc = tools
        svc.spin.return_value = _ok()
        t["centrifuge_spin"](velocity_percent=50, time_seconds=60)
        assert svc.spin.call_args.kwargs["timeout_s"] == 300

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = {"success": True, "velocity_percent": 50, "time_seconds": 60}
        svc.spin.return_value = payload
        assert t["centrifuge_spin"](velocity_percent=50, time_seconds=60) is payload


class TestSpinCycleTool:
    def test_calls_service_spin_cycle(self, tools):
        t, svc = tools
        svc.spin_cycle.return_value = _ok()
        t["centrifuge_spin_cycle"](velocity_percent=50, time_seconds=60)
        svc.spin_cycle.assert_called_once()

    def test_required_args_forwarded(self, tools):
        t, svc = tools
        svc.spin_cycle.return_value = _ok()
        t["centrifuge_spin_cycle"](velocity_percent=75, time_seconds=120)
        kw = svc.spin_cycle.call_args.kwargs
        assert kw["velocity_percent"] == 75
        assert kw["time_seconds"] == 120

    def test_accel_decel_defaults(self, tools):
        t, svc = tools
        svc.spin_cycle.return_value = _ok()
        t["centrifuge_spin_cycle"](velocity_percent=50, time_seconds=60)
        kw = svc.spin_cycle.call_args.kwargs
        assert kw["accel_percent"] == 50
        assert kw["decel_percent"] == 50

    def test_timeout_mapped_to_timeout_s(self, tools):
        t, svc = tools
        svc.spin_cycle.return_value = _ok()
        t["centrifuge_spin_cycle"](velocity_percent=50, time_seconds=60, timeout_seconds=400)
        assert svc.spin_cycle.call_args.kwargs["timeout_s"] == 400

    def test_default_timeout(self, tools):
        t, svc = tools
        svc.spin_cycle.return_value = _ok()
        t["centrifuge_spin_cycle"](velocity_percent=50, time_seconds=60)
        assert svc.spin_cycle.call_args.kwargs["timeout_s"] == 300

    def test_does_not_call_standalone_spin(self, tools):
        """spin_cycle tool must route to the compound op, never the reserved spin."""
        t, svc = tools
        svc.spin_cycle.return_value = _ok()
        t["centrifuge_spin_cycle"](velocity_percent=50, time_seconds=60)
        svc.spin.assert_not_called()


# =============================================================================
# Safety tools
# =============================================================================


class TestStopSpinTool:
    def test_default_bucket(self, tools):
        t, svc = tools
        svc.stop_spin.return_value = _ok()
        t["centrifuge_stop_spin"]()
        svc.stop_spin.assert_called_once_with(bucket_number=1, simulator=False)

    def test_custom_bucket(self, tools):
        t, svc = tools
        svc.stop_spin.return_value = _ok()
        t["centrifuge_stop_spin"](bucket_number=2)
        svc.stop_spin.assert_called_once_with(bucket_number=2, simulator=False)

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.stop_spin.return_value = payload
        assert t["centrifuge_stop_spin"]() is payload


class TestStopTool:
    def test_calls_service_stop(self, tools):
        t, svc = tools
        svc.stop.return_value = _ok()
        t["centrifuge_stop"]()
        svc.stop.assert_called_once_with(simulator=False)

    def test_stop_not_abort(self, tools):
        t, svc = tools
        svc.stop.return_value = _ok()
        t["centrifuge_stop"]()
        svc.abort.assert_not_called()

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.stop.return_value = payload
        assert t["centrifuge_stop"]() is payload


class TestAbortTool:
    def test_calls_service_abort(self, tools):
        t, svc = tools
        svc.abort.return_value = _ok()
        t["centrifuge_abort"]()
        svc.abort.assert_called_once_with()

    def test_abort_not_stop(self, tools):
        t, svc = tools
        svc.abort.return_value = _ok()
        t["centrifuge_abort"]()
        svc.stop.assert_not_called()

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.abort.return_value = payload
        assert t["centrifuge_abort"]() is payload


# =============================================================================
# Recovery tools
# =============================================================================


class TestAcknowledgeErrorTool:
    def test_calls_service(self, tools):
        t, svc = tools
        svc.acknowledge_error.return_value = _ok()
        t["centrifuge_acknowledge_error"]()
        svc.acknowledge_error.assert_called_once_with()

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = _ok()
        svc.acknowledge_error.return_value = payload
        assert t["centrifuge_acknowledge_error"]() is payload


# =============================================================================
# Resource tool
# =============================================================================


class TestGetResourcesTool:
    def test_calls_service(self, tools):
        t, svc = tools
        svc.get_resources.return_value = {"resources": {}}
        t["centrifuge_get_resources"]()
        svc.get_resources.assert_called_once_with()

    def test_returns_service_result(self, tools):
        t, svc = tools
        payload = {"resources": {"bucket_1": "occupied", "bucket_2": "empty"}}
        svc.get_resources.return_value = payload
        assert t["centrifuge_get_resources"]() is payload


# =============================================================================
# Tool registration completeness
# =============================================================================


class TestToolRegistration:
    EXPECTED_TOOLS: ClassVar[set[str]] = {
        "centrifuge_status",
        "centrifuge_connect",
        "centrifuge_disconnect",
        "centrifuge_home",
        "centrifuge_park",
        "centrifuge_door_open",
        "centrifuge_door_close",
        "centrifuge_load_plate",
        "centrifuge_unload_plate",
        "centrifuge_spin",
        "centrifuge_spin_cycle",
        "centrifuge_stop_spin",
        "centrifuge_stop",
        "centrifuge_abort",
        "centrifuge_acknowledge_error",
        "centrifuge_release_e_stop",
        "centrifuge_get_resources",
    }

    def test_all_expected_tools_registered(self, tools):
        t, _ = tools
        missing = self.EXPECTED_TOOLS - set(t.keys())
        assert not missing, f"Tools not registered: {missing}"

    def test_no_unexpected_tools_registered(self, tools):
        t, _ = tools
        extra = set(t.keys()) - self.EXPECTED_TOOLS
        assert not extra, f"Unexpected tools registered: {extra}"


class TestCentrifugeDryRunParity:
    """M-CF-MCP-DRYRUN: the MCP surface had no simulator flag, so agents had no dry run.

    REST exposes it 18 times and Prefect 28; MCP exposed it zero times across 17
    tools. All three adapters translate for one service layer and should differ
    in protocol, never in capability -- so an AI agent was the only caller that
    could not rehearse a spin before running one for real.
    """

    SAFE_VALUES: ClassVar[dict] = {
        "velocity_percent": 50,
        "time_seconds": 60,
        "bucket_number": 1,
    }

    @classmethod
    def _synthesise(cls, fn):
        import inspect

        kwargs = {}
        for name, param in inspect.signature(fn).parameters.items():
            if param.default is not inspect.Parameter.empty:
                continue
            if name in cls.SAFE_VALUES:
                kwargs[name] = cls.SAFE_VALUES[name]
            elif param.annotation is float:
                kwargs[name] = 1.0
            elif param.annotation is int:
                kwargs[name] = 1
            else:
                kwargs[name] = "x"
        return kwargs

    def test_every_simulator_tool_forwards_the_flag(self, tools):
        import inspect

        t, svc = tools
        checked = []
        for name, fn in t.items():
            if "simulator" not in inspect.signature(fn).parameters:
                continue
            svc.reset_mock()
            fn(simulator=True, **self._synthesise(fn))
            assert any(c.kwargs.get("simulator") is True for c in svc.method_calls), (
                f"{name} accepts simulator but never forwarded it; an agent asking "
                f"for a dry run would spin the real centrifuge. calls={svc.method_calls}"
            )
            checked.append(name)
        assert len(checked) == 13, f"expected 13 dry-run-capable tools, got {len(checked)}"

    def test_simulator_binds_to_the_real_service_signature(self, tools):
        """A forwarded kwarg the real UO does not accept only fails at call time."""
        import inspect

        from execution_node.ex_node_types.centrifuge import service as real_service

        t, svc = tools
        for fn in t.values():
            if "simulator" not in inspect.signature(fn).parameters:
                continue
            svc.reset_mock()
            fn(simulator=True, **self._synthesise(fn))
            call = next(c for c in svc.method_calls if c.kwargs.get("simulator") is True)
            inspect.signature(getattr(real_service, call[0])).bind(*call.args, **call.kwargs)

    def test_the_flag_defaults_to_a_real_operation(self, tools):
        import inspect

        t, svc = tools
        fn = t["centrifuge_home"]
        assert inspect.signature(fn).parameters["simulator"].default is False
        svc.reset_mock()
        fn()
        assert svc.home.call_args.kwargs["simulator"] is False

    def test_reads_do_not_pretend_to_have_a_dry_run(self, tools):
        import inspect

        t, _ = tools
        for name in ("centrifuge_status", "centrifuge_get_resources"):
            assert "simulator" not in inspect.signature(t[name]).parameters, name


class TestCentrifugeInputValidation:
    """M-CF-MCP-DRYRUN: dangerous parameters reached the executor unchecked.

    REST bounds these in centrifuge/models.py; MCP enforced nothing, so an agent
    could ask for velocity_percent=500 or bucket_number=99 and the request would
    create a task row and occupy the executor before the driver refused it.
    Bounds mirror REST exactly rather than inventing stricter ones.
    """

    @pytest.mark.parametrize("velocity", [-1, 101, 500])
    def test_spin_rejects_velocity_outside_0_100(self, tools, velocity):
        t, svc = tools
        with pytest.raises(ValueError):
            t["centrifuge_spin"](velocity_percent=velocity, time_seconds=60)
        assert not svc.spin.called

    @pytest.mark.parametrize("seconds", [0, -30])
    def test_spin_rejects_a_nonpositive_duration(self, tools, seconds):
        t, svc = tools
        with pytest.raises(ValueError):
            t["centrifuge_spin"](velocity_percent=50, time_seconds=seconds)
        assert not svc.spin.called

    @pytest.mark.parametrize("field", ["accel_percent", "decel_percent"])
    def test_spin_rejects_ramp_rates_outside_0_100(self, tools, field):
        t, svc = tools
        with pytest.raises(ValueError):
            t["centrifuge_spin"](velocity_percent=50, time_seconds=60, **{field: 250})
        assert not svc.spin.called

    def test_spin_cycle_is_bounded_the_same_way(self, tools):
        """spin_cycle takes the same parameters, so it needs the same guard."""
        t, svc = tools
        with pytest.raises(ValueError):
            t["centrifuge_spin_cycle"](velocity_percent=500, time_seconds=60)
        assert not svc.spin_cycle.called

    def test_a_valid_spin_still_reaches_the_service(self, tools):
        t, svc = tools
        svc.spin.return_value = _ok()
        t["centrifuge_spin"](velocity_percent=100, time_seconds=1)
        assert svc.spin.called

    @pytest.mark.parametrize(
        "tool", ["centrifuge_door_open", "centrifuge_load_plate", "centrifuge_unload_plate"]
    )
    @pytest.mark.parametrize("bucket", [0, 3, 99])
    def test_bucket_number_is_limited_to_the_two_that_exist(self, tools, tool, bucket):
        t, svc = tools
        with pytest.raises(ValueError):
            t[tool](bucket_number=bucket)

    @pytest.mark.parametrize("timeout", [0, -5, 301])
    def test_connect_rejects_out_of_range_timeout(self, tools, timeout):
        t, svc = tools
        with pytest.raises(ValueError):
            t["centrifuge_connect"](timeout_seconds=timeout)
        assert not svc.initialize.called
