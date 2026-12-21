"""
ExNodeFactory Prefect Adapter
> execution_node.adapters.prefect

HTTP-based Prefect adapter that calls the ExNode REST API from a separate
Docker container. The adapter never imports the service layer directly —
all operations go through HTTP so the Prefect worker can run anywhere on
the network (Linux container, cloud, CI) while the hardware API stays on
the Windows host.

Architecture:
    Prefect Flow (Docker)
        ↓  HTTP POST /centrifuge/...
    ExNode REST API (Windows host:8881)
        ↓  service layer
    Hardware (via the driver)

Usage:
    from execution_node.adapters.prefect import ExNodeAPIClient

    client = ExNodeAPIClient(base_url="http://host.docker.internal:8881")
    result = client.post("centrifuge/connect", {"profile": "default"})
"""

from .base import ExNodeAPIClient, ExNodeAPIError

__all__ = ["ExNodeAPIClient", "ExNodeAPIError"]
