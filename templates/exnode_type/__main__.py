"""
Entry Point for {EXNODE_NAME} Agent
> ExNodeFactory Template

Optional standalone entry point. It loads the environment and serves the core
API app (execution_node.api:app), which mounts this ExNode's router. Drivers
connect on demand through POST /{exnode_name}/connect, never at startup.

Most types do not need this file: ``uvicorn execution_node.api:app`` serves them.
Keep it when the vendor SDK must be called from the process main thread (COM,
ActiveX, Qt) and switch to OPTION B below.

USAGE:
    python -m execution_node.ex_node_types.{exnode_name}

TODO: Replace {EXNODE_NAME} and {exnode_name} with your device name
"""

from __future__ import annotations

import os
import struct
from pathlib import Path

import uvicorn


def _load_env_file(env_path: Path) -> int:
    """
    Load environment variables from a file (fallback if python-dotenv not available).

    Args:
        env_path: Path to .env file

    Returns:
        Number of variables loaded
    """
    if not env_path.exists():
        return 0

    loaded = 0
    try:
        with open(env_path, encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip()
                # Remove quotes
                if len(value) >= 2 and (
                    (value.startswith('"') and value.endswith('"'))
                    or (value.startswith("'") and value.endswith("'"))
                ):
                    value = value[1:-1]
                if key and key not in os.environ:
                    os.environ[key] = value
                    loaded += 1
    except Exception as e:
        print(f"Warning: Error reading {env_path}: {e}", flush=True)
    return loaded


def _load_env() -> None:
    """Load environment variables from .env file."""
    loaded = False

    # Try python-dotenv first
    try:
        from dotenv import load_dotenv

        project_root = Path(__file__).parent.parent
        env_file = project_root / ".env"
        if env_file.exists():
            load_dotenv(env_file)
            print(f"Loaded environment from: {env_file}", flush=True)
            loaded = True
    except Exception:
        loaded = False

    # Fallback to manual loading
    if not loaded:
        project_root = Path(__file__).parent.parent
        for env_path in [project_root / ".env", Path.cwd() / ".env"]:
            count = _load_env_file(env_path)
            if count > 0:
                print(f"Loaded {count} variables from: {env_path}", flush=True)
                break


def main() -> None:
    """
    Main entry point.

    Startup sequence:
    1. Load environment
    2. Report the Python bit width (some ActiveX controls are registered 32-bit only)
    3. OPTION A: run uvicorn on this thread. OPTION B: install the main-thread
       executor, run uvicorn on a background thread and give this thread to the
       executor loop.
    """
    _load_env()

    host = os.environ.get("EXNODE_API_HOST", "0.0.0.0")
    port = int(os.environ.get("EXNODE_API_PORT", "8881"))

    # Check Python architecture
    bits = struct.calcsize("P") * 8
    print(f"Python {bits}-bit: {__file__}", flush=True)

    # TODO: Uncomment this warning if your ActiveX control is registered 32-bit only
    # if bits != 32:
    #     print(
    #         f"WARNING: Running under {bits}-bit Python. "
    #         "ActiveX controls may require 32-bit Python.",
    #         flush=True,
    #     )

    # ==========================================================================
    # OPTION A: Standard run (no main-thread requirement)
    # ==========================================================================
    # ExNode routers (this one included) are auto-discovered and mounted by the
    # core FastAPI app (execution_node.api:app), which also creates and starts the
    # shared hardware executor in its lifespan handler. So the standalone entry
    # point simply runs that app. Do NOT build a second executor here, and do NOT
    # call a boot-time init: drivers connect on demand via
    # POST /{exnode_name}/connect, not at startup.
    cfg = uvicorn.Config(
        "execution_node.api:app",
        host=host,
        port=port,
        log_level="info",
    )
    server = uvicorn.Server(cfg)
    print(f"Starting API server on http://{host}:{port}", flush=True)
    server.run()

    # ==========================================================================
    # OPTION B: Main-thread executor (COM / ActiveX / Qt SDKs)
    # ==========================================================================
    # Use this instead of OPTION A when the SDK's calls must come from the process
    # main thread. The main thread runs the executor loop, so every unit operation
    # still runs on one thread, one at a time; HTTP is served from a background
    # thread. See MainThreadExecutor in core/executor.py and docs/ARCHITECTURE.md.
    # The node is then started with the USAGE command above, never with uvicorn,
    # and the real driver's initialize() should refuse, naming that command, when
    # threading.current_thread() is not threading.main_thread().
    #
    # import threading
    # from execution_node.core.executor import MainThreadExecutor, set_executor
    #
    # # Installed and marked running BEFORE uvicorn starts. api.lifespan calls
    # # start() on it, which on this class spawns no background thread.
    # executor = MainThreadExecutor()
    # set_executor(executor)
    # executor.start_on_main_thread()
    #
    # server = uvicorn.Server(
    #     uvicorn.Config("execution_node.api:app", host=host, port=port, log_level="info")
    # )
    # thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    # thread.start()
    # print(f"API on http://{host}:{port}; SDK calls on the main thread", flush=True)
    # try:
    #     # Blocks. A Qt stack instead calls executor.drain_queue() from its own
    #     # event loop on this thread.
    #     executor.run_forever()
    # finally:
    #     # Stop accepting requests first, so nothing new queues for an executor
    #     # that is shutting down.
    #     server.should_exit = True
    #     thread.join(timeout=10.0)
    #     executor.stop()


if __name__ == "__main__":
    main()
