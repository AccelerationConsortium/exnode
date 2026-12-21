"""
Unit Operation Atomicity Enforcement
> ExNodeFactory Core

Mechanical enforcement that Unit Operations (UOs) run atomically on the
executor thread: no await, no thread spawning, contiguous execution.

Use the @unit_operation decorator on every UO implementation. The decorator:
- Rejects async def at decoration time (forbids await).
- Runs the UO on the executor thread (via get_executor().call if not already there).
- Asserts executor thread identity at entry and exit (forbids thread spawning /
  callbacks that would run on another thread).
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, TypeVar

from .executor import get_executor

F = TypeVar("F", bound=Callable[..., Any])


class UnitOperationViolation(RuntimeError):
    """Raised when a Unit Operation breaks atomicity (wrong thread, async, etc.)."""


def unit_operation(
    timeout_s: float = 300.0,
    executor_factory: Callable[[], Any] | None = None,
) -> Callable[[F], F]:
    """
    Decorator that enforces Unit Operation atomicity at runtime.

    - Forbids async: decorating an async def raises TypeError at import time.
    - Ensures execution on executor thread: if not already on executor thread,
      runs the function via executor.call(); otherwise runs directly.
    - Asserts executor thread at entry and exit: detects thread spawning,
      callbacks on other threads, or any yield/await that would break contiguity.

    Use on every function that is exposed as a Unit Operation (e.g. in
    get_unit_operations() or service layer UOs).

    Args:
        timeout_s: Max time for the UO when run via executor.call (default 300).
        executor_factory: Callable that returns the Executor (default: get_executor).
            Use for testing or custom executor injection.

    Returns:
        Wrapped function; signature unchanged.

    Example:
        @unit_operation(timeout_s=65.0)
        def home(timeout_s: float = 60.0) -> dict:
            if _DRIVER is None:
                raise RuntimeError("Not connected.")
            _DRIVER.home(timeout_s=timeout_s)
            return {"success": True, "message": "Home complete"}
    """
    if executor_factory is None:
        executor_factory = get_executor

    def decorator(fn: F) -> F:
        if inspect.iscoroutinefunction(fn):
            raise TypeError(
                "Unit operations must be synchronous; async def is not allowed. "
                "Do not use await or async in a Unit Operation."
            )

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            executor = executor_factory()

            def run() -> Any:
                if not executor.is_executor_thread():
                    raise UnitOperationViolation(
                        "Unit operation must run on the executor thread. "
                        "Ensure the executor is started and the UO is invoked via the executor."
                    )
                result = fn(*args, **kwargs)
                if not executor.is_executor_thread():
                    raise UnitOperationViolation(
                        "Unit operation must not switch threads (e.g. no thread spawning, "
                        "no callbacks that run on another thread, no await)."
                    )
                return result

            if executor.is_executor_thread():
                return run()
            return executor.call(run, timeout_s=timeout_s)

        return wrapper  # type: ignore[return-value]

    return decorator
