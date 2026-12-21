"""
No-silent-mock-fallback on connect (C10)
> ExNodeFactory

A failed real-driver connection must fail loudly (success=False) instead of
silently substituting a mock and reporting success — otherwise an orchestrator
believes a physical action (plate move, spin) happened when it never did.

So ``fallback_to_mock`` defaults to False on connect; a
mock is used only when requested explicitly (driver="mock"/simulator=True) or
opted into with fallback_to_mock=True.
"""

import inspect

import pytest


class TestCentrifugeFallback:
    def test_default_is_no_fallback(self):
        from execution_node.ex_node_types.centrifuge import service

        assert inspect.signature(service.initialize).parameters["fallback_to_mock"].default is False

    @pytest.fixture
    def env(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        from execution_node.core import database
        from execution_node.core.executor import Executor, set_executor
        from execution_node.ex_node_types.centrifuge import service

        database.set_database_manager(None)
        executor = Executor()
        executor.start()
        set_executor(executor)
        try:
            yield service
        finally:
            executor.stop()
            set_executor(None)
            service._DRIVER = None
            service._CURRENT_DRIVER_TYPE = None

    class _FakeDriver:
        def initialize(self, profile, timeout_s=None):
            return None

        def get_status(self):
            return {"state": 2, "state_text": "READY"}

    def test_no_fallback_fails_and_never_builds_mock(self, env, monkeypatch):
        service = env
        tried = []

        def fake_gocd(driver_type, timeout_s=None):
            tried.append(driver_type)
            if driver_type != "mock":
                raise ConnectionError("no hardware")
            return TestCentrifugeFallback._FakeDriver()

        monkeypatch.setattr(service, "get_or_create_driver", fake_gocd)

        result = service.initialize(driver="my_driver", fallback_to_mock=False)

        assert result["success"] is False
        assert tried == ["my_driver"], "mock must NOT be constructed when fallback is off"

    def test_explicit_fallback_connects_mock_flagged(self, env, monkeypatch):
        service = env
        tried = []

        def fake_gocd(driver_type, timeout_s=None):
            tried.append(driver_type)
            if driver_type != "mock":
                raise ConnectionError("no hardware")
            return TestCentrifugeFallback._FakeDriver()

        monkeypatch.setattr(service, "get_or_create_driver", fake_gocd)

        result = service.initialize(driver="my_driver", fallback_to_mock=True)

        assert result["success"] is True
        assert result.get("fallback") is True
        assert result.get("original_driver") == "my_driver"
        assert tried == ["my_driver", "mock"]


class TestConnectResponseExposesDriver:
    """C10: the connected driver (and whether a mock stood in) must survive the
    REST layer so a caller can tell it did not get the real hardware."""

    def test_to_command_response_carries_driver_and_fallback(self):
        from execution_node.ex_node_types.centrifuge.adapters.rest import _to_command_response

        resp = _to_command_response(
            "connect",
            {
                "success": True,
                "message": "ok",
                "driver": "mock",
                "fallback": True,
                "original_driver": "my_driver",
            },
        )
        assert resp.driver == "mock"
        assert resp.fallback is True

    def test_centrifuge_to_command_response_carries_driver(self):
        from execution_node.ex_node_types.centrifuge.adapters.rest import _to_command_response

        resp = _to_command_response("connect", {"success": True, "driver": "my_driver"})
        assert resp.driver == "my_driver"
        assert not resp.fallback  # None/False for a real (non-fallback) connect

    def test_connect_route_exposes_fallback_in_json(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from execution_node.ex_node_types.centrifuge.adapters import rest

        # Simulate a real-driver connect that silently fell back to mock.
        monkeypatch.setattr(
            rest.service,
            "initialize",
            lambda **kw: {
                "success": True,
                "message": "mock stood in",
                "driver": "mock",
                "fallback": True,
            },
        )
        app = FastAPI()
        app.include_router(rest.router)
        client = TestClient(app)

        r = client.post("/connect", json={"driver": "my_driver"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["driver"] == "mock"
        assert body["fallback"] is True
