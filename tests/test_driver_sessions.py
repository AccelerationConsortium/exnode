"""Tests for driver session device resolution."""

from __future__ import annotations

import textwrap
from unittest.mock import MagicMock, patch

import pytest

from execution_node.core import driver_sessions


def _service(initialized: bool, session_device_id=None):
    """A stand-in service module exposing only the public ready-status contract."""
    mod = MagicMock()
    ready = {"driver_initialized": initialized}
    if session_device_id is not None:
        ready["session_device_id"] = session_device_id
    mod.get_ready_status.return_value = ready
    return mod


def _patch_types(monkeypatch, mapping):
    """Present ``mapping`` (type name -> service module) as the discovered types."""
    monkeypatch.setattr(driver_sessions, "_exnode_service_modules", lambda: list(mapping.items()))


def test_driver_connected_device_ids_collects_unique_sessions(monkeypatch):
    _patch_types(
        monkeypatch,
        {
            "centrifuge": _service(True, 10),
            "incubator": _service(False),
            "my_exnode": _service(True, 20),
        },
    )

    assert driver_sessions.driver_connected_device_ids() == [10, 20]


def test_the_same_device_reported_twice_is_listed_once(monkeypatch):
    _patch_types(monkeypatch, {"centrifuge": _service(True, 7), "my_exnode": _service(True, 7)})

    assert driver_sessions.driver_connected_device_ids() == [7]


def test_a_live_driver_with_no_session_device_id_is_skipped_and_warned(monkeypatch, caplog):
    """M-CORE1: this used to be papered over by reading mod._RESOURCE_MANAGER._device_id.

    Reaching through another package's private global was both an abstraction leak
    and an unsynchronized read of a value the executor thread reassigns. Every
    shipped service reports session_device_id, so the right behaviour when one does
    not is to say so, not to guess.
    """
    _patch_types(monkeypatch, {"my_exnode": _service(True)})

    with caplog.at_level("WARNING"):
        assert driver_sessions.driver_connected_device_ids() == []

    assert "session_device_id" in caplog.text
    assert "my_exnode" in caplog.text


def test_private_resource_manager_globals_are_not_consulted(monkeypatch):
    """A service exposing ONLY the private globals must not be mined for them."""
    mod = _service(True)
    mod._RESOURCE_MANAGER = MagicMock(_device_id=42)
    mod.get_resource_manager.return_value = MagicMock(_device_id=42)
    _patch_types(monkeypatch, {"my_exnode": mod})

    assert (
        driver_sessions.driver_connected_device_ids() == []
    ), "device_id was recovered by reaching into a private attribute"


def test_discovery_covers_every_registered_exnode_type():
    """The module list was hardcoded, so a new ExNode Type was invisible here."""
    from execution_node.ex_node_types import registry

    discovered = [name for name, _mod in driver_sessions._exnode_service_modules()]

    assert discovered == sorted(discovered), "order must be stable"
    for name in registry.list_names():
        assert name in discovered, f"ExNode Type {name} is not scanned for driver sessions"


def test_a_service_that_raises_does_not_hide_the_others(monkeypatch):
    exploding = MagicMock()
    exploding.get_ready_status.side_effect = RuntimeError("service exploded")
    _patch_types(monkeypatch, {"aaa_broken": exploding, "my_exnode": _service(True, 3)})

    assert driver_sessions.driver_connected_device_ids() == [3]


def test_resolve_listing_device_filter_auto_all_when_no_driver():
    with patch.object(driver_sessions, "driver_connected_device_ids", return_value=[]):
        ids, label = driver_sessions.resolve_listing_device_filter(
            "auto",
            pc_connected_device_ids=lambda: [99],
        )
    assert ids is None
    assert label == "all"


def test_resolve_listing_device_filter_explicit_device_overrides_auto_connected():
    with patch.object(
        driver_sessions,
        "driver_connected_device_ids",
        return_value=[5],
    ):
        ids, label = driver_sessions.resolve_listing_device_filter(
            "auto",
            pc_connected_device_ids=lambda: [99],
            explicit_device_id=4,
        )
    assert ids == [4]
    assert label == "device_explicit"


def test_resolve_listing_device_filter_auto_connected_when_driver_active():
    with patch.object(
        driver_sessions,
        "driver_connected_device_ids",
        return_value=[5],
    ):
        ids, label = driver_sessions.resolve_listing_device_filter(
            "auto",
            pc_connected_device_ids=lambda: [99],
        )
    assert ids == [5]
    assert label == "driver_connected"


class TestReadyStatusReadsTheGlobalOnce:
    """M-CORE1: keep get_ready_status binding _RESOURCE_MANAGER to a local.

    The expression this replaced read the global twice -- once to test for None,
    once to dereference:

        session_device_id = _RESOURCE_MANAGER._device_id if _RESOURCE_MANAGER is not None else None

    Under the GIL that is not actually reachable: the two reads compile to
    adjacent LOAD_GLOBALs with no eval-breaker between them, and a probe at 2M
    iterations with a 1 ns switch interval never triggered it. So there is no
    behaviour to assert -- which is exactly why this is a source check rather
    than a behavioural one, and why the change is documented as correctness
    rather than a bug fix.

    It is still worth pinning. release_e_stop and disconnect assign that global
    from another thread, a free-threaded build (PEP 703) removes the guarantee
    that makes the double read safe, and the one-read form is the kind of thing a
    later "simplification" would quietly undo. Nothing else in the suite would
    notice.
    """

    SERVICES = ("centrifuge", "incubator")

    @pytest.mark.parametrize("exnode_type", SERVICES)
    def test_the_global_is_loaded_at_most_once(self, exnode_type):
        import ast
        import importlib
        import inspect

        module = importlib.import_module(f"execution_node.ex_node_types.{exnode_type}.service")
        source = inspect.getsource(module.get_ready_status)
        tree = ast.parse(textwrap.dedent(source))

        loads = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Name)
            and node.id == "_RESOURCE_MANAGER"
            and isinstance(node.ctx, ast.Load)
        ]

        assert len(loads) <= 1, (
            f"{exnode_type}.get_ready_status reads the _RESOURCE_MANAGER global "
            f"{len(loads)} times. Bind it to a local first -- another thread "
            "assigns it, and a re-read can see a different value than the check did."
        )

    @pytest.mark.parametrize("exnode_type", SERVICES)
    def test_it_reports_the_public_device_id(self, exnode_type):
        """And reads the public property, not the private attribute it used to."""
        import importlib
        import inspect

        module = importlib.import_module(f"execution_node.ex_node_types.{exnode_type}.service")
        source = inspect.getsource(module.get_ready_status)

        assert "._device_id" not in source, (
            f"{exnode_type}.get_ready_status reaches for the private _device_id; "
            "the resource managers expose a public device_id property."
        )
