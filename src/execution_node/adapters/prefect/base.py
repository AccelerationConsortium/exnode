"""
ExNode HTTP API Client
> execution_node.adapters.prefect.base

Thin synchronous HTTP client used by Prefect tasks to call the ExNode REST API.

- Uses httpx (sync) so it works natively inside Prefect @task functions.
- Raises ExNodeAPIError on non-2xx responses so Prefect marks the task failed.
- No retries, no batching, no fallback logic (adapter contract).
"""

from __future__ import annotations

import logging
import os
from typing import Any

_log = logging.getLogger(__name__)

try:
    import httpx

    HTTPX_AVAILABLE = True
except ImportError:
    HTTPX_AVAILABLE = False


class ExNodeAPIError(RuntimeError):
    """Raised when the ExNode REST API returns a non-2xx response."""

    def __init__(self, operation: str, status_code: int, detail: str) -> None:
        self.operation = operation
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"{operation} failed [{status_code}]: {detail}")


class ExNodeAPIClient:
    """
    Synchronous HTTP client for the ExNode REST API.

    Instantiate once per flow run and pass to task functions.

    Args:
        base_url: Root URL of the ExNode API, e.g. ``http://host.docker.internal:8881``
        timeout: Request timeout in seconds (default 120 s for long operations).
    """

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 120.0,
    ) -> None:
        if not HTTPX_AVAILABLE:
            raise ImportError(
                "httpx is required for the Prefect adapter. " "Install with: pip install httpx"
            )
        self.base_url = (base_url or os.getenv("EXNODE_API_URL", "http://localhost:8881")).rstrip(
            "/"
        )
        self.timeout = timeout

    # ------------------------------------------------------------------
    # Low-level helpers
    # ------------------------------------------------------------------

    def get(self, path: str) -> dict[str, Any]:
        """GET request. Returns parsed JSON. Raises ExNodeAPIError on error."""
        url = f"{self.base_url}/{path.lstrip('/')}"
        _log.debug("GET %s", url)
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url)
        return self._check(path, resp)

    def post(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """
        POST request. Returns parsed JSON. Raises ExNodeAPIError on error.

        ``body`` defaults to ``{}`` — the ExNode REST API requires a JSON body
        even for operations with no parameters (BaseUnitOpRequest contract).
        """
        url = f"{self.base_url}/{path.lstrip('/')}"
        payload = body if body is not None else {}
        _log.debug("POST %s  body=%s", url, payload)
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, json=payload)
        return self._check(path, resp)

    @staticmethod
    def _check(path: str, resp: Any) -> dict[str, Any]:
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except Exception:
                detail = resp.text
            raise ExNodeAPIError(path, resp.status_code, str(detail))
        try:
            return resp.json()
        except Exception:
            return {"success": True, "raw": resp.text}

    # ------------------------------------------------------------------
    # Convenience: health check
    # ------------------------------------------------------------------

    def is_ready(self) -> bool:
        """Return True if the ExNode API is reachable and healthy."""
        try:
            self.get("/ready")
            return True  # any 2xx means the API is up
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Device discovery helpers (for Prefect tags)
    # ------------------------------------------------------------------

    def get_device_info(self) -> dict[str, Any]:
        """
        Fetch device identity from the ExNode API.

        Calls GET /db/discovery (device_id, pc_id) and GET /db/devices (name, type).

        Returns dict with keys: device_id, device_name, device_type, location.
        Returns empty dict if DB is unavailable or no device is discovered.
        """
        info: dict[str, Any] = {}
        try:
            disc = self.get("/db/discovery")
            info["device_id"] = disc.get("device_id")
        except Exception as exc:
            _log.debug("get_device_info: /db/discovery failed: %s", exc)
            return info

        try:
            devs = self.get("/db/devices")
            devices = devs.get("devices", [])
            if devices:
                first = devices[0]
                info["device_name"] = first.get("name", "")
                info["device_type"] = first.get("device_type", "")
                info["location"] = first.get("location", "")
        except Exception as exc:
            _log.debug("get_device_info: /db/devices failed: %s", exc)

        return info

    def get_device_tags(self) -> list:
        """
        Return Prefect-ready tags derived from the connected device.

        Example: ["device-12", "centrifuge-1", "MyCentrifuge", "Lab Room 101"]

        Use with the Prefect tags() context manager in flows:
            with tags(*client.get_device_tags()):
                my_task(client)
        """
        info = self.get_device_info()
        result = []
        if info.get("device_id") is not None:
            result.append(f"device-{info['device_id']}")
        if info.get("device_name"):
            result.append(info["device_name"])  # e.g. "centrifuge-1"
        if info.get("device_type"):
            result.append(info["device_type"])  # e.g. "MyCentrifuge"
        if info.get("location"):
            result.append(info["location"])  # e.g. "Lab Room 101"
        return result
