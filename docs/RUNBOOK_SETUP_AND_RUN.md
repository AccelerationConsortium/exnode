# Runbook: Setup and Run ExNode (Zero Code)
> ExNodeFactory Documentation

This runbook lets you **set up and run the ExNode** with **no code changes** and **no manual steps**. Use the one-command scripts below, or follow the step-by-step sections if you prefer.

---

## Prerequisites (one-time, install before first run)

| Requirement | Where to get it |
|-------------|------------------|
| **Docker Desktop** | [docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop), must be running |
| **uv** (Python env for the host API / tests), only if you run the API on the host or run the tests | [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/), e.g. `curl -LsSf https://astral.sh/uv/install.sh \| sh` |

---

## Which setup does my device need? (start here)

The API runs wherever its driver can reach the hardware, and that decides the
extras and where you start it.

| Device (ExNode / driver) | API runs | Extras | Start command |
|---|---|---|---|
| Any device, **mock** driver (e.g. the example centrifuge) | Docker or host | `api db` | `uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881` |
| Inheco SCILA (`incubator` / `PLR_inheco`) | Docker or host, on the SCILA's network | `api db incubator` | as above |

In Docker, the extras are set with `EXNODE_EXTRAS` in `.env` (for example
`EXNODE_EXTRAS=api db incubator`) and baked into the API image at build time.

A driver you add may need more than this:

- **Software installed on the host, or a USB/serial device.** Run the API on
  the host, or give the container the device node through a local
  `docker-compose.override.yaml` (see `env.example`).
- **The process main thread.** Some vendor SDKs (often Windows COM controls)
  hang when called from any thread but the one that owns the process. Such an
  ExNode installs `MainThreadExecutor` (`core/executor.py`), gives the main
  thread to the executor and serves HTTP from a background thread, so it needs
  its own entry point instead of plain `uvicorn`. See `docs/ARCHITECTURE.md`
  (section 3.4, "Vendor stacks that need the main thread").
  Document that start command in the ExNode's guide doc.

---

## Python environment for the host API (uv)

The **DB and UI always run in Docker**, so most of the stack needs nothing beyond Docker. A local Python environment is needed only to **run the API on the host** or to **run tests / dev tooling**. Pick one:

**Option A: Run the API in Docker (no host Python).**
The `api` service in `docker-compose.yaml` is enabled by default: `docker compose up -d` builds and starts it. That image builds its own dependencies with `pip` (`docker/api/Dockerfile`) and serves on `8881`; it does **not** use uv or your host Python.

**Option B: Run the API on the host with uv** (also for tests/dev):

```bash
# 1. Install uv once (https://docs.astral.sh/uv/)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Create .venv and install locked deps + the API/DB extras
uv sync --extra api --extra db

# 3. Start DB and UI only, so no API container competes for port 8881
docker compose up -d db ui

# 4. Run the API in that environment
uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881
```

- Plain `uv sync` installs the base runtime deps; add `--extra <name>` for optional stacks (`api`, `db`, `mcp`, `mqtt`, `prefect`, `sila2`, `incubator`, `dev` for tests/linters; see `[project.optional-dependencies]` in `pyproject.toml`) or `--all-extras`.
- `pip install -e ".[api,db]"` in a manually created venv remains a valid alternative to uv.

---

## One-command setup and run (no manual steps)

Run this from the **repository root** (the folder that contains `docker-compose.yaml` and `db/`):

```bash
cd <path_to_repository_root>
chmod +x scripts/setup_and_run.sh
./scripts/setup_and_run.sh
```

The script:

- Creates `.env` from `env.example` if missing
- Starts the database and applies the schema
- Starts the UI and the `api` container
- Bootstraps a default PC and an example `centrifuge-1` device so discovery works (skip with `--no-bootstrap` if you use a seed file)

If you run the API on the host instead, the script still starts DB and UI. Start the API on the host (see above), then run the bootstrap command from **Step 4** below or from the Admin UI.

On Windows, run the script from a bash shell (Git Bash or WSL), or follow the **manual flow** below.

When it finishes, open **http://localhost:8880** and use **Connect**.

---

## What the one-command script does (reference)

| Step | Action |
|------|--------|
| 1 | Create `.env` from `env.example` if `.env` does not exist |
| 2 | Start DB container and wait until healthy |
| 3 | Apply `db/01_example_schema.sql` to the database |
| 4 | Start the remaining `docker-compose` services (UI, and the API container) |
| 5 | Wait until the API's `/ready` responds |
| 6 | Call `POST /db/bootstrap` with a default PC and the `centrifuge-1` device so this machine can discover it (unless `--no-bootstrap`, or the API is not reachable) |

No code or manual steps are required; only this single command (and prerequisites).

---

## Daily start / restart (after initial setup)

Once the one-command setup has been run once, you only need to start or restart services. Do **not** re-run schema, seed, or bootstrap unless you changed PC, device, or IP.

### API in Docker

| Action | Command (from repo root) |
|--------|--------------------------|
| **Start** | `docker compose up -d` |
| **Restart all** | `docker compose restart` |
| **Restart API only** | `docker compose restart api` (after a code change: `docker compose up -d --build api`) |
| **Stop** | `docker compose down` (DB data remains in volume) |

### API on the host

The API runs on the host, **not** in Docker. Restarting containers does **not** restart the API; restart it separately.

| Action | Command (from repo root) |
|--------|--------------------------|
| **Start** | `docker compose up -d db ui` then `uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881` |
| **Restart containers only** | `docker compose restart db ui` (API keeps running) |
| **Restart API only** | Stop the API process (Ctrl+C in its terminal) and run the `uvicorn` command again |
| **Stop** | `docker compose stop db ui`; stop the API process on port 8881 |

---

## How the UI reaches the API

The **UI and database always run in Docker**; the API may not. The UI container
reaches the API through a proxy target, not through the Docker network:

| Variable | Default | What it is |
|---|---|---|
| `EXNODE_UI_PROXY_API_HOST` | `host.docker.internal` | The host the UI's nginx forwards `/api/*` to |
| `EXNODE_UI_PROXY_API_PORT` | `8881` | That host's API port |

The `api` container uses host networking, so the default reaches it as well as
an API run on the host. Both variables are read by `docker-compose.yaml` and can
be set in `.env`. On Linux, use the host gateway address (`172.17.0.1`) if
`host.docker.internal` does not resolve; the compose file already adds the
`extra_hosts` entry for it.

Two consequences worth knowing:

- **The UI has exactly one upstream.** One UI cannot serve ExNodes on several
  machines. Plan on one UI and one API per host, or repoint the proxy.
- **The UI forwards blindly.** If something else is listening on the API port,
  the UI will happily show you that instead. If the UI looks wrong, confirm
  *what* is answering: `GET /db/discovery` reporting a Docker-internal address
  (`172.x`) and a hex hostname means a container is answering, not your host
  API. That also makes device discovery fail, because a container's addresses
  match no PC row.

---

## Phase 3: Verify (zero code)

From a browser or shell:

| Check | What to do |
|-------|------------|
| DB is up | `docker compose ps`: the `exnode_db` container should be running |
| API is up | Open http://localhost:8881/ready — expect `{"ready":true, ...}`. `db_connected:false` here is normal before the database URL is set |
| Discovery | Open http://localhost:8881/db/discovery — expect `device_id` and `pc_id` after bootstrap |
| UI | Open http://localhost:8880 — page loads; **Connect** works after discovery is set |

If discovery shows no device, ensure the one-command script completed bootstrap (or run bootstrap once from Admin UI or via `POST /db/bootstrap`).

---

## Registering a device on a new PC

Use this when you move to **another laptop or lab PC**, or the UI does not find
your device after setup.

### Driver dropdown vs database

- The **Select Driver** list in the Controls UI comes from the **drivers registered** in the API process (for the centrifuge, `mock`; for the incubator, `PLR_inheco` and `mock`). It is **not** generated from PostgreSQL.
- A registered driver can still fail to connect if its optional dependencies are missing from the API environment: `PLR_inheco` needs the `incubator` extra (pylabrobot).
- The **database** decides **which device this PC discovers** (`device_id`, driver and profile in `configuration`). If **`GET /db/discovery`** returns `device_id: null`, fix **PC IP / bootstrap / seed** (below). That is separate from what appears in the dropdown.

### Database: seed file on a new machine

The example seeds (**`db/03_centrifuge_seed.sql`**, **`db/09_inheco_scila_seed.sql`**) ship with **placeholder** values (PC name, IP, serial, device address). Copy one to **`db/my_lab_seed.sql`** and edit it for your lab. Update at least:

| Item | Where in SQL | Why |
|------|----------------|-----|
| PC hostname | `network_pcs.computer_name` (same literal everywhere that row is referenced) | Identifies the host running the API |
| This PC's IPv4 | `device_ip_addresses` row with `device_type = 'pc'` | **`/db/discovery`** matches the running API host to this address |
| Driver and device settings | `devices.configuration` (`driver`, and e.g. `scila_ip` for the SCILA) | Selects the driver and tells it how to reach the device |

Apply the file when initializing the database (see **Step 2** in the manual flow below). If Postgres was already initialized from Docker's `./db` mount, use `UPDATE` statements or recreate the volume (`docker compose down -v`) only when you intend to wipe data.

Every `.sql` file in `db/` is applied once on first Postgres init, in **lexical filename order**, which is why they carry numbered prefixes (`01_`, `02_`, …). Gaps in the numbering are harmless; unnumbered files sort last. See comments in `docker-compose.yaml`.

### Database: bootstrap instead of seed

For a quick dev machine you can use **`POST /db/bootstrap`** (Admin UI or HTTP). The API accepts optional **`ip_address`**; if omitted, it tries to pick a local address. **Bootstrap creates a mock device:** it writes no `configuration.driver`, so the device runs the mock driver until you set the driver on the row (see `docs/DB_AND_PERSISTENCE.md`, "The mock fallback"). Pass `device_type_category` explicitly: its default is not the category of either shipped ExNode Type (`centrifuge`, `incubator`). To register a real device, use a seed file (above).

```bash
curl -X POST http://localhost:8881/db/bootstrap \
  -H "Content-Type: application/json" \
  -d '{"pc_name": "my-pc", "device_name": "centrifuge-1", "device_type_name": "Centrifuge", "device_type_category": "centrifuge", "ip_address": "<this-host-ip>"}'
```

### Verify

| Check | Where |
|-------|--------|
| API | http://localhost:8881/ready |
| Discovery (expect `device_id`, `pc_id`) | http://localhost:8881/db/discovery |
| UI | http://localhost:8880 |

See also **`docs/TROUBLESHOOTING.md`**, **`docs/MANAGERS.md`** (resources / `storage_locations`), **`docs/DB_AND_PERSISTENCE.md`** (discovery and seeds).

---

## Optional: Step-by-step setup (manual flow)

If you prefer to run each step yourself instead of using the one-command script:

### Step 1 — Start the database

```bash
docker compose up -d db
```

Wait until the DB is healthy (e.g. 10–20 seconds). Optional: `docker compose ps`.

### Step 2 — Apply the schema

```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/01_example_schema.sql
```

Optional (ontology views):  
`docker exec -i exnode_db psql -U exnode -d exnode < db/02_example_ontology.sql`

### Step 3 — Set the database URL

Create or edit **`.env`** in the **repository root** with:

```
DATABASE_URL=postgresql://exnode:exnode_dev@localhost:5432/exnode
```

### Step 3b: Optional, read plates from your lab's catalogue

A node needs one database, the one `DATABASE_URL` names, and that is the
normal setup. A deployment whose lab already keeps a plate and labware
catalogue in another database can point `IMAGE_DATABASE_URL` at it; unset, it
falls back to `DATABASE_URL` (see `env.example`):

| Variable | Points at |
|----------|-----------|
| `DATABASE_URL` | devices, PCs, storage locations, tasks, logs (always required) |
| `IMAGE_DATABASE_URL` | optional: a plate and labware catalogue |

See `docs/DB_AND_PERSISTENCE.md` ("Your Lab's Database, and Optional Extra
Ones") for the details.

### Step 4 — Register this PC and a device

**Option A — Bootstrap (development, no seed file)**  
Bootstrap creates a **mock** device (no `configuration.driver` is written). Start the API (see **Run the ExNode** below), then:

**PowerShell:**

```powershell
Invoke-RestMethod -Uri "http://localhost:8881/db/bootstrap" -Method POST -ContentType "application/json" -Body '{"pc_name": "my-pc", "device_name": "centrifuge-1", "device_type_name": "Centrifuge", "device_type_category": "centrifuge"}'
```

**bash:**

```bash
curl -X POST http://localhost:8881/db/bootstrap \
  -H "Content-Type: application/json" \
  -d '{"pc_name": "my-pc", "device_name": "centrifuge-1", "device_type_name": "Centrifuge", "device_type_category": "centrifuge"}'
```

**Option B — Production seed file**  
Copy `db/03_centrifuge_seed.sql` to `db/my_lab_seed.sql`, edit PC name, PC IP, and device details (no code), then:

```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/my_lab_seed.sql
```

### Step 5 — Run the ExNode

- **Full Docker:** `docker compose up -d` (the `api` service is enabled in `docker-compose.yaml`). On macOS, run the API on the host instead, or enable host networking in Docker Desktop: its host networking is its VM, not the Mac.
- **Host API:** `docker compose up -d db ui`, then `uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881` (see **Python environment for the host API** above).

Open the UI at http://localhost:8880 and use **Connect**.

### Step 5b: Optional, centrifuge `storage_locations`

For the **Resources** UI and **`CentrifugeResourceManager`**, seed default rows (`Transfer-Station`, `plate_1`, `plate_2`) after the device exists (bootstrap or seed):

```bash
docker exec -i exnode_db psql -U exnode -d exnode < db/04_bootstrap_centrifuge_resources.sql
```

See **`docs/MANAGERS.md`** and **`docs/DB_AND_PERSISTENCE.md`**. The manager also auto-inserts missing rows on API connect when the DB is available.

---

## Summary (manual step-by-step track)

- **New users (preferred):** Use **One-command setup and run** at the top of this runbook.
- **Manual flow:** Steps 1 to 5 above; optionally **Step 5b** for centrifuge resource rows.
- **New PC:** See **Registering a device on a new PC** above (seed/bootstrap, discovery).
- **After initial setup:** Use **Daily start / restart** and **Phase 3: Verify** (earlier in this document); do not re-run schema, seed, or bootstrap unless PC, device, or IP changed.

---

## Before any non-local deployment (security checklist)

The defaults in this repo are tuned for local development and MUST be changed
before exposing the node beyond the local machine/lab network:

- **Database credentials**: `exnode:exnode_dev` (docker-compose.yaml,
  env.example, DATABASE_URL) are development defaults — rotate them and update
  `DATABASE_URL` accordingly.
- **CORS**: `api.py` reads `EXNODE_CORS_ORIGINS` (comma-separated origins), defaulting
  to `*` when the variable is unset. The permissive default supports development and
  remote access (e.g. over Tailscale); set it to your UI origin(s) before deployment.
- **Bind addresses**: the API and UO agents default to `0.0.0.0` — bind to a
  specific interface or front with a reverse proxy on shared networks.
- **Secrets**: keep `.env` untracked (it is gitignored); never commit real
  credentials or tokens.
