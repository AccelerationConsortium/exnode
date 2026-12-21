"""
Shared pytest configuration.
> ExNodeFactory

Isolate the test session from a developer's local ``.env``. Importing
``execution_node.api`` runs ``load_dotenv(override=True)`` at import time, which
injects values such as ``PREFECT_API_URL`` into ``os.environ`` for the rest of
the process. The Prefect adapter tests are written to run tasks as plain Python
functions with no server; a leaked ``PREFECT_API_URL`` makes Prefect try to
reach that (typically Docker-only) host and fail. Neutralize the Prefect
connection vars for every test so the suite is order-independent and matches CI
(which has no ``.env``).
"""

from __future__ import annotations

import pytest

_PREFECT_CONNECTION_VARS = (
    "PREFECT_API_URL",
    "PREFECT_API_KEY",
    "PREFECT_API_AUTH_STRING",
)


@pytest.fixture(autouse=True)
def _isolate_prefect_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure no ambient Prefect server config leaks into a test."""
    for var in _PREFECT_CONNECTION_VARS:
        monkeypatch.delenv(var, raising=False)


_PREFECT_ADAPTERS = (
    "execution_node.ex_node_types.centrifuge.adapters.prefect",
    "execution_node.ex_node_types.incubator.adapters.prefect",
)


@pytest.fixture(autouse=True)
def _prefect_run_logger_outside_a_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let adapter task bodies log when called outside a flow run.

    The Prefect adapter tests invoke a task's undecorated function (``task.fn``)
    to check the translation it performs -- which endpoint, which payload -- with
    no server and no orchestration involved. The bodies call
    ``prefect.get_run_logger()``, which raises MissingContextError when there is
    no active run, so a plain logger is substituted for the duration of a test.

    Prefect 3.4 tolerated calling a decorated task directly; 3.6+ does not, and
    routes it through the API instead (every one of these tests failed with
    httpcore.ConnectError under 3.7). Stubbing the logger is test scaffolding
    only: no adapter code changes, and the assertions still exercise the real
    function body.
    """
    import importlib
    import logging

    stub = logging.getLogger("prefect.test")
    for module_path in _PREFECT_ADAPTERS:
        try:
            module = importlib.import_module(module_path)
        except ImportError:  # pragma: no cover - adapter extra not installed
            continue
        if hasattr(module, "get_run_logger"):
            monkeypatch.setattr(module, "get_run_logger", lambda *_a, **_k: stub)
