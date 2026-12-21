# Protocol Adapters
> ExNodeFactory Documentation

This document defines the adapter architecture for Execution Nodes.
All implementations MUST conform to this contract.

---

## Core Principle

> **Adapters translate. They never execute.**

Adapters expose Unit Operations without changing semantics.
Adapters MUST NOT access hardware directly.

For a deterministic agent-only build process (no manual coding), use:
`docs/AGENT_ZERO_CODE_EXNODE.md`.

---

## Supported Adapters (Outbound)

| Adapter | Use Case | Package |
|---------|----------|---------|
| **REST API** | Web UIs, HTTP integrations | `execution_node.adapters.rest` |
| **MCP** | AI agent tool integration | `execution_node.adapters.mcp` |
| **SiLA 2** *(planned)* | SiLA-compliant lab systems | Not implemented — no `execution_node.adapters.sila2` package yet |
| **Prefect** | Workflow orchestration | `execution_node.adapters.prefect` |

---

## Adapter Responsibilities

- [ ] Translate external requests into UO invocations
- [ ] Assign priority (P1 manual, P2 automated)
- [ ] Never touch hardware directly
- [ ] Never alter execution semantics
- [ ] Remain stateless with respect to execution

---

## Adapter Contract (Lint-Level Enforcement)

Adapters are **pure translators**. Nothing else. Enforcement is both by convention and by the adapter linter (`scripts/lint_adapters.py`).

### What Adapters MAY Do

| Action | Description |
|--------|-------------|
| **Validate input** | Parse and validate request payloads (e.g. Pydantic). Reject invalid input with 4xx / error response. |
| **Enqueue a UO** | Invoke exactly one Unit Operation (via service or executor). No retries, no fallbacks. |
| **Return task ID / cached state** | Return the result of the UO call, or a task ID if the system is async; return cached/read-only state for status. |

### What Adapters MUST NOT Do

| Forbidden | Why |
|-----------|-----|
| **Retries** | Breaks priority semantics; can cause double execution; bypasses Task Manager. |
| **Batching** | Semantic transformation; changes execution model. |
| **Semantic transformation** | Adapters translate 1:1; they do not combine, split, or reinterpret UOs. |
| **Loops over execution** | No `for`/`while` that retry or re-invoke the UO. |
| **Branching on execution outcome** | No "if failed then retry" or "if timeout then fallback". Return the result; do not interpret success/failure to trigger more work. |
| **Custom timeout handling** | Timeout is a parameter passed to the UO; adapters must not implement their own timeout/retry logic. |
| **Fallback logic** | No alternative code paths based on execution result. |

### Failure Scenario (What We Prevent)

A "helpful" developer adds retries in the REST adapter or timeout/fallback logic. That silently:

- Breaks priority semantics (P0 vs P1 can be reordered by retries)
- Bypasses Task Manager (retries are invisible to the manager)
- Creates double execution (same UO runs twice)

**Rule:** Adapters validate → invoke exactly one UO → return. No loops, no retries, no branching on execution outcome.

### Running the Adapter Linter

```bash
python scripts/lint_adapters.py
```

The linter scans all adapter code under `src/execution_node/adapters/` and `src/execution_node/ex_node_types/*/adapters/` and flags forbidden patterns (retries, batching, execution loops, etc.). Fix any reported violations before merging.

---

## MCP Integration (AI Agent Tools)

MCP (Model Context Protocol) enables AI assistants like Claude to discover
and invoke ExNode operations as tools.

### Architecture

```
    AI Agent (Claude, etc.)
            │
       (MCP Protocol)
            │
            ▼
    ┌──────────────────┐
    │   MCP Server     │
    │  (FastMCP)       │
    └────────┬─────────┘
             │
    ┌────────▼─────────┐
    │  ExNode Service  │
    │  (Executor)      │
    └────────┬─────────┘
             │
    ┌────────▼─────────┐
    │    Hardware      │
    └──────────────────┘
```

### MCP Tools (Auto-Generated)

For each ExNode Type, these tools are created:

| Tool | Description | Priority |
|------|-------------|----------|
| `{exnode}_status` | Get current state | P3 (read-only) |
| `{exnode}_connect` | Connect to hardware | P1 (manual) |
| `{exnode}_disconnect` | Disconnect from hardware | P1 (manual) |
| `{exnode}_stop` | Emergency stop | P0 (emergency) |
| `{exnode}_{unit_op}` | Execute unit operation | P1 (manual) |

An ExNode Type that exposes a stop tool MUST also expose a way to clear the
latch — `{exnode}_release_e_stop` on the hand-written adapters. `stop` latches
E_STOP and tears down the driver session, and nothing clears that on its own, so
without it an agent can halt a device and has no route back through MCP.

`disconnect` and `stop` are usually also declared as unit operations. The core
tool above wins; the generated unit-op tool for the same name is skipped, since
registering both leaves FastMCP silently keeping whichever came last.

Generated unit-op tools take the operation's **real parameters**, derived from the
schema the registry publishes — names, types, defaults, ranges and required flags
— so an agent sees `velocity_percent: int (required, 0..100)` rather than an
untyped bag. This matches the hand-written pattern shown below; the two should
look the same to a calling model.

### Running MCP Server

```bash
# Install dependencies
pip install -e ".[mcp]"

# Run MCP server (stdio mode for Claude Desktop)
python -m execution_node.adapters.mcp
```

### Claude Desktop Configuration

Add to `claude_desktop_config.json`:

```json
{
    "mcpServers": {
        "exnode": {
            "command": "python",
            "args": ["-m", "execution_node.adapters.mcp"],
            "cwd": "/path/to/execution_node_factory"
        }
    }
}
```

### Creating MCP Tools for ExNode Types

```python
# src/execution_node/ex_node_types/my_device/adapters/mcp.py

from fastmcp import FastMCP
from .. import service

def register_my_device_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    def my_device_custom_operation(
        param1: int,
        param2: str = "default",
    ) -> dict:
        """
        Description for AI agents to understand what this tool does.
        
        Args:
            param1: Description of param1
            param2: Description of param2
            
        Returns:
            Result dictionary with success status
        """
        return service.custom_operation(param1, param2)
```

### MCP Tool Documentation

Tool docstrings are critical for AI understanding. Include:

1. **Clear description** of what the tool does
2. **Argument types and descriptions**
3. **Return value format**
4. **Examples** for complex operations
5. **Safety notes** for potentially dangerous operations

---

## REST API Integration (Required for UI)

The REST adapter is required for the ExNodeFactory UI.
See `execution_node.adapters.rest` for the base implementation.

### Standard Endpoints

Routers mount at `/{exnode}/...` on the API (`api.py`: `prefix=f"/{name}"`) — there
is **no** `/api` prefix on the API itself. Direct clients (curl, Postman, Prefect)
must call `/{exnode}/...`. The `/api/{exnode}/...` form only works through the UI
dev server / nginx proxy, which strips the `/api` prefix before forwarding.

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/{exnode}/status` | GET | Get ExNode status |
| `/{exnode}/connect` | POST | Connect to hardware |
| `/{exnode}/disconnect` | POST | Disconnect |
| `/{exnode}/stop` | POST | Emergency stop (P0) |
| `/{exnode}/release_e_stop` | POST | Clear an E_STOP latch and tear the session down |
| `/{exnode}/ready` | GET | Which driver and device this session holds (`ready`, `driver`, `driver_type`, `driver_initialized`, `session_device_id`) |
| `/{exnode}/{unit_op}` | POST | Execute unit operation |

Every ExNode with `/stop` must also have `/release_e_stop`, because the shared
UI header shows RELEASE for every node it can latch, and a node without the
route strands the operator on a 404. Its MCP surface needs a release tool next to its
stop tool for the same reason. The UI scopes its Resources, Tasks and Logs pages
on `/ready`'s `session_device_id` (`tests/test_api.py::TestReadyStatusContract`).

**GET answers from memory; actions are POST.** Browsers, health checks and
OpenAPI tools call GET routes unprompted, so a GET must never touch hardware,
open a camera, write a task or reach `_run_tracked`. Anything that does is a
POST.

### Creating REST Endpoints

Build the router with the shared `create_exnode_router`. It generates
`GET /status`, `POST /connect`, `POST /disconnect`, `POST /stop`, and one
`POST /<op>` per `unit_operations` entry, so the standard routes cannot be
forgotten. The template (`templates/exnode_type/adapters/rest.py`) is the worked
example.

```python
from execution_node.adapters.rest import (
    ExNodeRouterConfig,
    OperationResponse,
    create_exnode_router,
)

router = create_exnode_router(
    ExNodeRouterConfig(
        exnode_name="my_device",
        unit_operations={
            "operation1": MyRequestModel,
            "operation2": None,  # Uses BaseUnitOpRequest
        },
        unit_op_response_model=OperationResponse,
        status_handler=status_handler,
        connect_handler=connect_handler,
        connect_request_model=MyConnectRequest,  # a ConnectRequest subclass
        connect_response_model=OperationResponse,
        disconnect_handler=disconnect_handler,
        stop_handler=stop_handler,
        release_handler=release_handler,          # generates POST /release_e_stop
        release_response_model=OperationResponse,
        ready_handler=ready_handler,              # generates GET /ready
        unit_op_handler=unit_op_handler,
    )
)
```

The connect, release and ready options are opt-in; left unset, the routes are
exactly as before. `connect_request_model` / `connect_response_model` carry a
type's own connect fields, instead of deleting the generated `/connect` and
writing another. The centrifuge router still deletes `/connect` and mounts
release and ready by hand. That works
and is the older way; new code uses the options. The incubator's router is
fully hand-written.

**Use `OperationResponse` for any operation that returns data.** FastAPI
filters a reply to its declared model, so a route that declares plain
`CommandResponse` silently drops every field a service returns beyond the
standard ones. `OperationResponse` (in `execution_node.adapters.rest`) is a
`CommandResponse` that keeps extra fields; declare it, or a subclass named for
the type as the incubator does (`IncubatorOperationResponse`), and copy only the
result's non-standard keys onto it.

Build status explicitly into `StatusResponse`, never `StatusResponse(**service_dict)`:
an integer state and a missing `exnode_type` give HTTP 500.

### POST Body Requirement for BaseUnitOpRequest

For endpoints backed by `BaseUnitOpRequest` (for example `door_close`), and every unit-operation route the router generates, send a JSON body even when no custom parameters are needed (`/stop` and `/disconnect` accept none):

```json
{}
```

### Simulator Pass-Through Contract

Some command endpoints support `simulator` mode in the POST body:

```json
{
  "simulator": true
}
```

Rules:
- Adapters MUST pass `simulator` through to the service/executor path.
- `simulator=true` means: executor acknowledges and tracking/logging still run, but no physical device command is dispatched.
- Adapters MUST NOT implement their own simulator branching/retry logic.

Response contract for simulator calls:
- `simulator: true`
- `simulator_status: "executor_acknowledged"`

---

### Prefect Deployment Tags

Every ExNode flow's deployment-level tags must contain a device tag:

- Preferred: `device_tag:<id>` (for example `device_tag:49`)
- Fallback when ID is unavailable at startup: `device_tag:xx`
- Also `device_id:<id>` when the id is known; the dashboard filters runs on it.

Guidelines:
- Keep tags de-duplicated (case-insensitive).
- Runtime flow/task tags may include additional identity (`device-<id>`, device name, location).
- Deployment tags are the stable filter surface in Prefect UI, so `device_tag:*` is required on all deployments.

---

## SiLA 2 Integration: Inbound vs Outbound

> **Inbound and outbound SiLA 2 are fundamentally different and must never be conflated.**

```
        External clients / workflows
                  │
          (Outbound SiLA 2)
                  ▼
        ┌────────────────────┐
        │   Execution Node   │
        │                    │
        │  Unit Operations   │
        │        ▲           │
        │        │           │
        │   Primitives       │
        └────────┼───────────┘
                 │
        (Inbound SiLA 2)
                 ▼
          Device SiLA 2 Server
```

### Inbound SiLA 2 (Device Integration)

The Execution Node **consumes** SiLA 2 from device servers.

| SiLA 2 Concept | Maps to | Role |
|----------------|---------|------|
| Feature | Device capability namespace | Organizational, not executable |
| Command | Primitive | Single device action |
| Property | Sensor (polled) | Read-only state |
| Observable | Sensor (streaming) | Asynchronous telemetry |
| SiLA 2 Server | Device driver backend | Transport & protocol |

Rules:
- [ ] SiLA 2 Commands become primitives
- [ ] Primitives are composed into Unit Operations
- [ ] Execution Node owns execution semantics, not the SiLA 2 server
- [ ] SiLA 2 Properties/Observables feed the Sensor Manager

### Outbound SiLA 2 (Execution API Exposure)

The Execution Node **exposes** Unit Operations via SiLA 2 to external clients.

| Execution Node Concept | Exposed as SiLA 2 | Notes |
|------------------|-------------------|-------|
| Unit Operation | Command | Atomic, safe, resource-aware |
| Execution State | Property | Cached, non-blocking |
| Sensor Data | Observable | Streamed via Sensor Manager |

Rules:
- [ ] Only Unit Operations are exposed (never primitives)
- [ ] Priority is assigned by the adapter (P1 or P2)
- [ ] Execution semantics are preserved
- [ ] Clients see UOs, not raw device commands

---

## Why the Asymmetry Matters

| Aspect | Inbound | Outbound |
|--------|---------|----------|
| Direction | Execution Node -> Device | Client -> Execution Node |
| Granularity | Primitives | Unit Operations |
| Safety | None (raw commands) | Enforced by Execution Node |
| Atomicity | None | Guaranteed |
| Resource locks | None | Scoped to UO |

SiLA 2 makes no claims about:
- execution atomicity
- safety
- resource ownership
- workflow semantics

**That is why the Execution Node architecture exists above it.**

---

---

## Prefect Workflow Orchestration

Prefect tasks wrap ExNode REST API calls, enabling ExNode operations to be
composed into reproducible, observable laboratory workflows.

### Key Design Rule

> **The Prefect adapter calls the ExNode REST API over HTTP.**  
> It NEVER imports the service layer directly.  
> This allows the Prefect worker to run in Docker (Linux) while the hardware  
> API runs wherever its hardware is (for example on a Windows host, when a
> driver's vendor SDK is Windows-only).

```
Prefect Flow (Docker container)
    ↓  HTTP POST /centrifuge/spin_cycle
ExNode REST API (host :8881)
    ↓  centrifuge service layer
centrifuge driver (mock, or a hardware driver)
```

### Version Requirement

| Package | Version | Notes |
|---------|---------|-------|
| `prefect` | Prefect 3 | Breaking changes between Prefect 2 and 3. `docker/adapters/prefect/requirements.txt` and `pyproject.toml` must name the same version |
| `httpx` | `>=0.27.0` | Sync HTTP client used inside Prefect tasks |

Install:
```bash
pip install -e ".[prefect]"
```

### File Structure

```
src/execution_node/adapters/prefect/
├── __init__.py          # ExNodeAPIClient, ExNodeAPIError
├── base.py              # HTTP client (get/post, health check)
└── __main__.py          # Prefect worker entry point

src/execution_node/ex_node_types/<type>/adapters/prefect.py
                         # @task wrappers for that type's UOs

flows/                   # One flow file per ExNode Type, REST calls only
└── centrifuge_spin_flow.py

docker/adapters/prefect/
├── Dockerfile           # Python 3.11-slim + the pinned Prefect
├── requirements.txt     # Pinned Prefect and httpx
└── start.sh             # Serves every flow listed in FLOWS
```

### ExNodeAPIClient

```python
from execution_node.adapters.prefect import ExNodeAPIClient

client = ExNodeAPIClient(
    base_url="http://host.docker.internal:8881",  # or EXNODE_API_URL env var
    timeout=120.0,
)
# GET
status = client.get("centrifuge/status")
# POST (empty body ok — API requires JSON even with no params)
result = client.post("centrifuge/connect", {"profile": "default"})
```

`ExNodeAPIError` is raised on non-2xx responses so Prefect marks the task failed.

### Writing Prefect 3 Flows

```python
from prefect import flow
from execution_node.adapters.prefect import ExNodeAPIClient
from execution_node.ex_node_types.centrifuge.adapters.prefect import (
    centrifuge_connect, centrifuge_spin_cycle, centrifuge_disconnect,
)

@flow(name="centrifuge-spin-run")
def spin_flow(device_id: int, velocity_percent: int = 50, time_seconds: int = 60):
    client = ExNodeAPIClient()       # reads EXNODE_API_URL env var
    centrifuge_connect(client, device_id=device_id)  # names the device, so no mock fallback
    centrifuge_spin_cycle(client, velocity_percent=velocity_percent, time_seconds=time_seconds)
    centrifuge_disconnect(client)
```

### Running the Worker (Docker)

```bash
# 1. Set env vars
cp env.example .env
# Edit .env: PREFECT_API_URL, PREFECT_API_KEY, EXNODE_API_URL

# 2. Uncomment prefect_worker in docker-compose.yaml

# 3. Start
docker-compose up prefect_worker
```

### Running a Flow Locally (No Server)

`python flows/<type>_flow.py` does not run a flow: it serves the deployments
(see below) and needs a Prefect server. For a local run, call the flow function
directly. Without a `device_id` the shipped flows refuse a real run, so pass
`simulator=True` for a dry run, or the centrifuge's devices row id to drive it:

```bash
EXNODE_API_URL=http://localhost:8881 python -c \
  "from flows.centrifuge_spin_flow import spin_flow; spin_flow(simulator=True, time_seconds=60)"
```

### Serving Deployments

The flow files do not use `prefect deploy` or a work pool. Each one's
`if __name__ == "__main__":` block builds its deployments with
`<flow>.to_deployment(name=..., tags=...)` and passes them to `serve(...)`.
`docker/adapters/prefect/start.sh` starts every file listed in its `FLOWS`
array this way. A new flow file is added to `FLOWS`, and its adapter to
`_PREFECT_ADAPTERS` in `tests/conftest.py`.

When the deployments are served:

- **Tags** are `device_tag:<id>` (or `device_tag:xx`) and `device_id:<id>`, as
  above.
- **The default `device_id`** comes from `GET /db/devices`, keeping the rows
  whose category is in `categories_for(DEVICE_CATEGORY)` (`core/database.py`),
  and stays unset unless exactly one row matches. Do not use `/db/discovery`
  for this: it returns one device per PC whatever its type.
- **Check a flow's preconditions before the first hardware step.** The
  centrifuge spin flow refuses to start when its resource records show no plate
  on the `Transfer-Station` (`_require_plate_on_transfer_station`, skipped when
  `simulator=True`), rather than failing four steps later inside `load_plate`.

The Prefect version in `docker/adapters/prefect/requirements.txt` and in
`pyproject.toml` must name the same version.

### Adapter Contract (Prefect-Specific)

Prefect adapters follow the same contract as all other adapters:

- Each `@task` calls **exactly one** REST endpoint.
- **No retries** inside task functions — configure `retries=` on the `@task` decorator at the flow level if needed.
- **No fallback logic** — raise `ExNodeAPIError` on failure; let Prefect handle it.
- Task functions raise on failure so Prefect marks the run as `Failed` (not silently swallowed).

---

## Explicitly Forbidden

- [ ] Exposing primitives via outbound adapters
- [ ] Bypassing Execution Node to call device SiLA 2 directly
- [ ] Adapters holding execution state
- [ ] Adapters implementing priority logic (they only assign)
- [ ] Conflating inbound and outbound SiLA 2 roles
- [ ] Prefect adapter importing service layer directly (must use HTTP client)