# Persistence and DB Design
> ExNodeFactory Documentation

The DB stores:
- device registry
- ExNode instance definitions
- execution records (tasks, logs)
- storage history

The DB does NOT store:
- live connections
- transient device handles
- executor thread state

Schemas must be:
- portable
- append-friendly
- exportable to LIMS or orchestration layers

ExNode instantiation is driven by database configuration, which binds
logical ExNode Types to concrete devices, ports, and network endpoints.

---

## Your Lab's Database, and Optional Extra Ones

**One database is all an ExNode needs: your lab's.** Point `DATABASE_URL` at it
and everything lives there: devices, device types, PCs, storage locations,
tasks, logs, and any tables your ExNode Types add. A development checkout builds
it from `db/01_example_schema.sql` and the seed files. Nothing else is required,
whatever devices your lab runs.

**There is one connection pool per database URL per process,** shared by every
manager that points at that URL (5 connections plus 5 overflow). A database
server's connection limit is often shared with other applications, and a pool
per manager would multiply a node's use of it. Get every handle from
`get_database_manager(device_category=..., source_name=...)` (or the catalogue
accessor below). Never call `create_engine` in an ExNode, and hold a
connection only inside `with engine.connect()`.

**Each kind of data has an accessor, and callers never pick a database.** They
call the accessor for the kind of data they want, and the deployment's settings
decide where it lands. Managers are cached by (`device_category`,
`source_name`), so the accessors stay distinct even when they all point at the
same database; sharing a key would hand two callers one connection.

### Optional: reading plates from your lab's own catalogue

If your lab already keeps a plate and labware catalogue in another database, the
core can read plates and labware from it instead of from this node's own
`plates` and `labware_types` tables. It is off by default, and an unset variable
falls back to `DATABASE_URL`, so a lab without such a catalogue sets nothing.

| Variable | Optional database for | Accessor |
|----------|-----------------------|----------|
| `IMAGE_DATABASE_URL` | a plate and labware catalogue your lab already maintains | `get_catalogue_database()` |

Devices, PCs, storage locations, tasks and logs always stay in the
`DATABASE_URL` database.

**The catalogue accessor returns a flag as well as a manager,** because the two
possible schemas differ: this repo's `labware_types` keys on `id`, an external
`labware` table on `labware_id`. A caller has to know which one it is reading.

**Nothing may be joined across separate databases.** PostgreSQL cannot
foreign-key or join between them, which is why `storage_locations.plate_id` is
a plain integer with no foreign key. With a separate catalogue, deleting a plate
there does not clear the location that holds it, and code that needs a location
and its plate together reads each from its own database.

---

## Schema vs Seeding

The database layer is organized into three distinct components:

| Component | Purpose | Portability |
|-----------|---------|-------------|
| **Physical Schema** | Table definitions, constraints, indexes | Universal |
| **Ontology Layer** | Semantic views mapping to ExNodeFactory concepts | Adaptable per schema |
| **Seed Data** | Device types, devices, network config | **Deployment-specific** |

### Physical Schema

Generic table structures that support the seven database capabilities (DBC-1 through DBC-7).
See `db/01_example_schema.sql` for a minimal reference implementation.

### Ontology Layer

SQL views that map physical tables to ExNodeFactory semantic concepts (devices, nodes, resources).
See `db/02_example_ontology.sql` for a reference implementation.

### Seed Data (Deployment-Specific)


#### Placeholder addresses must be un-matchable

Any IP a seed ships **un-edited** must be one that cannot belong to a real host:

| Purpose | Use | Why |
|---|---|---|
| LAN / host address | `192.0.2.x` (also `198.51.100.x`, `203.0.113.x`) | RFC 5737 TEST-NET-1 — reserved for documentation, never assigned |
| Tailscale | `100.64.0.0` | the CGNAT block's network address; never a valid host |
| Hostname | a visibly fake sentinel, e.g. `TODO-DEVICE-HOST` | cannot be mistaken for a real machine name |

**Never ship `192.168.x.x`, `10.x.x.x`, or a real machine's address as a placeholder.**

The reason is discovery's failure mode, not tidiness. A node resolves its own
`device_id` by matching its local IPs against `device_ip_addresses` (see **PC
Discovery and Device Resolution** below). A placeholder that happens to be some
*other* machine's address resolves the **wrong device** — and nothing raises,
because the task, log and status managers are all best-effort. The node drives
its hardware correctly while the dashboard stays empty, which is the worst kind
of wrong because it looks like it is working. An address that cannot match fails
loudly instead. This also keeps real lab addressing out of the repository.

> **Seeding is always ExNodeFactory/deployment-specific.**

Each laboratory deployment has unique:
- Device types (centrifuges, imagers, robots, incubators)
- Physical devices with serial numbers and locations
- Network PCs and IP configurations
- PC-to-device connection mappings

Seed files are **not portable** between deployments. Each ExNodeFactory instance
must create seed data matching its physical laboratory configuration.

Example seed structure (from `db/03_centrifuge_seed.sql`):
```sql
-- 1. Device types (what kinds of devices exist)
-- NOTE: category is the actual DB value the ExNode Type discovers by
-- ('centrifuge' for the centrifuge, 'incubator' for the incubator).
INSERT INTO device_types (name, category, vendor, ...) VALUES
('MyCentrifuge', 'centrifuge', 'Example Vendor', ...);

-- 2. Network PCs (hosts running ExNodeFactory)
INSERT INTO network_pcs (computer_name, location, ...) VALUES
('lab-pc-1', 'TODO: lab location', ...);

-- 3. IP addresses (for discovery): this PC's address
INSERT INTO device_ip_addresses (device_type, device_id, ip_address, ...) VALUES
('pc', 1, '192.0.2.100', ...);   -- TODO: this host's LAN IP

-- 4. Devices (physical instruments); configuration.driver is required
INSERT INTO devices (name, device_type_id, serial_number, configuration, ...) VALUES
('centrifuge-1', 1, 'SN-CENTRIFUGE-001', '{"driver": "mock", "profile": "default"}', ...);

-- 5. PC-device connections (which PC controls which device)
INSERT INTO pc_device_connections (pc_id, device_id, connection_type, connection_status, ...) VALUES
(1, 1, 'Ethernet', 'active', ...);
```

### Discovery: Current PC and Connected Devices

The adapter resolves **which devices are connected to the current PC** as follows:

1. **Current PC by IP**  
   The API gets this machine’s local IPv4 addresses (e.g. via `get_local_ip_addresses()`).  
   It finds the PC row by matching:
   - `device_ip_addresses.device_type = 'pc'`
   - `device_ip_addresses.device_id = network_pcs.id`
   - `device_ip_addresses.ip_address = <local_ip>`
   - `network_pcs.is_active = TRUE`

2. **Devices connected to that PC**  
   It then lists devices linked to that PC via **pc_device_connections**:
   - `pc_device_connections.pc_id = <resolved_pc_id>`
   - `pc_device_connections.device_id = devices.id`
   - `pc_device_connections.connection_status = 'active'`
   - `devices.is_active = TRUE`

So discovery is always: **current PC identified by its IP → devices from `pc_device_connections` for that PC.**

- **Core:** `DatabaseManager.discover_device()` in `src/execution_node/core/database.py` (single device for this ExNode type).
- **API:** `GET /db/devices` in `src/execution_node/api.py` (all devices for this PC).

### File Organization

```
db/
├── 01_example_schema.sql            # Physical schema (universal)
├── 02_example_ontology.sql          # Ontology views (adaptable)
├── 03_centrifuge_seed.sql            # Example centrifuge seed (customize per lab)
├── 04_bootstrap_centrifuge_resources.sql # Example centrifuge storage_locations seed
├── 09_inheco_scila_seed.sql          # Example Inheco SCILA incubator seed
├── 10_bootstrap_inheco_resources.sql # Example incubator storage_locations seed
├── 12_device_live_state.sql          # Additive DDL: live device state
├── 19_labware_types.sql              # Labware catalogue
├── 20_storage_labware.sql            # Labware held at a storage location
├── 21_plates.sql                     # Plates
│                                    # Numbering has gaps; that is fine.
└── [your_seed.sql]                  # Seed data (deployment-specific, not included)
```

Users must create their own seed files for their laboratory configuration.

### Device-specific tables

When a device type needs its own entities (e.g. centrifuge spin profiles,
liquid-handler tip racks), add the table to the database `DATABASE_URL` names,
in a numbered `db/NN_*.sql` file (below), and reference `devices(id)` as usual.
That is the normal case, and all a new type needs.

If `DATABASE_URL` points at a database other applications also read, a table
they read never gains columns from this repo without agreement with that
application's owners.

**Applying the DDL.** There is no migrations directory. Schema changes are
numbered files directly under `db/`, named `db/NN_<description>.sql` with the
next free number, written to be idempotent (`CREATE TABLE IF NOT EXISTS`,
`ADD COLUMN IF NOT EXISTS`) so they can be re-run against a database that
already has them.

**Example: using such a table from ExNode code:**

```python
from execution_node.core.database import get_database_manager
from sqlalchemy import text

db = get_database_manager(device_category="centrifuge", source_name="centrifuge_agent")
if db.engine:
    with db.engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, name, speed_rpm, duration_s FROM centrifuge_spin_profiles WHERE device_id = :did"),
            {"did": device_id},
        ).fetchall()
```

**When to use device-specific tables vs JSONB:**

- Use **new tables** when you need many rows per device, relations, or queries (e.g. list all profiles, filter by name).
- Use **`devices.configuration`** (JSONB) for small, device-level config (e.g. a single default profile name, connection settings).

### `storage_locations` (resources / DBC-4)

The physical schema includes **`storage_locations`** for per-device named positions (e.g. transfer station, rotor buckets). ExNode Types that track occupancy implement a **resource manager** (see **`docs/MANAGERS.md` → Resource Manager**) and align row semantics with code. Each location can reference an external plate/sample via `plate_id` (integer) and/or `plate_barcode` (string barcode identifier).

Per the **persistence contract** (`docs/MANAGERS.md` → Resource Manager → Persistence contract), every such manager **self-seeds** its rows on connect (`INSERT … ON CONFLICT (device_id, location_number) DO NOTHING`; the table has `UNIQUE(device_id, location_number)`), checks the `UPDATE` rowcount, and routes occupancy to the correctly-typed column — an **integer** plate id → `plate_id`, a **string** barcode/identifier → `plate_barcode` (never a string into the integer `plate_id`).

**Centrifuge in this repository:**

- Python: `CentrifugeResourceManager` in `src/execution_node/ex_node_types/centrifuge/resource_manager.py` expects rows with `location_number` **0 / 1 / 2** and `location_name` **`Transfer-Station`**, **`plate_1`**, **`plate_2`** (see `DEFAULT_RESOURCES` and `TRANSFER_STATION` in `centrifuge/constants.py`). Resource managers find a slot by name, so the constant and its `storage_locations` row change together.
- **Bootstrap (idempotent):** after devices exist in the DB, apply:

```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/04_bootstrap_centrifuge_resources.sql
```

The script inserts missing rows per `(device_id, location_number)` for devices whose type name is **`MyCentrifuge`** and refreshes `devices.storage_locations_count`. Edit the script if your `device_types.name` differs. **This manual bootstrap is optional:** every resource manager (centrifuge, incubator) **self-seeds** its missing rows on connect when `device_id` is set and the DB is available, so the script is only for out-of-band provisioning of a fresh DB.

**Incubator (Inheco SCILA) in this repository:**

- Python: `IncubatorResourceManager` in
  `src/execution_node/ex_node_types/incubator/resource_manager.py` expects four
  rows, `location_number` **1 to 4** with `location_name` **`drawer_1`** to
  **`drawer_4`** (see `DEFAULT_RESOURCES` in `incubator/constants.py`). A drawer
  can also be reserved for one plate, held in `reserved_plate_id`.
- **Seeds:** `db/09_inheco_scila_seed.sql` then
  `db/10_bootstrap_inheco_resources.sql` (for devices whose type name is
  `Scila`). The bootstrap is optional, for the same reason as the centrifuge's.

### `storage_locations.status`: the third value

In a database built from `db/01_example_schema.sql`, `status` has no CHECK
constraint. If your database has one, it must allow these values:

| status | meaning |
|---|---|
| `available` | confirmed empty |
| `occupied` | confirmed to hold a plate |
| `reserved` | dedicated to a specific plate (incubator drawers) |
| `unknown` | **contents could not be determined** |

The shipped centrifuge and incubator write the first three. `unknown` is for a
resource manager whose device cannot always see what it holds, for example after
an emergency stop that may have left a plate half moved. `available` is not a
neutral default: it asserts that a position is empty, and recording an uncertain
slot that way lets a scheduler drive a plate into an occupied one. Such a slot is
`unknown` until the ExNode itself moves a plate through it or an operator sets
it. Consumers must treat `unknown` as "do not assume", never as empty. The
template's resource manager (`templates/exnode_type/resource_manager.py`) shows
how to keep a persisted `unknown` from being read back as `available`.

**API:** `GET /db/resources` returns `storage_locations` joined to `devices` for PCs linked via discovery (with a global fallback if no PC match). See `api.py` `db_resources`. If the list is empty, apply `db/04_bootstrap_centrifuge_resources.sql` (or insert rows for your device type).

### Database Setup Steps

**1. Start the database container:**
```bash
docker-compose up -d db
```

**2. Apply the schema:**
```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/01_example_schema.sql
```

**3. Create your seed file:**
```bash
cp db/03_centrifuge_seed.sql db/my_lab_seed.sql
# Edit the file to update:
# - PC computer_name
# - PC IP address (REQUIRED for discovery)
# - Device serial number
# - Location info
```

**4. Apply seed data:**
```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/my_lab_seed.sql
```

**5. Configure environment:**
```bash
# In .env file:
DATABASE_URL=postgresql://exnode:exnode_dev@localhost:5432/exnode
```

**6. Run the ExNode API** (see **README.md**, "How to run the ExNode"). Once the API is up, discovery uses the PC IP and `pc_device_connections` to resolve the device for this machine.

### Quick Bootstrap (Development Only)

For quick testing without creating seed files, use the bootstrap endpoint:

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

This creates minimal entries for device discovery. Pass `device_type_category`
explicitly: it defaults to `sample_handling`, which no ExNode Type in this repo
discovers by. Bootstrap writes no `configuration.driver`, so **a bootstrapped device
runs the mock driver** (see *The mock fallback* below). Use it for development
only; register a real device with a seed file that sets the driver.

---

## PC Discovery and Device Resolution

At startup, the ExNodeFactory API discovers which devices are assigned to the current PC
using IP address matching. This enables automatic device binding without manual configuration.

### Discovery Flow

1. **Get Local IPs**: Enumerate all non-loopback IPv4 addresses on the host
2. **Match PC**: Query `device_ip_addresses` for a PC entry matching one of the local IPs
3. **Get Connected Devices**: Query `pc_device_connections` for devices linked to that PC
4. **Filter Active**: Only return devices with `is_active = TRUE` and `connection_status = 'active'`

### Required Tables for Discovery

```sql
-- 1. Network PCs table
network_pcs (id, computer_name, is_active, ...)

-- 2. IP address mappings (device_type = 'pc' for PC entries)
device_ip_addresses (device_type, device_id, ip_address, ...)

-- 3. PC-to-device connections
pc_device_connections (pc_id, device_id, connection_type, connection_status, ...)

-- 4. Devices table
devices (id, name, device_type_id, is_active, status, ...)
```

### Example Discovery Query

```sql
-- Find PC by IP address
SELECT pc.id AS pc_id, pc.computer_name
FROM network_pcs pc
JOIN device_ip_addresses dip ON dip.device_type = 'pc' AND dip.device_id = pc.id
WHERE dip.ip_address = CAST('X.X.X.X' AS inet)   -- this PC's address
  AND pc.is_active = TRUE;

-- Get devices connected to PC
SELECT d.id, d.name, dt.name as device_type, dt.category,
       pdc.connection_type, pdc.connection_status
FROM devices d
JOIN device_types dt ON d.device_type_id = dt.id
JOIN pc_device_connections pdc ON pdc.device_id = d.id
WHERE pdc.pc_id = :pc_id
  AND pdc.connection_status = 'active'
  AND d.is_active = TRUE;
```

### API Endpoints for DB Access

The ExNodeFactory API provides these database endpoints:

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/db/status` | GET | Database connection status |
| `/db/discovery` | GET | Local IPs and matched PC/device IDs |
| `/db/devices` | GET | Devices connected to current PC |
| `/db/nodes` | GET | Devices connected to this PC, as runtime ExNode instances |
| `/db/resources` | GET | `storage_locations` joined to their devices |
| `/db/plates` | GET | Plates, joined to their labware (from the catalogue database) |
| `/db/plates` | POST | Register a plate in the catalogue this node reads |
| `/db/labware_types` | GET | The labware catalogue |
| `/db/logs` | GET | Query device logs with filters |
| `/db/tasks` | GET | Query execution history with filters; each task includes its `result` (where a plate read's images went, for example) |
| `/db/tasks/{task_id}` | GET | One task by id, including its `result` |
| `/db/bootstrap` | POST | Bootstrap local DB entries (development; creates a mock device) |

### Driver Selection from Database

The device row names its driver. **Every `devices` row MUST set
`configuration.driver`** — see *The mock fallback* below for why this is a
requirement rather than a convention.

**Priority Order:**
1. Explicit `driver` parameter in API request — an operator's deliberate choice
2. `driver` field in device `configuration` JSONB — **the normal path**
3. `mock`

There is no `device_types.name` to driver table between steps 2 and 3. A table
that silently supplies a default also masks a row that forgot to name one, and
the driver a device uses is a deployment fact, so it belongs on the device row:
the same rule that keeps serial ports, hosts and IPs out of code.

**Example Database Setup:**
```sql
INSERT INTO device_types (name, category, vendor) VALUES
('Scila', 'incubator', 'Inheco');

-- configuration.driver is REQUIRED; it must match the register_driver() name
INSERT INTO devices (name, device_type_id, configuration) VALUES
('scila',
 (SELECT id FROM device_types WHERE name = 'Scila'),
 '{"driver": "PLR_inheco", "scila_ip": "192.0.2.35"}');
```

#### The mock fallback is a failure mode, not a default

Every ExNode Type's resolution chain ends at `mock`, so **a row with no
`configuration.driver` gets a simulated driver.**

A mock driver accepts every command and touches no hardware. The node connects,
reports READY, completes unit operations and writes healthy task rows — while the
machine does nothing. A centrifuge that never spins, an incubator that never moves
a plate, an arm that never moves. It is indistinguishable from success from every
direction except the instrument itself, which is what makes it dangerous.

Consequently:

- A missing `configuration.driver` is a **misconfiguration**, never an acceptable
  default. Fix the seed and the live row.
- Any code path that falls back to `mock` **logs a warning** naming the device and
  what to set (`resolve_driver` in `centrifuge/drivers/__init__.py`). That warning
  is suppressed only where a caller reports which driver *would* be used rather
  than being about to drive the device — `api.py`'s device listing resolves every
  row on every poll, so warning there would bury the connect-time warning.
- A mock must be chosen **deliberately**: `"driver": "mock"` on the row, an
  explicit `driver` in the request, or `simulator=True`. Never by omission.
- **"The database refused" is not "the row names no driver".** A row that sets
  no driver is an answer; a read that failed (no database, the query raised, or
  no such row) is the absence of one. Treating a failed read as an empty
  configuration silently selects the mock, so it must refuse the connect
  instead. The pattern is `DeviceConfigUnreadable` (`incubator/errors.py`,
  raised by the incubator's `_get_device_config`; the template's
  `_load_device_config` raises its own `DeviceConfigUnreadable`, an
  `OperationRejected`).

**Finding rows that would fall back**, on any deployment:

```sql
SELECT d.id, d.name, dt.name AS device_type, dt.category
FROM devices d JOIN device_types dt ON dt.id = d.device_type_id
WHERE d.configuration->>'driver' IS NULL;
```

Each row returned needs its driver set, e.g.:

```sql
UPDATE devices
SET configuration = jsonb_set(
    COALESCE(configuration, '{}'::jsonb), '{driver}', to_jsonb('PLR_inheco'::text))
WHERE name = 'scila' AND configuration->>'driver' IS NULL;
```

Seed files are INSERT-only and run automatically on **first database init only**,
so editing a seed fixes new deployments and does not touch a database already
running. An existing row needs that `UPDATE`, run once per deployment.
docker-compose mounts `db/` into the container's init directory, and Postgres
runs the files directly inside it in filename order.

**API Usage:**
```bash
# Auto-select driver from device_id
curl -X POST http://localhost:8881/centrifuge/connect \
  -H "Content-Type: application/json" \
  -d '{"device_id": 49}'

# Or explicit driver
curl -X POST http://localhost:8881/centrifuge/connect \
  -H "Content-Type: application/json" \
  -d '{"driver": "mock", "profile": "default"}'
```