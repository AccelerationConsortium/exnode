# Architecture
> ExNodeFactory Documentation

This document defines the reference architecture for the **Execution Node–based orchestration system**.  
It is normative: all implementations, adapters, user interfaces, and extensions must conform to the principles and constraints described here.

> **Terminology note (important):**  
> The term **Execution Node** (abbreviated **ExNode**) refers exclusively to a *control and automation construct* that coordinates physical devices.  
> It is **not** a biological cell.  
> Biological entities (e.g. cell lines, organoids, tissues) are referred to explicitly as *biological cells* or *biological samples*.
>
> **Naming conventions:**
> - Full form: "Execution Node" (documentation, formal contexts)
> - Short form: "ExNode" (UI labels, informal contexts)
> - Code identifiers: `ex_node`, `ExNode`, `Exnode`
> - **NEVER** use standalone "Cell" without qualification

The architecture is designed to support:
- heterogeneous laboratory hardware,
- safe coexistence of manual and automated control,
- reproducible unit operations,
- scalable orchestration across multiple devices and execution nodes,
- containerized deployment of shared services.

The design operationalizes the hierarchy:  
**Primitive → Unit Operation → Flow → Workflow**,  
where this repository is responsible only for **Primitives** and **Unit Operations**.

---

## 1. Core Architectural Principle

> **Execution Nodes are the minimal autonomous control units of the system.**

An **Execution Node** is the smallest closed set of physical devices that:
1. share exclusive physical resources,
2. require synchronous coordination for safe operation, and
3. can execute at least one Unit Operation end-to-end under a single execution authority.

Execution Nodes are **atomic execution authorities**.  
They do not call each other directly and do not embed workflow logic.

---

## 2. Separation of Responsibilities

The system is explicitly divided into five layers:

1. **Execution Nodes**  
   - Own and control hardware  
   - Execute primitives and unit operations  
   - Enforce safety, priority, and execution state  

2. **Protocol Adapters**  
   - SiLA 2, REST, Prefect, MCP  
   - Translate external requests into Unit Operations  
   - Never access hardware  

3. **Shared Services**  
   - Database  
   - MQTT broker  
   - API façade  

4. **User Interfaces**  
   - React UI  
   - Command-line interface (CLI)  
   - Observe and command execution nodes  

5. **External Orchestration**  
   - Flows and workflows (e.g. Prefect)  
   - Coordinate execution nodes without executing primitives  

No layer may bypass another.

---

## 3. Execution Node Core (shared framework)

> **Code location:** `src/execution_node/core/`

The **Execution Node Core** is the shared Python runtime that **every** ExNode Type depends on. It implements one copy of the threading model, database agent, unit-operation enforcement, and small persistence helpers. Individual ExNode Types add **only** device-specific primitives, drivers, models, `service.py`, and adapters under `src/execution_node/ex_node_types/<name>/`—they **do not** fork or replace core modules.

### 3.1 What core owns vs what an ExNode Type owns

| Layer | Lives in | Responsibility |
|--------|----------|----------------|
| **Core** | `execution_node.core` | Single-thread executor, `@unit_operation` atomicity, `DatabaseManager` + global getters, task/status/log helpers, `DBAdapter` contract and shared datatypes, optional `ExecutionNodeBase` / `ExecutionState` template |
| **ExNode Type** | `ex_node_types/<category>/` | Device roles, primitives, drivers, Pydantic models, UO handlers in `service.py`, REST/MCP/Prefect adapters |

This split is normative: **no per-type `executor.py` or `database.py`**.

### 3.2 Core module map

| Module | Primary API | Role for ExNode Types |
|--------|-------------|------------------------|
| `executor.py` | `Executor`, `MainThreadExecutor`, `get_executor()`, `set_executor()` | **Mandatory** hardware queue; all device I/O is marshaled here (see **§5**). `MainThreadExecutor` is for a driver whose vendor stack requires the process main thread (e.g. a COM control or another Windows-only SDK); no shipped type needs it. |
| `unit_operation.py` | `@unit_operation`, `UnitOperationViolation` | **Mandatory** on entry points that implement a Unit Operation: sync-only, runs on executor thread, asserts thread continuity. |
| `database.py` | `DatabaseManager`, `get_database_manager()`, `get_catalogue_database()`, `set_database_manager()`, `get_local_ip_addresses()` | **Mandatory** DB connectivity for device discovery, `devices.status`, tasks, and events (`DATABASE_URL`). Optionally, a deployment can point the plate and labware catalogue at a separate database (`IMAGE_DATABASE_URL`, via `get_catalogue_database()`); it falls back to `DATABASE_URL`. Callers pass `device_category` and `source_name` so agents are scoped correctly. All managers share one connection pool per database URL per process; an ExNode never calls `create_engine` (see `docs/DB_AND_PERSISTENCE.md`). |
| `task_manager.py` | `TaskManager` | Optional: persist task lifecycle (pending → running → completed/failed) via the shared `DatabaseManager`. |
| `status_manager.py` | `StatusManager` | Optional: map runtime transitions to DB `devices.status` values (see **§12**). |
| `log_manager.py` | `LogManager` | Optional: structured log rows through `DatabaseManager`. |
| `db_adapter.py` | `DBAdapter`, `NodeInstance`, `Device`, `ExecutionEvent`, … | Schema-agnostic protocol and datatypes for configuration/event models (tests, future adapters). |
| `base.py` | `ExecutionNodeBase`, `ExecutionState` | Optional base class for a full six-state lifecycle API (`connect` / `disconnect` / readiness / E-stop); service-layer ExNodes may compose core pieces without subclassing. |

Imports should prefer the package surface: `from execution_node.core import …` (see `core/__init__.py`).

### 3.3 Typical wiring in an ExNode Type

1. **`adapters/rest.py`** (or other adapters) validates requests and calls into **`service.py`**—never the driver directly.
2. **`service.py`** implements UOs: handlers are decorated with `@unit_operation(timeout_s=...)`, which dispatches them to the executor; do not call `get_executor()` / `executor.call(...)` by hand. **`TaskManager` / `StatusManager` / `LogManager`** are constructed with this type’s `device_category` and `source_name` when persistence is required.
3. **`primitives.py` and `drivers/*`** perform hardware calls **only** from code that runs on the executor thread (invoked by the decorator or `executor.call`).
4. At startup, a type whose vendor stack needs the main thread may install **`MainThreadExecutor`** via **`set_executor(...)`** before serving traffic (see **§3.4** and **§16**).
5. **Optional:** A type-local **`resource_manager.py`** tracks named physical positions and persists occupancy to **`storage_locations`** (or in-memory fallback). The centrifuge implementation is the reference; see **`docs/MANAGERS.md`** (Resource Manager) and **`docs/DB_AND_PERSISTENCE.md`** (`storage_locations`).

Protocol adapters and the UI remain outside core; they translate external requests into these UO entry points.

### 3.4 Vendor stacks that need the main thread

Some vendor stacks (a COM control, a GUI toolkit's event loop, some other
Windows-only SDKs) only work from the process main thread. No shipped ExNode Type
needs this; the support exists for a driver that does.
The normal entry point (`uvicorn execution_node.api:app`) gives uvicorn the main
thread and runs hardware work on a background executor thread, so such a type
ships its own `__main__.py` that inverts this: it installs a `MainThreadExecutor`
(`core/executor.py`), calls `start_on_main_thread()`, serves HTTP from a
background thread, and then gives the main thread to the executor loop. Use
`run_forever()` when the stack needs no event loop of its own (COM pumps what it
needs during a call), or call `drain_queue()` from the stack's own event loop.
The type is started with `python -m execution_node.ex_node_types.<type>`, not
uvicorn, and its driver's `initialize` should check the thread first and refuse,
naming that command, when it is not on the main thread. The executor is still
single and serial, so the `@unit_operation` guarantee is unchanged.

> **Cross-reference:** Folder layout for ExNode Types is **§4**. Threading invariants: **§5** and **§8**. Status vs execution state: **§12**. Database responsibilities: **§13**.

---

## 4. Execution Node Types vs Execution Node Instances

> **Code location:** ExNode Types are defined in `src/execution_node/ex_node_types/`

### Execution Node Types (ExNode Types)
An **Execution Node Type** (or **ExNode Type**) is a reusable software definition that specifies:
- required device roles,
- primitives,
- unit operations,
- resource model,
- managers and execution invariants.

Execution Node Types are implemented in code and versioned with the repository.

#### ExNode Type Package Structure

Each ExNode Type is a self-contained package. **Database and executor are always from core** (see **§3**)—there is no per-type `database.py` or `executor.py`. The UI is implemented separately and talks to ExNode Types via the REST API.

```
src/execution_node/ex_node_types/{exnode_name}/
├── __init__.py           # Metadata: DEVICE_ROLES, UNIT_OPERATIONS
├── primitives.py         # Base driver class / hardware interface
├── models.py             # Pydantic request/response models (for REST)
├── drivers/              # Hardware-specific driver implementations
│   ├── __init__.py       # Driver registry (register_driver, get_driver_class)
│   ├── mock.py           # Mock driver for testing
│   └── <vendor>.py       # e.g., PLR_inheco.py under incubator/ (device-specific)
├── service.py            # Unit operation handlers (uses core executor & database)
├── adapters/
│   ├── rest.py           # FastAPI routes (REQUIRED for separate UI)
│   ├── mcp.py            # MCP tools for AI agents (optional)
│   └── prefect.py        # Prefect tasks (optional)
```

- **Executor:** Use `execution_node.core.executor.get_executor()` only. No device-specific executor.
- **Database:** Use `execution_node.core.database.get_database_manager(device_category="...")` only. No per-type database module.
- **UI:** Implemented in a separate service; it calls the ExNode REST API. No UI code lives inside the ExNode Type package.

##### Multi-device ExNodes (nested sub-devices)

An ExNode Type may own **more than one device** when the hardware is physically
coupled (shared envelope, real-time coordination, or a safety interlock; see
[`MULTI_DEVICE_NODE.md`](MULTI_DEVICE_NODE.md)). No shipped type does this today,
but the registry supports it. The secondary device lives as a **nested
sub-package** with its own driver contract and drivers, while its unit
operations, REST routes, and any interlock are wired into the parent's
`service.py`/`adapters/`:

```
src/execution_node/ex_node_types/<parent>/
├── __init__.py           # DEVICE_ROLES (primary + sub-device), UNIT_OPERATIONS (both sets)
├── primitives.py         # the parent's driver base
├── drivers/              # the parent's drivers
├── service.py            # parent UOs + sub-device facade + any interlock
├── adapters/             # rest.py, mcp.py, prefect.py covering BOTH devices
└── <sub_device>/         # nested SUB-DEVICE (not a standalone ExNode Type)
    ├── __init__.py       # registers the sub-device's drivers only
    ├── primitives.py     # its own driver base
    ├── drivers/          # its drivers, including a mock
    └── service.py        # its UOs, run on the PARENT's single executor thread
```

Every adapter covers **both** devices; the sub-device gets no `adapters/` package
of its own. An operation that a safety interlock guards must route through the
parent service rather than the sub-device's, so REST, MCP and Prefect all call
the parent's function. Calling the sub-device directly bypasses the interlock.

Both devices connect independently but share the **one** executor thread. The
registry auto-discovers only **top-level** directories under `ex_node_types/`, so
a nested sub-package is intentionally **not** registered as its own ExNode Type:
it attaches to the parent. See "When to Create a New ExNode Type vs a New Driver
vs a Sub-device" below.

#### ExNode Types vs Drivers

An **ExNode Type** defines a class of device with standard Unit Operations.
A **Driver** implements hardware-specific communication for a particular vendor/model.

| Concept | Example | Location |
|---------|---------|----------|
| ExNode Type | Centrifuge | `ex_node_types/centrifuge/` |
| Driver | Mock/Simulator | `ex_node_types/centrifuge/drivers/mock.py` |
| ExNode Type | Incubator | `ex_node_types/incubator/` |
| Driver | Inheco SCILA (via pylabrobot) | `ex_node_types/incubator/drivers/PLR_inheco.py` |
| Driver | Mock/Simulator | `ex_node_types/incubator/drivers/mock.py` |

This separation allows:
- **One ExNode Type** to support multiple hardware vendors
- **Consistent Unit Operations** across different centrifuge models
- **Database configuration** to specify which driver to use per device
- **Easy testing** with mock drivers

Example: the Incubator ExNode Type defines operations like `set_temperature`, `open_drawer`, `close_drawer`.
The `PLR_inheco` driver implements these for the Inheco SCILA through pylabrobot, and the `mock` driver simulates them.
A driver for another incubator model would implement the same operations for that machine.

#### When to Create a New ExNode Type vs a New Driver vs a Sub-device

**Ask this question first when adding new device support:**

> "Is this a new device CATEGORY, a new hardware VARIANT of an existing category,
> or a physically-coupled SECONDARY device of an existing ExNode?"

| Scenario | Action | Example |
|----------|--------|---------|
| New device category | Create new ExNode Type | Adding "Incubator" (no incubator ExNode exists) |
| New hardware variant | Add Driver to existing ExNode Type | Adding "Beckman Centrifuge" to Centrifuge ExNode |
| Same vendor, different model | Usually same driver or minor variant | Two generations of one vendor's centrifuge |
| Coupled secondary device (shared envelope / real-time coordination / safety interlock) | Add a **nested sub-device** under the existing ExNode (multi-device ExNode) | A camera on a robot arm that confirms each grasp before the arm lifts → `<arm_type>/camera/` |

**Decision Criteria:**

1. **Same Unit Operations?** If the new device performs the same operations (spin, load, unload), it's likely a new driver.
2. **Same resource model?** If resources (plates, buckets) are managed identically, it's likely a new driver.
3. **Different operational paradigm?** If the device has fundamentally different operations, it needs a new ExNode Type.
4. **Physically coupled to an existing ExNode's device?** If it shares a motion envelope, needs real-time coordination, or requires a safety interlock with an existing device (per [`MULTI_DEVICE_NODE.md`](MULTI_DEVICE_NODE.md)), it is neither a new Type nor a plain driver — add it as a **nested sub-device** so both devices run on that ExNode's single executor thread and the interlock stays in-process.

**Creating a New Driver:**
```
ex_node_types/centrifuge/drivers/
├── __init__.py      # Register driver here
├── mock.py          # Existing driver
└── beckman.py       # NEW driver (inherits CentrifugeDriverBase)
```

**Creating a New ExNode Type:** Use the template and reference implementation (see **Creating a new ExNode Type** in `templates/README.md` and `docs/AGENT_ZERO_CODE_EXNODE.md`). Minimal layout:

```
ex_node_types/incubator/
├── __init__.py      # Metadata, DEVICE_ROLES, UNIT_OPERATIONS
├── primitives.py    # IncubatorDriverBase abstract class
├── models.py        # Request/response models for REST
├── service.py       # Unit operation handlers (core executor & database)
├── drivers/
│   ├── __init__.py  # Driver registry
│   └── mock.py
└── adapters/
    └── rest.py      # REQUIRED for UI
```

> **Note:** The `adapters/rest.py` file is **required** if you use the ExNodeFactory UI.
> The UI communicates exclusively through FastAPI REST endpoints.
>
> Use the generic adapter base from `execution_node.adapters.rest`:
> ```python
> from execution_node.adapters.rest import create_exnode_router, ExNodeRouterConfig
> 
> config = ExNodeRouterConfig(
>     exnode_name="my_device",
>     unit_operations={"do_something": MyRequestModel}
> )
> router = create_exnode_router(config)
> ```

The registry (`ex_node_types/__init__.py`) automatically discovers ExNode Types and exposes them to the UI and adapters.

### Execution Node Instances (ExNode Instances)
An **Execution Node Instance** (or **ExNode Instance**) is a concrete deployment of an Execution Node Type, defined entirely by configuration data:
- which physical devices are used,
- how they are connected,
- where the execution node runs.

At startup the API mounts the REST router of every ExNode Type in the
registry, whatever the database says. A device instance is bound when its type
connects: an explicit `device_id`, or discovery's match for this host, selects
the `devices` row, and that row's `configuration` (including
`configuration.driver`) decides how the device is driven. Mounting a router does
not connect hardware or execute Unit Operations.

> **Execution Node Types are code.  
Execution Node Instances are data.**

Multiple instances of the same Execution Node Type may exist simultaneously without code duplication.


---

## 5. Single-Threaded Execution Model

Each Execution Node owns **exactly one device executor thread**.

This thread:
- initializes all device connections,
- retains exclusive ownership of hardware handles,
- executes all primitives serially.

Rationale:
- USB, serial, and vendor SDKs are commonly non-reentrant,
- deterministic execution is required for safety,
- concurrent device access can lead to undefined hardware states.

No other component may access hardware directly.

A consequence worth stating explicitly, because it looks like a code smell
otherwise: one API process hosts every mounted ExNode Type, and all of them share
the process's one executor thread. Each type's service module holds the session
for that type (one session per type per process) in **module-level state**
(`_DRIVER`, `_LOCATION_MANAGER`, `_db_manager`), so that state is per type, not
shared between types. The executor thread serialises every hardware access, so
this is the intended design rather than shared mutable global state. A second
device of the same type means running another API process, not adding a driver
to this one, which is why `pyproject.toml` disables ruff's `PLW0603`
(`global-statement`) repo-wide.

---

## 6. Connection Lifecycle and Manual Control

Execution Nodes explicitly support:
- `connect`
- `disconnect`

Disconnecting an execution node:
- releases all hardware handles,
- allows vendor software or external tools to operate the devices manually.

Reconnecting:
- reinitializes devices,
- restores the execution node to a known safe state.

Manual control is provided via:
- **User Interface (UI)**
- **Command-Line Interface (CLI)**

UI and CLI are equivalent control surfaces and submit requests through the same internal pathway.

---

## 7. Execution State Model

Each Execution Node implements the following execution states:

- **DISCONNECTED** – hardware not connected  
- **IDLE** – connected, but execution preconditions not satisfied  
- **READY** – all physical and logical preconditions satisfied  
- **RUNNING** – a unit operation is executing  
- **ERROR** – fault requiring operator intervention  
- **E_STOP** – emergency stop engaged  

Only the **READY** state permits execution of Unit Operations.

Execution state is cached and observable.  
Status queries must never access hardware directly.

---

## 8. Unit Operations

A **Unit Operation (UO)** is a purposeful composition of primitives that:
- declares required resources,
- defines explicit preconditions,
- exposes typed inputs and outputs,
- executes atomically within an execution node.

Unit Operations:
- may span multiple devices within the same execution node,
- must never span multiple execution nodes.

Execution Nodes expose **only Unit Operations** to external systems.

---

## 9. Resource Management

Execution Nodes explicitly manage exclusive physical resources (e.g. plates, robot workspaces, chambers).

A **Resource Manager**:
- defines exclusive resources,
- enforces mutual exclusion,
- scopes acquisition to the lifetime of a Unit Operation.

This prevents unsafe interleaving and makes resource contention explicit.

---

## 10. Priority, Cancellation, and Safety

Execution is governed by a priority model with four classes:

- **P0 – Emergency (E-STOP)**  
- **P1 – Manual (UI / CLI)**  
- **P2 – Automated (workflows)**  
- **P3 – Sensors / background**

Rules — these are the target model, and not all of them are enforced yet:
- higher priorities preempt lower priorities — **NOT yet implemented**,
- sensor tasks must never block execution,
- cancellation and abort are implemented as primitives,
- emergency stop bypasses software scheduling and must immediately place hardware in a safe state.

> **What is actually enforced today.** The single executor processes admitted
> UOs strictly FIFO: a P1 Manual operation queues behind a running P2 Automated
> one rather than interrupting it, and the `priority` field on a request is
> informational. Emergency stop bypasses the queue entirely. See
> **"Not yet implemented (planned)"** in `docs/PRIORITY_AND_SAFETY.md`, which is
> the authority on the priority model and its current gaps — do not restate the
> preemption rules here as implemented behaviour.

Emergency stop must function even if the software stack is unresponsive.

---

## 11. Sensor Architecture

Sensors are **observers**, not controllers.

Sensor access is mediated by a **Sensor Manager**, which:
- schedules sensor primitives,
- rate-limits access,
- prevents interference with execution.

Sensor data is streamed asynchronously via MQTT.

Sensor acquisition:
- must never block Unit Operations,
- may be delayed or skipped while the execution node is RUNNING.

---

## 12. Status and Storage

### Status Manager
The Status Manager maintains an authoritative view of device execution state.

**Implemented:** `execution_node.core.StatusManager` syncs state to `devices.status` in the DB and keeps an in-memory `current` property.

DB status values (`valid_device_status` constraint):

| Value | Meaning |
|-------|---------|
| `ready` | Device registered, driver not initialised (API startup) |
| `idle` | Driver initialised, waiting for commands |
| `operational` | Actively executing an operation |
| `offline` | Driver explicitly stopped, hardware released (used instead of `disconnected`, which stricter status vocabularies reject) |
| `error` | Fault condition requiring operator attention |

> **Important distinction:** These are **DB status values** written by StatusManager.  
> The internal in-memory **execution states** (DISCONNECTED, IDLE, READY, RUNNING, ERROR, E_STOP)  
> are separate — they represent the hardware/software state machine and are never written to the DB directly.

Status queries never access hardware.

### Storage Manager
The Storage Manager tracks:
- logical storage locations,
- physical positions,
- active in-memory state,
- persistent historical records.

Storage state is portable and exportable across orchestration layers.

---

## 13. Database Role

The database stores:
- execution node configuration,
- device registries,
- execution records,
- resource and storage history.

The database does **not** store:
- live device handles,
- executor thread state,
- transient SDK objects.

Execution Nodes load configuration from the database but operate independently at runtime.

---

## 14. Protocol Adapters

Protocol adapters (SiLA 2, REST, Prefect, MCP):
- translate external requests into Unit Operations,
- assign execution priority,
- never alter execution semantics,
- never access hardware directly.

Adapters are interchangeable and replaceable.

---

## 15. Containerization Strategy

Shared services should be containerized where possible:
- database,
- adapters,
- API façade,
- UI,
- MQTT broker.

Execution Nodes may run:
- in containers (for network-attached devices), or
- on the host (for USB or serial devices).

Containerization must never violate the single-executor-thread rule.

---

## 16. Platform Requirements

### Windows-only vendor SDKs

No shipped ExNode Type needs Windows. A driver built on a vendor's COM control or
another Windows-only SDK runs the API on the Windows host (Mode B below), and may
also need the process main thread (see **§3.4**). Match the Python architecture to
the SDK: a 32-bit COM control needs 32-bit Python, which a driver can check before
connecting:

```python
import struct
bits = struct.calcsize('P') * 8
```

### COM Port Considerations

- COM ports support only ONE connection at a time
- Stale Python processes can hold ports open
- Always kill previous processes before reconnecting:
  ```powershell
  tasklist | findstr python
  taskkill /PID <pid> /F
  ```

### Deployment Modes

| Mode | API Location | Use Case |
|------|--------------|----------|
| **Mode A** | Docker container | Linux, network devices |
| **Mode B** | Windows host | Windows-only vendor SDKs, USB/Serial |

For Mode B (Windows Host API):
1. DB and UI run in Docker
2. API runs on Windows host (for the vendor SDK)
3. UI connects via `host.docker.internal:8881`

---

## 17. Explicitly Forbidden Practices

The following are explicitly forbidden:

- hardware access outside the executor thread,
- concurrent device access,
- embedding workflow logic inside execution nodes,
- cross-execution-node calls,
- UI code inside an ExNode Type package, or UI pages hard-wired to one device (control panels are per ExNode Type, not per device),
- renaming biological entities to avoid terminology conflicts,
- ignoring the Python architecture a vendor SDK requires (a 32-bit COM control needs 32-bit Python),
- instantiating drivers in status queries (use cached state).

---

## 18. Architectural Invariants

The architecture is correct if and only if:

- each execution node is a closed execution authority,
- Unit Operations are the only executable interface,
- manual control preempts automation (target; see §10 — today the executor is
  FIFO and a Manual UO queues behind a running Automated one),
- sensors never block execution,
- execution state is cached and observable,
- hardware configuration is defined in data, not code.

---

## 19. One-Sentence Mental Model

> **Execution Nodes act.  
Adapters translate.  
The database remembers.  
The UI observes and commands.  
Workflows coordinate.**

This invariant governs all implementation decisions in this repository.