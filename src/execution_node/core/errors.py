"""Shared execution-error classification.

The distinction that matters to a caller is **who was wrong**, not what threw:

* :class:`OperationRejected` — the *request* was inadmissible. The device was
  never asked to do anything and is still healthy: a precondition failed, a
  resource was held, the driver does not advertise the operation, or nothing is
  connected yet. This is the paper's "rejected before execution" outcome
  (§3.3), and it is recoverable by sending a different request.
* Anything else — the operation started and something went wrong. That is a
  fault, and the device's status should reflect it.

Collapsing the two is what produces a status split-brain: a caller mistake
latches ``devices.status`` to ``error`` while the driver is still READY and
``/status`` says so, and nothing clears the row until the next successful
operation (tracker M-CF3).

Subclasses ``RuntimeError`` deliberately. Every precondition in the ExNode Types
already raises ``RuntimeError``/``ValueError``, and adapters and tests catch
those; inheriting keeps every existing ``except RuntimeError`` and
``pytest.raises(RuntimeError)`` working while letting new code be precise.

Adapters need no change to keep working: the ExNode Type adapters report failures
as ``{"success": False, "message": ...}`` payloads and already catch
``RuntimeError``. If an adapter ever grows real status codes, this is the class to
map to a *client* error (400/409) rather than a 500 — the caller can fix the
request, and retrying it unchanged cannot help.
"""

from __future__ import annotations


class OperationRejected(RuntimeError):
    """The request was refused before the hardware was touched.

    Raise this when the ExNode declines to act and the device is unaffected.
    Do NOT raise it once a physical operation has begun — a failure part-way
    through is a fault, and the status must show it.
    """


__all__ = ["OperationRejected"]
