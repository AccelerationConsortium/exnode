# Managers
> ExNodeFactory Documentation

Managers are ExNode-scoped and never touch hardware directly.

This repository provides three concrete core managers:

| Manager | Purpose | DB table |
|---------|---------|----------|
| `execution_node.core.TaskManager` | Persist task lifecycle (pending → running → completed/failed) | `tasks` |
| `execution_node.core.LogManager` | Persist structured execution events linked to tasks | `device_logs` |
| `execution_node.core.StatusManager` | Sync device execution state to the DB | `devices.status` |

All three wrap `DatabaseManager` as **best-effort** persistence helpers:

- no hardware access
- no adapter semantics
- no scheduling logic
- no workflow ownership
- graceful no-op when DB is unavailable or device undiscovered

---

## Task Manager

**Class:** `execution_node.core.TaskManager`  
**File:** `src/execution_node/core/task_manager.py`

Persists task lifecycle records to the `tasks` table.

### Lifecycle

```
create_task() → pending
mark_running() → running
mark_completed() → completed
mark_failed(error) → failed
```

### Usage in service layer

```python
from execution_node.core.task_manager import TaskManager

_TASK_MANAGER = TaskManager(device_category="centrifuge", source_name="centrifuge_service")

task_id = _TASK_MANAGER.create_task(
    name="centrifuge.spin",
    task_type="manual_command",   # MUST match DB constraint (see below)
    parameters={"velocity_percent": 80, "time_seconds": 30},
    source="manual",
)
_TASK_MANAGER.mark_running(task_id)
# ... run operation ...
_TASK_MANAGER.mark_completed(task_id)
```

### `track()` context manager

For simple one-shot operations that don't need custom status transitions, use the `track()` context manager:

```python
with _TASK_MANAGER.track(name="centrifuge.home", task_type="movement", parameters={}) as task_id:
    _LOG_MANAGER.info("home started", task_id=task_id)
    driver.home()
    _LOG_MANAGER.info("home completed", task_id=task_id)
# mark_completed() called automatically; mark_failed() called on exception
```

> Use `_run_tracked()` in the service layer (it also handles status). Use `track()` only when status management is handled separately.

### Recording what an operation produced: `record_result()`

`record_result(task_id, result)` stores a dict in the task row's `result`
column (JSONB), so a task in the history shows where its output went as well
as when it ran. Use it when an operation writes its output somewhere else (an
instrument that saves images or a data file under a name it chooses, for
example), so the task row is the link from the operation to that output. No
shipped ExNode Type calls it yet. Put the same summary in the details of the
task's "completed" log entry, so the Logs view shows it as well as the Tasks
page.

- **Record a summary, not the whole response.** Some operations return large
  payloads (raw plate data, for example) that do not belong in every task row.
- **Call it before `mark_completed()`**, so a task never reads as completed
  without its result.
- **It is best effort**, like the rest of this manager: a failed write logs a
  warning and returns `False`. It is a separate statement from the status
  update, so the task is still marked completed.

### DB constraint: `valid_task_type`

The `tasks.type` column is constrained by a CHECK in the live schema.

**Allowed values (live DB):**

| Value | When to use |
|-------|-------------|
| `manual_command` | Device commands triggered by UI/CLI (initialize, spin, door_open, door_close, stop) |
| `movement` | Physical positioning operations (home, park, load_plate, unload_plate) |
| `transfer` | Plate/sample transfers between locations |

> **Important:** The `01_example_schema.sql` previously listed additional types (`unit_operation`, `sequence`, etc.) that do **not** exist in the live DB. Always use only the three values above.

Each ExNode Type maps its operations in `TASK_TYPE_MAP` in its own `constants.py`
(e.g. `centrifuge/constants.py`). An operation missing from the map is not an
error: it is silently filed as `manual_command`. Only a mapped value outside
`VALID_TASK_TYPES` (`core/constants.py`) raises. The centrifuge's map looks like:

```python
TASK_TYPE_MAP = {
    "initialize":    "manual_command",
    "disconnect":    "manual_command",
    "home":          "movement",
    "park":          "movement",
    "door_open":     "manual_command",
    "door_close":    "manual_command",
    "load_plate":    "movement",
    "unload_plate":  "movement",
    "spin":          "manual_command",
    "stop_spin":     "manual_command",
    "stop":          "manual_command",
    "emergency_stop":"manual_command",
    "release_e_stop":"manual_command",
}
```

### DB constraint: `valid_task_source`

The `tasks.source` column is also constrained:

| Value | When to use |
|-------|-------------|
| `manual` | Triggered by UI or CLI |
| `api` | Triggered by direct API call |
| `scheduled` | Triggered by scheduler |
| `external_orchestrator` | Triggered by Prefect/workflow |

### Device discovery requirement

`TaskManager` uses `DatabaseManager.discover_device()` to resolve `device_id` before writing.
Discovery matches local PC IP → `network_pcs` → `pc_device_connections` → `devices`.

**Fallback hazard:** if no device matches the configured `device_category`, discovery
falls back to any active device linked to this PC and binds the lowest device id on
that host. On a PC that hosts several devices this can pick the wrong one (the
incubator could bind the centrifuge's row), and the task, log and status rows then
land on another device. Do not rely on it. When your database's
`device_types.category` differs from the ExNode Type name, add the mapping to
`CATEGORY_SYNONYMS` in `core/database.py`, which ships empty for a lab to fill (and the two UI maps, see
`docs/AGENT_ZERO_CODE_EXNODE.md`) so the category-filtered pass matches.

If no device is found at all, `create_task()` returns `None` (no-op, no exception).

---

## Log Manager

**Class:** `execution_node.core.LogManager`  
**File:** `src/execution_node/core/log_manager.py`

Writes structured execution events to the `device_logs` table.

### Usage

```python
from execution_node.core.log_manager import LogManager

_LOG_MANAGER = LogManager(device_category="centrifuge", source_name="centrifuge_service")

_LOG_MANAGER.info("centrifuge.spin started", details=str(params), task_id=task_id)
_LOG_MANAGER.error("centrifuge.spin failed", details=str(exc), task_id=task_id)
_LOG_MANAGER.info("centrifuge.spin completed", task_id=task_id)
```

### Log levels

| Method | Level |
|--------|-------|
| `.info()` | `INFO` |
| `.warning()` | `WARNING` |
| `.error()` | `ERROR` |

### task_id linking

Pass the `task_id` returned by `TaskManager.create_task()` to every log call.
This links log entries to their parent task for traceable execution history in the UI.

If `task_id` is `None` (task creation failed or DB unavailable), logs are still written
without a task link — they remain visible in the Logs page filtered by device.

---

## _run_tracked helper pattern

All centrifuge service operations use the `_run_tracked()` helper which wires all three managers together.  
This is the **reference implementation** to copy when adding new ExNode types.

```python
def _run_tracked(*, name, task_type, parameters, fn):
    db_task_type = TASK_TYPE_MAP.get(task_type, "manual_command")

    # 1. Status: mark device state before operation begins
    if task_type == "initialize":
        _STATUS_MANAGER.ready()       # connecting phase
    else:
        _STATUS_MANAGER.operational() # executing

    # 2. Task: create DB record and mark running
    task_id = _TASK_MANAGER.create_task(name=name, task_type=db_task_type, ...)
    _TASK_MANAGER.mark_running(task_id)

    # 3. Log: record start
    _LOG_MANAGER.info(f"{name} started", details=str(parameters), task_id=task_id)

    try:
        result = fn()
    except Exception as exc:
        _TASK_MANAGER.mark_failed(task_id, str(exc))
        _LOG_MANAGER.error(f"{name} failed", details=str(exc), task_id=task_id)
        _STATUS_MANAGER.error()
        raise

    if result.get("success", True):
        _TASK_MANAGER.mark_completed(task_id)
        _LOG_MANAGER.info(f"{name} completed", task_id=task_id)
        if task_type in ("disconnect", "stop", "emergency_stop"):
            _STATUS_MANAGER.disconnected()
        else:
            _STATUS_MANAGER.idle()    # waiting for next command
    else:
        _TASK_MANAGER.mark_failed(task_id, str(result))
        _LOG_MANAGER.error(f"{name} failed", details=str(result), task_id=task_id)
        _STATUS_MANAGER.error()
    return result
```

Every service operation should call `_run_tracked()`. Never call the managers individually per operation.

---

## DatabaseManager per-category caching

`get_database_manager(device_category=..., source_name=...)` returns a manager
**cached per `(device_category, source_name)`**. One process can host several ExNodes
(e.g. centrifuge + incubator), and each needs its own manager
so its category-scoped `discover_device()` resolves the correct `devices.id`.

Previously this was a single **process-wide singleton** whose `device_category` /
`source_name` kwargs were honored only on the first call — every later caller got the
first-created manager regardless of kwargs. That let one ExNode's status write land on
another ExNode's `devices.status` row (e.g. an incubator `RUNNING→IDLE` overwriting the
centrifuge row) and made `device_logs.source` reflect whichever code path connected
first. Keying the cache by category removes that cross-device contamination.

The managers share connections: there is **one connection pool per database URL per
process**, so several cached managers pointing at the same database do not open
several pools. That keeps a node's connection use bounded (a database server's
connection limit is often shared with other applications), which is why an ExNode
never calls `create_engine` itself (see
`docs/DB_AND_PERSISTENCE.md`).

`set_database_manager(mgr)` injects a single manager for all callers (test hook);
`set_database_manager(None)` clears the override **and** the per-category cache, so the
next `get_database_manager()` rebuilds managers on demand.

---

## Status Manager

**Class:** `execution_node.core.StatusManager`
**File:** `src/execution_node/core/status_manager.py`

Syncs the device execution state to the `devices.status` column in the DB.

### Status values

| Constant | DB value | Meaning | Set when |
|----------|----------|---------|----------|
| `READY` | `ready` | Device registered, driver not initialised | API startup |
| `IDLE` | `idle` | Driver initialised, waiting for commands | after `initialize()` / after any op completes |
| `OPERATIONAL` | `operational` | Actively executing an operation | start of any op |
| `DISCONNECTED` | `offline` | Driver explicitly stopped, hardware released | after `disconnect()` / `stop()` / `emergency_stop()` |
| `ERROR` | `error` | Fault condition, operator attention needed | on any unhandled exception |

`01_example_schema.sql` constraint:
```sql
CONSTRAINT valid_device_status CHECK (
  status IN ('ready', 'idle', 'operational', 'disconnected', 'error', 'maintenance', 'offline')
)
```

`DB_STATUS_DISCONNECTED` is `offline`, a value the shipped schema accepts and that
status vocabularies stricter than it (some reject `disconnected`) also accept. If
your database uses different words, change the constants, not the call sites. Write status only through the `DB_STATUS_*`
constants (`core/constants.py`) and `StatusManager`.

> If the live DB rejects a value you will see a `WARNING: update_device_status failed` line in the API log.
> The manager is best-effort — a rejected status never crashes the operation.

### Usage in service layer

```python
from execution_node.core.status_manager import StatusManager

_STATUS_MANAGER = StatusManager(device_category="centrifuge", source_name="centrifuge_service")

_STATUS_MANAGER.ready()          # API startup / connecting phase
_STATUS_MANAGER.operational()    # op is executing
_STATUS_MANAGER.idle()           # op completed successfully
_STATUS_MANAGER.disconnected()   # after disconnect/stop (writes 'offline')
_STATUS_MANAGER.error()          # on exception
```

The `_run_tracked()` helper wires this automatically for all centrifuge operations.

### Verification

```
GET /db/devices   → check devices[0].status field updates live
```

Status transitions during normal use:

```
API starts          → ready         (startup reset, no HW connected)
initialize begins   → ready         (connecting phase)
initialize done     → idle          (driver connected, waiting)
door_open begins    → operational   (executing)
door_open done      → idle          (waiting for next command)
spin begins         → operational   (executing)
spin done           → idle          (waiting for next command)
disconnect done     → offline       (hardware released)
any exception       → error         (fault, needs operator attention)
```

## Resource Manager (ExNode Type–scoped)

Some devices expose **named physical positions** (slots, buckets, transfer stations) where occupancy must be tracked and validated before unit operations. That logic lives in an **ExNode Type module** (not in `execution_node.core`): it may use the shared **`storage_locations`** table for persistence.

### Reference implementation: centrifuge

**Class:** `CentrifugeResourceManager`  
**File:** `src/execution_node/ex_node_types/centrifuge/resource_manager.py`

| Concern | Behavior |
|--------|----------|
| **Scope** | One manager instance per connected device (`device_id` from discovery). Created in `service.initialize` after a successful driver connect. |
| **Persistence** | Reads/writes `storage_locations` (`device_id`, `location_number`, `location_name`, `status`, occupancy fields per schema). If DB is unavailable, falls back to in-memory state (lost on restart). |
| **Canonical names** | `Transfer-Station`, `plate_1`, `plate_2`; must match `location_name` values seeded in the DB (see `db/04_bootstrap_centrifuge_resources.sql`). |
| **Validation** | Before `load_plate` / `unload_plate` / `spin_cycle`, the service calls `validate_*`; violations raise `ResourceConflictError`. |
| **Transitions** | After successful ops, `apply_load` / `apply_unload` update occupancy (and DB when connected). |
| **External APIs** | `occupy`, `release`, `force_set`, `reset_all` for orchestrators or robots updating state without running a full UO. |

### Wiring pattern (copy for a new ExNode Type)

1. Add `resource_manager.py` in your type package (or copy and rename `CentrifugeResourceManager`).
2. In **`initialize` / `connect`**, after `device_id` is known:  
   `_RESOURCE_MANAGER = YourResourceManager(device_id=device_id)`.
3. In **unit operations** that move material, call **validate** before the driver and **apply** after success (see `centrifuge/service.py` for `load_plate`, `unload_plate`, `spin_cycle`).
4. Expose **REST** routes for diagnostics and external updates if needed (centrifuge: resources listing and occupy/release under `/centrifuge/...`).
5. The manager **self-seeds** its `storage_locations` rows on connect (see the persistence contract below), so **no manual seed step is required** for it to work. Still ship an idempotent bootstrap SQL file under `db/` (pattern: `db/04_bootstrap_centrifuge_resources.sql`) for optional out-of-band provisioning — its `location_number` / `location_name` values **must** match your `DEFAULT_RESOURCES` constants. To apply it manually (e.g. to pre-provision a fresh DB):  
   `docker exec -i exnode_db psql -U exnode -d exnode < db/04_bootstrap_centrifuge_resources.sql`  
   Adjust the `WHERE dt.name = 'MyCentrifuge'` filter in that file if your `device_types.name` differs.

### Persistence contract (every resource manager)

For consistency across ExNodes, a resource manager that persists to `storage_locations` **must**:

- **Self-seed on connect.** For each entry in `DEFAULT_RESOURCES`, run
  `INSERT INTO storage_locations (device_id, location_number, location_name, status) VALUES (…, 'available') ON CONFLICT (device_id, location_number) DO NOTHING`.
  It is idempotent — creates missing rows, never touches an existing row's occupancy/reservation — so occupancy always has a row to persist to and no manual seed step is needed. (`storage_locations` has `UNIQUE(device_id, location_number)`, the `ON CONFLICT` target.)
- **Keep `DEFAULT_RESOURCES` and the bootstrap `.sql` identical** (`location_number` + `location_name`).
- **Check the rowcount on persist.** After an occupancy `UPDATE`, if `result.rowcount == 0` (no matching row) log a warning — never silently lose a write.
- **Write the correctly-typed column.** `storage_locations.plate_id` is `INTEGER`, `plate_barcode` is `TEXT`: route an integer plate id → `plate_id`, a string barcode/identifier → `plate_barcode` (leave `plate_id` NULL), an empty slot → both NULL. **Never write a string into `plate_id`.**
- **Degrade to in-memory on a genuine DB error** (e.g. unreachable) rather than failing the connect.
- **Refresh before validation that gates a physical action**, for any manager that *reads* its state back out of `storage_locations`. (A write-only mirror, one that never `SELECT`s, is exempt: it has nothing to refresh *from*.) Provide `refresh_from_db() -> bool` and call it at the top of each such `validate_*`. In-memory state remains authoritative for **reads** (`/status` is polled every few seconds and must not put a query on the database per poll), but the hydrate must not happen *only* in `__init__`. The manager is constructed once per `service.initialize()`, so a plate another ExNode placed and recorded **during** a session stays invisible until the next connect, and cross-ExNode handoff works only if the handoff precedes connect. A transfer robot placing a plate on the centrifuge's `Transfer-Station` is the normal case. Make it **best-effort**: return a bool and never raise, so a database blip cannot block an operation the last known state can still judge. Skip the refresh where the validator has nothing to validate (an unreserved open, an empty close) so those paths pay nothing.
- **Fetch outside the lock, apply inside.** Split the hydrate into `_fetch_rows()` (query, no locking) and `_apply_rows(rows)` (copy into `_state`, caller holds the lock). Holding the lock across a round-trip blocks every other reader.
- **A persisted `unknown` must survive the refresh path**, not only the `__init__` path. Normalising it to `available` on refresh converts "nobody has looked" into "confirmed empty".

**Fullest reference:** `src/execution_node/ex_node_types/incubator/resource_manager.py` implements all of the above (`_ensure_resources_seeded`, the `_persist` rowcount check, `_occupancy_columns`, and `refresh_from_db` with the `_fetch_rows`/`_apply_rows` split). The centrifuge's manager self-seeds as well and also refreshes before its gating validators.

### UI and global DB API

- **Resources page** uses **`GET /db/resources`** to list rows from **`storage_locations`** (scoped to devices connected to this PC, with a global fallback if discovery finds no PC).
- Centrifuge **status** includes `resources` when `_RESOURCE_MANAGER` is active (`GET /centrifuge/status` / global `/status`).

### Related docs

- **`docs/DB_AND_PERSISTENCE.md`** — `storage_locations` (DBC-4) and device-specific persistence.
- **`templates/README.md`** — optional `resource_manager.py` in the ExNode template layout.

---

## Sensor Manager (Optional)

**Class:** `execution_node.core.sensor_manager.SensorManager`
**File:** `src/execution_node/core/sensor_manager.py`

Polls one sensor stream on a background daemon thread at P3. Opt in only when the
device produces readings that must **stream continuously**; an on-demand `read_*`
UO is usually enough. Used by `incubator`.

Two jobs, and the second is the one people forget:

1. **Fill the cache** so `/status` never touches hardware. That is what lets a UI
   poll every two seconds against a device on a 9600-baud line.
2. **Notice the device died.** An incubation runs for hours with no traffic, so a
   dead link would otherwise leave the node answering READY indefinitely.

### Composing one

```python
_SENSOR_MANAGER = SensorManager(
    name="<category>_sensor",              # thread name + default log message
    read=_read_telemetry,                  # runs ON the executor, returns the reading
    schedule=SensorSchedule(
        poll_interval_s=10.0,
        read_timeout_s=2.0,                # short: exceeding it means "busy", not "broken"
        failure_threshold=3,               # consecutive REAL failures before loss
        publish_every=6,                   # publish every 6th reading (None = never)
        reset_failures_on_loss=True,       # see below
    ),
    log_manager=LogManager(device_category=..., source_name="<category>_sensor"),
    logging_policy=SensorLogging(...),     # optional; keeps an existing log line
    hooks=SensorHooks(                     # all optional
        should_read=_sensor_gate,
        on_reading=_on_sensor_reading,
        on_connection_lost=_trigger_watchdog_reconnect,
        publish=_publish_sensor_reading,
    ),
)
```

`start()` is idempotent. Instantiate inside `initialize()` (or lazily on first
start), never at import time.

### Four decisions that are safety-relevant

These exist because two devices needed opposite answers, and getting one wrong is
silent. Copying a stream without deciding them is the mistake to avoid.

| Decision | Field | Why it matters |
|---|---|---|
| Does a P0 stop wait for the thread? | `stop(join=False)` | An E-stop must not wait on a P3 read. Pass `join=False` from any emergency path. |
| Does a skip forget counted failures? | `ReadDecision.SKIP` vs `SKIP_AND_RESET` | Return `SKIP_AND_RESET` only when you know why a read would fail and it is not the link (e.g. motion holds the hardware). Otherwise failures carry across the skip and one more can declare the link dead. |
| How eagerly is recovery retried? | `reset_failures_on_loss` | `True` re-arms (needs the full threshold again) — quieter. `False` retries on the very next failure — better when recovery has to fight for the connection. |
| Does every failed read write a DB row? | `SensorLogging.log_failures` | At a 1 s poll, an hour of downtime is thousands of near-identical rows. A 10 s poll can afford them. |

### Busy vs broken

Classified by exception **type**, which is race-free where inspecting shared state
afterwards would not be:

- `TimeoutError` — the read never ran; the executor is mid-operation. Says nothing
  about the link, so it does **not** count toward connection loss.
- anything else — the read reached the driver and the driver raised. That counts.

### Related docs

- **`docs/SENSOR_PIPELINE.md`** — the full pipeline, MQTT publishing, wire format.
- **`docs/PRIORITY_AND_SAFETY.md`** — why P3 must never block, and the E-stop rule.

