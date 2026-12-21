"""
MCP adapter: no double-execute on a mid-operation TypeError
> ExNodeFactory

The generated ``execute_operation`` tool used to call the service function with
``timeout_s`` and, on *any* ``TypeError``, retry the call without it. A
``TypeError`` raised inside an operation (after it has already moved hardware)
was thus indistinguishable from a signature mismatch, so the retry ran the
operation a second time. The adapter now decides from the signature whether to
pass ``timeout_s`` and calls the function exactly once.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from execution_node.adapters.mcp.base import (
    _accepts_timeout_s,
    _register_unit_op_tool,
)


class _FakeMCP:
    """Captures the function registered via ``@mcp.tool(...)``.

    Accepts ``description`` because the real decorator is given one: the tool
    text has to reach FastMCP at decoration time, since it snapshots there.
    """

    def __init__(self) -> None:
        self.registered: dict[str, object] = {}
        self.descriptions: dict[str, str | None] = {}

    def tool(self, name: str, description: str | None = None):
        def _decorator(fn):
            self.registered[name] = fn
            self.descriptions[name] = description
            return fn

        return _decorator


def _register(op_name: str, fn) -> object:
    mcp = _FakeMCP()
    _register_unit_op_tool(mcp, "widget", op_name, SimpleNamespace(**{op_name: fn}))
    return mcp.registered[f"widget_{op_name}"]


class TestAcceptsTimeoutS:
    def test_explicit_param(self):
        def fn(timeout_s: int = 1):
            return timeout_s

        assert _accepts_timeout_s(fn) is True

    def test_var_keyword(self):
        def fn(**kw):
            return kw

        assert _accepts_timeout_s(fn) is True

    def test_absent(self):
        def fn(speed: int = 0):
            return speed

        assert _accepts_timeout_s(fn) is False

    def test_none(self):
        assert _accepts_timeout_s(None) is False


class TestExecuteOperation:
    def test_mid_op_typeerror_runs_exactly_once(self):
        # A TypeError raised *inside* the op must NOT trigger a retry — that
        # would re-run an operation that already moved hardware.
        calls: list[tuple[int, int]] = []

        def spin(timeout_s: int = 60, speed: int = 0):
            calls.append((timeout_s, speed))
            msg = "boom inside the operation"
            raise TypeError(msg)

        execute = _register("spin", spin)
        result = execute(timeout_seconds=5, speed=100)

        assert calls == [(5, 100)]  # called once, not twice
        assert result["success"] is False
        assert "boom inside the operation" in result["error"]

    def test_timeout_forwarded_when_accepted(self):
        seen: dict[str, int] = {}

        def spin(timeout_s: int = 60, speed: int = 0):
            seen["timeout_s"] = timeout_s
            seen["speed"] = speed
            return {"success": True}

        execute = _register("spin", spin)
        assert execute(timeout_seconds=42, speed=7)["success"] is True
        assert seen == {"timeout_s": 42, "speed": 7}

    def test_timeout_omitted_when_not_accepted(self):
        # Service fn without timeout_s is called without it — no signature-probe
        # TypeError, so it runs exactly once and succeeds.
        calls: list[bool] = []

        def home(simulator: bool = False):
            calls.append(simulator)
            return {"success": True, "message": "home"}

        execute = _register("home", home)
        assert execute(timeout_seconds=9, simulator=True)["success"] is True
        assert calls == [True]

    def test_missing_service_fn_reports_not_implemented(self):
        mcp = _FakeMCP()
        _register_unit_op_tool(mcp, "widget", "spin", SimpleNamespace())
        execute = mcp.registered["widget_spin"]
        result = execute(timeout_seconds=5)
        assert result["success"] is False
        assert "not implemented" in result["message"]


# ---------------------------------------------------------------------------
# The factory must actually build (H-MCP-FACTORY / M-MCP-TOOL-DESC)
#
# Every test above uses _FakeMCP, which is why nobody noticed that
# create_exnode_mcp_server() could not be constructed at all: FastMCP rejects a
# function whose visible signature has **kwargs. These exercise the real FastMCP,
# so a regression fails here rather than at import time in production.
# ---------------------------------------------------------------------------


class TestRealFastMCPRegistration:
    @staticmethod
    def _server():
        pytest.importorskip("fastmcp")
        from execution_node.adapters.mcp.base import ExNodeMCPConfig, create_exnode_mcp_server

        return create_exnode_mcp_server(ExNodeMCPConfig(name="test-server"))

    def test_the_server_can_be_constructed(self):
        """It could not be. `**kwargs` made every unit-op tool unregisterable."""
        assert self._server() is not None

    def test_no_generated_tool_ships_without_a_description(self):
        """The description is what an LLM reads to decide whether to call a tool.
        Assigning __doc__ after @mcp.tool is too late -- FastMCP snapshots it."""
        import asyncio

        tools = asyncio.run(self._server().list_tools())
        assert tools, "no tools registered"
        missing = [t.name for t in tools if not t.description]
        assert not missing, f"tools with no description: {missing[:5]}"

    def test_the_description_is_the_operations_own_text(self):
        """Non-empty is not enough. Drop `description=` and FastMCP falls back to
        the function's docstring -- which is an implementation note about **kwargs,
        not what the operation does. The model would read the wrong thing."""
        import asyncio

        tools = {t.name: t for t in asyncio.run(self._server().list_tools())}
        spin = tools.get("centrifuge_spin")
        if spin is None:
            pytest.skip("centrifuge ExNode not discoverable in this environment")
        desc = spin.description or ""
        assert "rotor spin" in desc, f"not the declared operation description: {desc[:80]!r}"
        assert "kwargs" not in desc, "leaked the implementation docstring to the model"

    def test_unit_op_tools_expose_their_real_parameters(self):
        """The registry publishes each operation's parameter schema, so the tool
        should name them rather than take an opaque bag."""
        import asyncio

        tools = {t.name: t for t in asyncio.run(self._server().list_tools())}
        spin = tools.get("centrifuge_spin")
        if spin is None:
            pytest.skip("centrifuge ExNode not discoverable in this environment")
        props = spin.parameters.get("properties") or {}
        assert "velocity_percent" in props, f"expected real params, got {list(props)}"
        assert "timeout_seconds" in props
        assert set(spin.parameters.get("required") or []) >= {"velocity_percent", "time_seconds"}

    def test_core_tools_are_not_shadowed_by_same_named_unit_ops(self):
        """`disconnect` is both a core tool and a declared unit operation.

        Counting names cannot detect this -- FastMCP dedupes internally, logging
        "Component already exists" and keeping whichever registered last. So check
        *which one survived* by its description: the core tool's text, not the
        generated unit-op text.
        """
        import asyncio

        tools = {t.name: t for t in asyncio.run(self._server().list_tools())}
        disc = tools.get("centrifuge_disconnect")
        if disc is None:
            pytest.skip("centrifuge ExNode not discoverable in this environment")
        desc = disc.description or ""
        assert (
            "Safely releases all hardware connections" in desc
        ), f"the unit-op tool overwrote the core disconnect tool: {desc[:80]!r}"
        assert "must be connected and READY" not in desc


class TestRecoveryToolsAreExposed:
    """L9: an MCP client that can stop a device must be able to recover it.

    ``stop`` latches E_STOP and tears down the driver session, and nothing clears
    that latch on its own. Without ``release_e_stop`` an MCP client could halt a
    device and then had no way back -- recovery meant a REST call or the UI.
    """

    @pytest.mark.parametrize(
        ("exnode", "module"),
        [
            ("centrifuge", "execution_node.ex_node_types.centrifuge.adapters.mcp"),
            ("incubator", "execution_node.ex_node_types.incubator.adapters.mcp"),
        ],
    )
    def test_stop_has_a_matching_release(self, exnode, module):
        import asyncio

        pytest.importorskip("fastmcp")
        mod = __import__(module, fromlist=["x"])
        factory = next(
            getattr(mod, a)
            for a in dir(mod)
            if a.startswith("create_") and a.endswith("mcp_server")
        )
        names = {t.name for t in asyncio.run(factory().list_tools())}
        assert f"{exnode}_release_e_stop" in names, (
            f"{exnode} exposes a stop tool with no way to clear the latch: "
            f"{sorted(n for n in names if 'stop' in n)}"
        )
