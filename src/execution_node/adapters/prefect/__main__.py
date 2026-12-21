"""
ExNodeFactory Prefect Worker Entry Point
> python -m execution_node.adapters.prefect

Starts a Prefect worker that polls a work pool and executes ExNode flows.

Environment variables:
    PREFECT_API_URL       Prefect server URL (default: http://prefect-server:4200/api)
    PREFECT_WORK_POOL     Work pool name (default: exnode-pool)
    EXNODE_API_URL        ExNode REST API URL (default: http://host.docker.internal:8881)

Usage:
    python -m execution_node.adapters.prefect       # start worker (Docker)
    docker-compose up prefect_worker
"""

import logging
import os
import subprocess
import sys

from execution_node.adapters.prefect import ExNodeAPIClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
_log = logging.getLogger(__name__)


def main() -> None:
    work_pool = os.getenv("PREFECT_WORK_POOL", "exnode-pool")
    api_url = os.getenv("PREFECT_API_URL", "http://prefect-server:4200/api")
    exnode_url = os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881")

    _log.info("ExNodeFactory Prefect Worker starting")
    _log.info("  Prefect API : %s", api_url)
    _log.info("  Work pool   : %s", work_pool)
    _log.info("  ExNode API  : %s", exnode_url)

    try:
        client = ExNodeAPIClient(base_url=exnode_url)
        if client.is_ready():
            _log.info("ExNode API is reachable at %s", exnode_url)
        else:
            _log.warning(
                "ExNode API not ready at %s — worker will start anyway",
                exnode_url,
            )
    except Exception as exc:
        _log.warning("Could not check ExNode API health: %s", exc)

    cmd = [
        sys.executable,
        "-m",
        "prefect",
        "worker",
        "start",
        "--pool",
        work_pool,
        "--type",
        "process",
    ]
    _log.info("Running: %s", " ".join(cmd))
    try:
        subprocess.run(cmd, check=True)
    except KeyboardInterrupt:
        _log.info("Worker stopped")
    except subprocess.CalledProcessError as exc:
        _log.error("Worker exited with code %d", exc.returncode)
        sys.exit(exc.returncode)


if __name__ == "__main__":
    main()
