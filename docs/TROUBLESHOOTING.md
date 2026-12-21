# Troubleshooting Guide
> ExNodeFactory Documentation

This document captures common issues encountered during development and deployment, along with their solutions.

---

## Table of Contents

1. [API and Service Issues](#api-and-service-issues)
   - [Connect/initialize or unit operations time out: check hardware](#connectinitialize-or-unit-operations-time-out-check-hardware)
2. [Incubator Issues](#incubator-issues)
   - [An operation is refused as "not supported by the connected driver"](#an-operation-is-refused-as-not-supported-by-the-connected-driver)
3. [Database Issues](#database-issues)
4. [Docker Issues](#docker-issues)
5. [Prefect Issues](#prefect-issues)
6. [Python Environment Issues](#python-environment-issues)
7. [Tasks and Logs Issues](#tasks-and-logs-issues)

---

## API and Service Issues

### Error: `GET /api/ready` returns 404

**Symptoms:**
- Request to `http://localhost:8881/api/ready` returns 404
- Agent appears "down" even though API process is running

**Root Cause:**
- Global health endpoints are top-level, not under `/api`

**Solution:**
Use:
- `GET http://localhost:8881/ready`
- `GET http://localhost:8881/status`

instead of:
- `GET http://localhost:8881/api/ready`

**Prevention:**
- The API itself has no `/api` prefix for any route: ExNode routes are `/{exnode}/...` and DB routes are `/db/...`. The `/api/...` form exists only through the UI dev server or nginx proxy, which strips `/api` before forwarding (see `docs/ADAPTERS.md`, "Standard Endpoints").
- Use `/ready` and `/status` for process health checks.

---

### Error: UI not reachable on `http://localhost:8880`

**Symptoms:**
- Browser shows connection refused for `localhost:8880`
- API may still be running on `:8881`

**Root Cause:**
- UI container/service is not running
- Docker engine is down or failed to start containers

**Solution:**
1. Start Docker Desktop and wait until it is fully ready.
2. Start/recreate UI service:
   ```powershell
   docker compose up -d --force-recreate ui
   ```
3. Verify:
   ```powershell
   docker ps
   ```
   Ensure `exnode_ui` is running and `8880` is exposed.

---

### Error: "Internal Server Error" on status endpoint

**Symptoms:**
- `/centrifuge/status` returns 500 Internal Server Error
- Works after connecting but fails initially

**Root Cause:**
- Status handler trying to create driver when it doesn't exist

**Solution:**

Update service layer to return graceful response when driver is None:

```python
def get_status() -> Dict[str, Any]:
    # If no driver, return disconnected status
    if _DRIVER is None:
        return {
            "state": STATE_DISCONNECTED,
            "state_text": "DISCONNECTED",
            "profile": None,
            "last_error": None,
            "is_ready": False,
        }
    # ... rest of implementation
```

**Prevention:**
- Always check if driver exists before accessing it
- Status queries should NEVER instantiate drivers
- Return meaningful "not initialized" responses

---

### Error: "Executor call timed out"

**Symptoms:**
- Operations hang and timeout
- No errors in logs, just timeout

**Root Cause:**
- Executor thread not started
- Task queued but no thread processing the queue

**Solution:**

Ensure executor is started in API lifespan:

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    from execution_node.core.executor import get_executor
    executor = get_executor()
    executor.start()  # <-- CRITICAL
    yield
    executor.stop()
```

**Prevention:**
- Add executor startup to API initialization
- Log when executor starts/stops
- Add health check for executor status

---

### Connect/initialize or unit operations time out: check hardware

**Symptoms:**
- Connect/initialize step times out
- Unit operations (e.g. spin, door open, load plate) time out
- Executor is running and other causes (e.g. DB discovery) are ruled out

**Possible cause:** Hardware or connection issue (device not responding, loose cable, power, or driver-level problem).

**Step: Rule out hardware before digging into software**

1. **Check physical connections and power**
   - Device is powered on and not in fault/error state
   - USB, serial, or Ethernet cable is firmly connected at both ends
   - If using a hub or adapter, try a different port or direct connection
   - For COM/serial: confirm the correct port in Device Manager (Windows) or equivalent

2. **Verify hardware with vendor or other software**
   - Use the **vendor’s official software** (e.g. the device's desktop app or utility) to connect and run a simple operation. If it also fails or times out, the issue is likely hardware or driver/firmware, not the ExNode.
   - If available, run any **diagnostic or self-test** from the device or vendor tool.

3. **Manual check**
   - If the device has a local UI or keypad, try a minimal action (e.g. open door, home) and confirm the device responds. If it does not respond, the problem is at the device or connection.

4. **Then retry ExNode**
   - After resolving connection/power or confirming the device works with vendor software, restart the ExNode API if needed and try connect/initialize again.

**Prevention:**
- Document the expected connection (cable type, port, power) for each device
- Add a pre-check or status query that fails fast when the device is unreachable

---

### Error: "Database connection failed" (Warning)

**Symptoms:**
- API starts but shows database warning
- `db_connected: false` in ready status

**Root Cause:**
- PostgreSQL not running
- Incorrect DATABASE_URL
- Docker containers not started

**Solution:**

1. **Start Docker services:**
   ```powershell
   docker compose up -d db
   ```

2. **Verify connection:**
   ```powershell
   $env:DATABASE_URL = "postgresql://exnode:exnode_dev@localhost:5432/exnode"
   ```

3. **Check Docker status:**
   ```powershell
   docker ps
   ```

**Note:** The API will start without database - this is intentional for development. Database features will be unavailable.

---

## Incubator Issues

### An operation is refused as "not supported by the connected driver"

**Symptom.** `POST /incubator/open_drawer` (or `stop_temperature_control`, ...)
returns HTTP 200 with `success: false, recoverable: true` and a message naming
the supported set.

**This is the capability guard, working.** One ExNode Type serves every
incubator model, so `UNIT_OPERATIONS` is what the type can do, and a driver for
a machine that lacks part of it lists the exceptions in its
`UNSUPPORTED_OPERATIONS`. The service enforces them for every caller. The
shipped `PLR_inheco` and `mock` drivers support every operation, so you see
this once you add a driver that declares exceptions.

Ask the node what it can do:

```bash
curl -s localhost:8881/incubator/status | python3 -c \
  "import json,sys; print(json.load(sys.stdin)['supported_operations'])"
```

Disconnected, `/status` has no driver to speak for. Ask what a DEVICE can do
instead, resolved from its row, no hardware needed:

```bash
curl -s "localhost:8881/incubator/capabilities?device_id=7"
```

`"supported_operations": null` there means the device type is not in
`DEVICE_TYPE_DRIVERS` (`incubator/drivers/__init__.py`), so the node cannot tell
which machine the row describes, and the GUI then shows every control rather
than hiding them. Check `device_types.name` and `configuration.driver` on the
row.

See `docs/UNIT_OPERATIONS.md` → "Per-driver capabilities". If an operation you
expect is missing, check that driver's `UNSUPPORTED_OPERATIONS`.

---

## Database Issues

### Devices not discovered (empty /db/devices)

**Symptoms:**
- API returns `{"devices": [], "pc_id": null}`
- Database is connected but no devices found

**Root Cause (in priority order):**
1. Missing PC IP address in `device_ip_addresses` table
2. PC `is_active = FALSE` in `network_pcs`
3. Device `is_active = FALSE` or `connection_status != 'active'`
4. No matching IP for current PC

**Solution:**

1. **Check PC has IP address registered:**
   ```sql
   SELECT * FROM device_ip_addresses WHERE device_type = 'pc';
   ```

2. **Check your IP matches:**
   ```bash
   curl http://localhost:8881/db/discovery
   # Returns: {"local_ips": ["X.X.X.X"], ...}   (your PC's addresses)
   ```

3. **Add IP if missing:**
   ```sql
   INSERT INTO device_ip_addresses (device_type, device_id, ip_address, network_type, is_primary)
   VALUES ('pc', <pc_id>, 'X.X.X.X'::inet, 'lan', TRUE);   -- your PC's address
   ```

4. **Check connection is active:**
   ```sql
   SELECT * FROM pc_device_connections WHERE connection_status = 'active';
   ```

---

### Wrong driver selected

**Symptoms:**
- API uses 'mock' driver when it should use 'PLR_inheco'
- Driver doesn't match device type

**Root Cause:**
The driver is chosen in this order: an explicit `driver` in the connect request,
then `devices.configuration.driver` on the device row, then `mock` (with a
WARNING in the API log). Nothing maps a device type name to a driver any more.
So a mock means one of:
- The device row sets no `configuration.driver` (a row created by
  `POST /db/bootstrap` never does).
- The connect bound a different device row than you expected (check
  `session_device_id` in `GET /{exnode}/ready`).

A connect that fails because **the database refused the read** (no database,
the query failed, or no such row) is a different case: it must refuse with a
"device config unreadable" message, never connect the mock. If you see a mock
after a database error, that is a bug in the type's connect; see
`docs/DB_AND_PERSISTENCE.md`, "The mock fallback".

**Solution:**

1. **Check the row's driver:**
   ```sql
   SELECT d.id, d.name, dt.name AS device_type, d.configuration->>'driver' AS driver
   FROM devices d
   JOIN device_types dt ON d.device_type_id = dt.id;
   ```

2. **Set the driver on the row** (it must match a `register_driver()` name):
   ```sql
   UPDATE devices
   SET configuration = jsonb_set(
       COALESCE(configuration, '{}'::jsonb), '{driver}', to_jsonb('PLR_inheco'::text))
   WHERE name = 'scila';
   ```

---

### Schema not found / Tables missing

**Symptoms:**
- Queries fail with "relation does not exist"
- Database connects but operations fail

**Root Cause:**
- Database initialized but schema not applied
- Using wrong database

**Solution:**

1. **Apply schema:**
   ```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/01_example_schema.sql
   ```

2. **Seed data:**
   ```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/03_centrifuge_seed.sql
   ```

---

### Error: `422 Unprocessable Entity` on `door_close`

**Symptoms:**
- UI call to `/api/<exnode>/door_close` returns `422`

**Root Cause:**
- The endpoint expects a JSON request body (`BaseUnitOpRequest`), but client sent no body.

**Solution:**
Send an explicit empty JSON payload:

```bash
curl -X POST http://localhost:8881/centrifuge/door_close \
  -H "Content-Type: application/json" \
  -d '{}'
```

**Prevention:**
- For POST endpoints backed by `BaseUnitOpRequest`, always send JSON (`{}` minimum).

---

### Quick Bootstrap for Testing

If you don't have seed data, use the bootstrap endpoint:

```bash
curl -X POST http://localhost:8881/db/bootstrap \
  -H "Content-Type: application/json" \
  -d '{
    "pc_name": "my-pc",
    "device_name": "centrifuge-1",
    "device_type_name": "Centrifuge",
    "device_type_category": "centrifuge"
  }'
```

This creates minimal entries for a **mock** device: bootstrap writes no
`configuration.driver`, and `device_type_category` has a default that may not
be your device's category, so pass it. Not for
production use; register a real device with a seed file that sets the driver.

---

## Docker Issues

### Error: "unable to get image... open //./pipe/dockerDesktopLinuxEngine"

**Symptoms:**
- Docker commands fail immediately
- Cannot start containers

**Root Cause:**
- Docker Desktop not running

**Solution:**
1. Start Docker Desktop application
2. Wait for it to fully initialize (whale icon stops animating)
3. Retry docker commands

---

### Error: `request returned 500 Internal Server Error ... //./pipe/dockerDesktopLinuxEngine/_ping`

**Symptoms:**
- `docker compose build` fails with 500 from Docker pipe endpoint
- Builds may fail after long download/install steps

**Root Cause:**
- Docker Desktop engine is unhealthy/restarting
- Named pipe endpoint is reachable but daemon is not stable

**Solution:**
1. Restart Docker Desktop.
2. Wait for engine to become healthy.
3. Re-run build:
   ```powershell
   docker compose build --no-cache prefect_worker
   docker compose up -d --force-recreate prefect_worker
   ```

**Prevention:**
- Avoid launching multiple long docker builds in parallel.
- If pipe/API errors appear, restart Docker Desktop before retrying.

---

## Prefect Issues

### Issue: A centrifuge deployment is missing

**Symptoms:**
- Prefect UI does not show both `centrifuge-spin-cycle` and `centrifuge-quick-spin`

**Root Cause:**
- Running `exnode_prefect` container is using a stale image/flow file.

**Solution:**
Rebuild and force recreate the Prefect service:

```bash
docker compose up -d --build --force-recreate prefect_worker
docker logs exnode_prefect --tail 120
```

Expected logs include both deployments from `flows/centrifuge_spin_flow.py`.

---

### Issue: Missing `device_tag:*` in deployment tags

**Symptoms:**
- Prefect deployments only show generic tags (for example `centrifuge`)
- No `device_tag:<id>` tag for filtering

**Root Cause:**
- Startup tag discovery did not inject `device_tag:<id>`, or fallback not defined.

**Solution:**
- Ensure flow tag builder includes:
  - `device_tag:<id>` when device ID is available
  - fallback `device_tag:xx` when not available
- Rebuild/recreate `prefect_worker` after flow changes.

---

### Error: "port is already allocated"

**Symptoms:**
- Container fails to start
- Port binding error in logs

**Root Cause:**
- Another process using the same port
- Previous container not properly stopped

**Solution:**

1. **Find process using port:**
   ```powershell
   netstat -ano | findstr :8881
   taskkill /PID <pid> /F
   ```

2. **Stop all containers:**
   ```powershell
   docker compose down
   docker compose up -d
   ```

---

## Python Environment Issues

### Error: "ModuleNotFoundError: No module named 'execution_node'"

**Symptoms:**
- Tests or scripts fail to import the package
- Works in one Python but not another

**Root Cause:**
- Package not installed in the Python environment you are running

**Solution:**
```bash
uv sync --extra api --extra db    # then run commands with `uv run ...`
# or, in a manually created venv:
pip install -e .
```

**Prevention:**
- Run the API and tests through `uv run`, so they always use the project's `.venv`

---

### Package requires different Python version

**Symptoms:**
- `ERROR: Package requires a different Python: 3.9.x not in '>=3.10'`

**Root Cause:**
- The interpreter is older than the project's floor (`requires-python = ">=3.10"` in `pyproject.toml`)

**Solution:**
- Use Python 3.10 or newer. `uv sync` picks or downloads a matching interpreter for you.

---

### Import errors after package changes

**Symptoms:**
- `ImportError` for classes that should exist
- Works in tests but fails at runtime

**Root Cause:**
- __init__.py not exporting new classes
- Package not reinstalled after changes

**Solution:**

1. **Check exports in __init__.py:**
   ```python
   __all__ = ["DisconnectRequest", "StopRequest", ...]
   ```

2. **Reinstall package:**
   ```powershell
   pip install -e .
   ```

---

## Best Practices

### Before Reporting an Issue

1. Check this troubleshooting guide
2. Verify the API runs in the environment you installed into (`uv run ...`)
3. Check for stale processes
4. Verify Docker is running (if needed)
5. Check API logs for detailed errors

---

## Tasks and Logs Issues

### Tasks not appearing in UI after running operations

**Symptoms:**
- `/db/tasks?device_id=<id>` returns empty list
- API terminal shows: `WARNING:execution_node.core.database:create_task failed ... violates check constraint "valid_task_type"`

**Root cause:**
The `tasks.type` column has a CHECK constraint. The service layer was using values like
`"initialize"`, `"unit_operation"` etc. that are not in the live DB's allowed list.

**Allowed values (live DB):**
```
manual_command   — device commands from UI/CLI
movement         — positioning operations
transfer         — plate/sample transfers
```

**Fix:**
Define `TASK_TYPE_MAP` in your type's `constants.py`, mapping internal op names to allowed DB values. An op missing from the map is filed as `manual_command`; a mapped value outside `VALID_TASK_TYPES` raises.

```python
TASK_TYPE_MAP = {
    "initialize":    "manual_command",
    "home":          "movement",
    "park":          "movement",
    "door_open":     "manual_command",
    "door_close":    "manual_command",
    "load_plate":    "movement",
    "unload_plate":  "movement",
    "spin":          "manual_command",
    "stop":          "manual_command",
}
db_task_type = TASK_TYPE_MAP.get(task_type, "manual_command")
```

**Prevention:**
Always surface DB errors from `create_task()` — never use bare `except: pass`.
See `DatabaseManager.create_task()` for the `_log.warning(...)` pattern.

---

### Tasks not appearing — no WARNING in logs either

**Symptoms:**
- No tasks, no warnings
- `/db/discovery` returns `device_id: null`

**Root cause:**
`DatabaseManager.discover_device()` could not match the local PC's IP to a device in the DB.
This happens when:
- The `device_category` filter doesn't match the `device_types.category` in the DB
  (e.g. ExNode Type `"incubator"` vs a database category `"climate_control"`)
- The PC IP is not in `device_ip_addresses`
- `pc_device_connections.connection_status` is not `'active'`

**The any-device fallback is a hazard, not a fix.** If the category-filtered
query returns nothing, `discover_device()` retries without the category filter
and binds the lowest device id on this PC. On a PC with several devices that can
be the wrong one (an incubator can come up with another device's panel),
and its tasks, logs and status then land on another device's rows. If you see
this line, the category mapping is missing:
```
Discovery: no category='centrifuge' match for IP x.x.x.x – trying any active device
```

**Fix:**
- Set the `DEVICE_CATEGORY` in the type's `constants.py` to the value your
  `device_types.category` uses, or, when your database's word differs from the ExNode
  Type name, add the mapping to `CATEGORY_SYNONYMS` in `core/database.py` (and to
  `dbCategoryToExnodeName` in `ui/src/lib/exnodeTypes.ts` and
  `EXNODE_DEVICE_CATEGORIES` in `ui/src/lib/exnodeDeviceCategories.ts`).
- Connect with an explicit `device_id` when a PC hosts several devices.

If discovery still fails, check:
```
GET /db/discovery   → should show device_id and pc_id (not null)
GET /db/devices     → should list at least one device for this PC
```

**Prevention:**
Register the PC IP in `device_ip_addresses` with `device_type='pc'` and ensure
`pc_device_connections.connection_status = 'active'`.

---

### Logs appear but task_id is null

**Symptoms:**
- Logs visible in UI with `task_id: null`
- Tasks table is empty or tasks created after the logs

**Root cause:**
Logs are written before `create_task()` succeeds, or `create_task()` fails silently and
returns `None` which is then passed as `task_id` to `log_event()`.

**Fix:**
The `_run_tracked()` helper in the centrifuge service correctly sequences:
1. `create_task()` → get `task_id`
2. `mark_running(task_id)`
3. `log_event(..., task_id=task_id)` — passes the real ID

Logs written before a task ID is available (e.g. during earlier failed attempts) will
have `task_id: null` permanently — this is expected and not an error.

---

### Device status update fails silently / stays `operational` after restart

**Symptoms:**
- API terminal shows: `WARNING: update_device_status failed ... violates check constraint "valid_device_status"`
- Device status in UI never changes from `operational`

**Root cause:**
`devices.status` carries a `valid_device_status` CHECK constraint that rejects any
value outside the allowed set, and the set differs between databases:

- `db/01_example_schema.sql` allows:
  ```sql
  CHECK (status IN ('ready', 'idle', 'operational', 'disconnected', 'error', 'maintenance', 'offline'))
  ```
- Your own database may use a stricter vocabulary (some reject `'disconnected'`).

So the core writes only values that are widely accepted: `ready`, `idle`, `operational`,
`offline` and `error`, through the `DB_STATUS_*` constants in `core/constants.py`
and `StatusManager`. A disconnected device is written as `'offline'`. Compare with
`\d devices` if a value still fails.

**DO NOT USE:** `'disconnected'`, `'connecting'`, `'busy'`, or any literal string; use the constants.

**StatusManager convenience methods:**
```python
_STATUS_MANAGER.ready()         # API startup
_STATUS_MANAGER.idle()          # after initialize / after op completes
_STATUS_MANAGER.operational()   # while executing an op
_STATUS_MANAGER.disconnected()  # after disconnect/stop (writes 'offline')
_STATUS_MANAGER.error()         # on exception
```

**Expected status flow:**
```
API starts          → ready
initialize begins   → ready        (connecting phase)
initialize done     → idle
any op begins       → operational
any op done         → idle
disconnect done     → offline
any exception       → error
```

---

### Adding New Troubleshooting Entries

When you solve a new issue:

1. **Document the problem:**
   - Exact error message
   - Symptoms
   - When it occurs

2. **Document the root cause:**
   - Why it happened
   - What was missing/wrong

3. **Document the solution:**
   - Step-by-step fix
   - Code changes if any

4. **Document prevention:**
   - How to avoid in future
   - Tests or checks to add

5. **Update cursor.rules if it's a pattern issue**
