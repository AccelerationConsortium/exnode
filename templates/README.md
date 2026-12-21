# ExNodeFactory Templates
> ExNodeFactory Documentation

Templates for creating new ExNode Types. The structure is **device-agnostic** and suitable for centrifuges, liquid handlers, incubators, plate readers, and other lab devices.

**Adding a new vendor or model for a category the repo already has?** That is a new **driver** under the existing package (a real centrifuge goes in `centrifuge/drivers/` beside `mock.py`, a second incubator model in `incubator/drivers/` beside `PLR_inheco.py`), not a new ExNode Type. The scaffold-exnode skill (`.claude/skills/scaffold-exnode/`) covers both paths.

**Every file a new type touches** is listed in [`docs/NEW_EXNODE_CHECKLIST.md`](../docs/NEW_EXNODE_CHECKLIST.md). Use it as you go: several of those files live outside the package, and missing one fails quietly (an empty dropdown, the wrong panel, a mock connected instead of the device).

## Template Files

| Template | Purpose |
|----------|---------|
| `exnode_type/__init__.py` | Metadata: `EXNODE_TYPE_NAME`, `DEVICE_ROLES`, `UNIT_OPERATIONS` (the operation list the dashboard and MCP read) |
| `exnode_type/constants.py` | Timeouts, `DEVICE_CATEGORY`, `TASK_TYPE_MAP`, resource names; re-exports the core constants so the package has one import source |
| `exnode_type/primitives.py` | Abstract driver base class |
| `exnode_type/drivers/__init__.py` | Driver registry and `resolve_driver` (which driver a connect uses) |
| `exnode_type/drivers/mock.py` | Mock driver for testing without hardware |
| `exnode_type/service.py` | Unit operations, connect and session handling, E-stop and release |
| `exnode_type/models.py` | Request models (including `NodeConnectRequest`) |
| `exnode_type/adapters/rest.py` | REST adapter built on the shared router (required for the UI) |
| `exnode_type/__main__.py` | Optional standalone entry point; needed for vendor stacks that must own the main thread |
| `exnode_type/resource_manager.py` | Optional: occupancy of named positions |
| `docs/EXNODE_GUIDE_TEMPLATE.md` | The guide every type ships as `docs/<TYPE>_EXNODE_GUIDE.md` |

**What the template already does for you,** so do not rewrite it:

- **Connects to the real device.** `/connect` forwards `driver` and `device_id`. With no driver, the device row's `configuration.driver` decides; with no device id, discovery names the device this host owns. Nothing naming a driver falls back to the mock with a warning, and a device row that cannot be read refuses the connect instead of quietly using the mock.
- **Keeps the session honest.** A second connect is refused, disconnect and `release_e_stop` clear the bound device so `/ready` stops claiming it, and a request with nothing connected is refused (status back to offline, `success: false`) rather than recorded as a fault.
- **Generates the standard routes.** The REST adapter is built on `create_exnode_router`, which mounts `/status`, `/connect`, `/disconnect`, `/stop`, `/release_e_stop` and `/ready` from the template's handlers, plus one `POST /<operation>` per operation. A new node cannot forget release or ready.
- **Returns what operations return.** Replies are `OperationResponse`, which keeps the fields a service result carries; the plain `CommandResponse` would drop them.

The template is held to the same checks as the real types: `tests/test_scaffold_template.py` lints a copy placed where a real package lives and exercises connect and session behaviour, and `tests/test_exnode_contracts.py` includes it.

**Optional capabilities: keep only what your device actually needs.**

| Capability | Purpose |
|--------|---------|
| `resource_manager.py` | Tracks occupancy of device positions, validates preconditions, applies state transitions. Uses the shared **`storage_locations`** table (`device_id`, `location_number`, `location_name`, ...). **Reference:** `src/execution_node/ex_node_types/centrifuge/resource_manager.py` and **`CentrifugeResourceManager`**. **Docs:** `docs/MANAGERS.md` (Resource Manager), `docs/DB_AND_PERSISTENCE.md` (`storage_locations`). **DB seed:** add an idempotent SQL file (like `db/04_bootstrap_centrifuge_resources.sql`) whose `location_name` / `location_number` values match your Python constants. Give a slot where one ExNode hands a plate to another the same name on every node (the repo's types use `Transfer-Station`). |
| Sensor stream (P3) | Background polling for readings that must **stream continuously**; an on-demand `read_*` operation is enough for most devices and costs no thread. **Never hand-roll a loop:** compose `execution_node.core.sensor_manager.SensorManager`, which already carries the parts that are silent when wrong (telling a busy executor from a broken link, counting only real failures, caching the last good reading so `/status` never touches hardware). **Placeholder:** commented block at the end of `templates/exnode_type/service.py`, with matching constants in `constants.py` (delete both if unused). **Reference:** `incubator/service.py` (slow poll, telemetry published). **Docs:** `docs/MANAGERS.md` (Sensor Manager), `docs/SENSOR_PIPELINE.md`. |
| Prefect flows | A `flows/<type>_flow.py` that calls the REST API and refuses to run without a real device. **Reference:** `flows/centrifuge_spin_flow.py` for the structure, and the Prefect section of the scaffold skill for the rules a flow follows. See the checklist. |

Four sensor-stream decisions are safety-relevant, and each is silent when wrong; `docs/MANAGERS.md` has the table. The one people miss: **stop the stream with `stop(join=False)` from any P0 path**, or an E-stop waits on a telemetry read.

Database and executor: use **core**. No local `database.py` or `executor.py` in the package.

---

## Creating a new ExNode Type

The template is self-contained: you do not need an existing ExNode Type on your branch.

### Step-by-step

1. **Copy the template**
   - Copy the folder `templates/exnode_type/` to `src/execution_node/ex_node_types/{name}/`.
   - Use a short, lowercase name for the kind of device, not the product (e.g. `centrifuge`, `incubator`, `liquid_handler`).

2. **Replace placeholders** in every file: `{EXNODE_NAME}` (display name), `{exnode_name}` (module name), `{ExNode Name}`, `{category}`. Replace the values, not the TODO lines that mention them.

3. **Fill in each file**
   - **`__init__.py`**: set `EXNODE_TYPE_NAME` (the module name), `EXNODE_DISPLAY_NAME` and `EXNODE_TYPE_VERSION`. Set `DEVICE_ROLES` (at least one role with `description`, `required` and `categories`). Add an entry to `UNIT_OPERATIONS` per operation, with `description`, `priority` (`P0` to `P3`), `timeout_s` and `parameters` (each with `type`, and `required`, `min`, `max` or `default` as needed; the MCP server is generated from these). Keep the template's `initialize`, `disconnect`, `abort` and `acknowledge_error` entries: they describe the standard routes. Do not give one of your own operations a standard route's name (`stop`, `connect`, `disconnect`, `status`, `ready`, `release_e_stop`): `stop` is the P0 E-stop, so a device action that stops motion needs another name, such as `stop_shaking`.
   - **`constants.py`**: set `DEVICE_CATEGORY` to the `device_types.category` value your device's row uses. It must be a value your database accepts, and a category value maps to one type only. If your database's word differs from your module name, add it to `CATEGORY_SYNONYMS` in `core/database.py` and to both UI maps in the same change. Add a `TIMEOUT_<OP>` (driver budget) and a larger `TIMEOUT_<OP>_GUARD` (decorator budget) per operation, and a `TASK_TYPE_MAP` entry (an unmapped type is silently filed as `manual_command`).
   - **`primitives.py`**: optionally rename `DeviceDriverBase` (e.g. `ShakerDriverBase`). Keep `initialize`, `disconnect`, `get_status` and `emergency_stop`; add abstract methods for your operations. `get_status` must read cached fields only, never the device. `emergency_stop` is abstract on purpose: send the device's halt command, and leave it safe (stopping motion is not cutting power).
   - **`drivers/mock.py`**: implement every abstract method. It registers itself with `register_driver("mock", MockDriver)`.
   - **`service.py`**: add one function per operation, decorated with `@unit_operation(timeout_s=TIMEOUT_<OP>_GUARD)` and running through `_run_tracked`; follow `home` in the template. The decorator dispatches to the executor, so never call the executor by hand. Get the driver with `_require_driver()`, which refuses cleanly when nothing is connected. If you add `resource_manager.py`, create the manager once the session's `device_id` is known and call its validate and apply helpers around each operation that moves a plate.
   - **`models.py`**: add a request model per operation, subclassing `BaseUnitOpRequest` so `timeout_s` and `simulator` come along. Rename `NodeConnectRequest` for your device if you like.
   - **`adapters/rest.py`**: add each operation to `_UNIT_OP_REQUESTS` (its request model) and `_UNIT_OP_CALLS` (the service call it makes). The router generates `POST /<operation>` for it. Hand-mount a route only for something that is not an operation, such as a read-only listing; a GET only reads memory, and anything that touches hardware or writes a task is a POST.

4. **Add a real driver** when you have hardware: e.g. `drivers/my_hardware.py`, implementing your base class and calling `register_driver("my_hardware", MyHardwareDriver)`. Deployment facts (an IP, a port, a workspace path) belong on the device row's `configuration`, not in code. If the vendor SDK must run on the process main thread (COM or ActiveX), use OPTION B in the template's `__main__.py`, and have the driver's `initialize` refuse when it is not on the main thread; `docs/ARCHITECTURE.md` (vendor stacks that need the main thread) explains the arrangement.

5. **Register it outside the package.** The ExNode Type registry auto-discovers any package under `src/execution_node/ex_node_types/` that has an `adapters/` directory, and the API mounts its router at `/{name}`. That is all the backend discovers by itself: the seed, the category maps, the UI registry, the guide and any flow are separate files. Work through [`docs/NEW_EXNODE_CHECKLIST.md`](../docs/NEW_EXNODE_CHECKLIST.md).

6. **Verify**
   - Run the repo's tests: `tests/test_api.py` fails until the UI maps know your type, and `tests/test_exnode_contracts.py` checks every REST route calls a service function that exists.
   - Start the API (`uvicorn execution_node.api:app`, or `python -m execution_node.ex_node_types.<name>` for a main-thread stack) and, with the mock driver: `POST /<name>/connect` with `{"driver": "mock"}`, `GET /<name>/status`, `GET /<name>/ready` (shows `session_device_id`), one operation, `POST /<name>/stop`, `POST /<name>/release_e_stop`, `POST /<name>/disconnect`.

### Reference

| Resource | Purpose |
|----------|---------|
| **Template** | `templates/exnode_type/`: the single source of truth |
| **Checklist** | `docs/NEW_EXNODE_CHECKLIST.md`: every file a new type touches, in and out of the package |
| **Working examples** | `src/execution_node/ex_node_types/centrifuge/` (mock driver, resource manager, MCP and Prefect adapters, `flows/centrifuge_spin_flow.py`) and `src/execution_node/ex_node_types/incubator/` (a real driver over pylabrobot, per-driver capability gating, a sensor stream) |
| **Architecture** | `docs/ARCHITECTURE.md`: the shared core (`execution_node.core`), the ExNode Type layout, executor and database rules |
| **Rules** | `cursor.rules`: the normative rules |
| **Zero-code runbook** | `docs/AGENT_ZERO_CODE_EXNODE.md`: agent prompt contract and validation |

### What you never add

- **No** `database.py` or `executor.py` in the package. Always use `execution_node.core.database` and `execution_node.core.executor`, and never call `create_engine`: every ExNode shares one connection pool per database, so a node's connection use stays bounded, and a database server's connection limit is often shared with other applications.
- **No** UI code inside the package. The UI is a separate service that calls the REST API.
- **No** device-specific executor. One core executor per process for all device types.
- **No** fallback that guesses a driver from the device type, and no silent mock: the driver comes from the request or the device row.

---

## Key Patterns

### 1. Single-Thread Executor (mandatory)

All hardware access goes through one executor thread. `@unit_operation` puts the operation on it; you do not call the executor yourself.

This is required because:
- USB, serial and ActiveX SDKs are not thread-safe
- Deterministic execution is required for safety
- Concurrent device access causes undefined hardware states

> One executor thread is not one device. A **multi-device ExNode** may own several
> device drivers (e.g. a robot arm plus a nested grasp-verification camera); they all run
> on this one thread. See [`docs/MULTI_DEVICE_NODE.md`](../docs/MULTI_DEVICE_NODE.md)
> for when to nest a coupled sub-device instead of creating a new ExNode Type.

`stop` and `release_e_stop` are P0 and are **not** unit operations: an emergency stop must not wait in the queue behind the operation it is stopping, and the release must not wait behind it either.

### 2. State Model

The driver tracks these states:
- `DISCONNECTED` (0): hardware not connected
- `IDLE` (1): connected but not ready
- `READY` (2): ready for operations
- `RUNNING` (3): operation in progress
- `ERROR` (4): fault requiring intervention; `abort` or `acknowledge_error` moves it to `IDLE`, and a disconnect and connect make it `READY` again
- `E_STOP` (5): emergency stop engaged; only `release_e_stop` clears it

The device row's status is a separate, coarser vocabulary written through `StatusManager`. A disconnected device is written as `offline`.

### 3. Device Discovery by IP

The database manager finds this host's device by matching the PC's IP address to `network_pcs`, the PC's active `pc_device_connections`, and the device type's category, accepting every category value listed for the type in `CATEGORY_SYNONYMS`. Its last-resort pass accepts any active device on the PC and can bind the wrong one, so get the category right rather than relying on it.

### 4. The Ready Contract

`GET /<name>/ready` is how the UI learns which device each session holds. The template's `get_ready_status` publishes `ready`, `driver`, `driver_type`, `driver_initialized` and `session_device_id`; `tests/test_api.py::TestReadyStatusContract` enforces it for every type.

### 5. Startup Sequence

For a standard device the core API starts everything: run `uvicorn execution_node.api:app`. A vendor stack that must own the main thread (COM, ActiveX) inverts it: the process main thread runs the executor and HTTP is served from a background thread. See OPTION B in `exnode_type/__main__.py`.

## Architecture Alignment

These templates implement the ExNodeFactory architecture:

- **Layer 1**: Primitives (`primitives.py`) and drivers (`drivers/`): abstract base and concrete implementations
- **Layer 2**: Service layer (`service.py`): unit operations, using the core executor and database
- **Layer 3**: Protocol adapter (`adapters/rest.py`): API translation, required for the UI
- **Executor and database**: `execution_node.core.executor` and `execution_node.core.database` (no local copies)

See `docs/ARCHITECTURE.md` for full details.
