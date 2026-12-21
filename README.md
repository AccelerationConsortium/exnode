#ExNodeFactory
An Execution Node Blueprint for Safe Unit Operations in Self-Driving Laboratories

This repository defines a reference architecture for an **Execution Node**:
the minimal autonomous control unit capable of executing one or more
Unit Operations (UOs) over one or more tightly coupled devices.

The design follows the hierarchy:
Primitive → Unit Operation → Flow → Workflow

Only primitives and unit operations live inside the Execution Node.
Flows and workflows are external.

This repository is intended to be used with AI coding tools (e.g. Cursor)
to generate production-ready drivers from example scripts, SDKs, or
existing SiLA 2 servers.

## Technology Stack

- **Language**: Python 3.10+
- **Database**: PostgreSQL (local or existing)
- **Messaging**: MQTT (external, not dockerized)
- **Workflow orchestration**: Prefect
- **Deployment**: Docker containers
- **Protocol adapters**: REST, SiLA 2, Prefect, MCP

## Prerequisites

Install these tools before starting:

| Tool | Download | Notes |
|------|----------|-------|
| **Docker Desktop** | [docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop) | Required for UI and database |
| **uv** | [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/) | Python env for the host API / tests (macOS, Linux, Windows). Manages `.venv` from the committed `uv.lock`. |

> **Python environment (uv):** To run the API on the host or the test suite, use uv (it creates `.venv` from `uv.lock`):
> ```bash
> uv sync --extra api --extra db
> uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881
> ```
> Add `--extra dev` for tests/linters, or `--all-extras` for everything. To run the API in **Docker** instead, use the `api` service in `docker-compose.yaml` (it is enabled by default); that image builds its own environment, so the host needs no Python at all. See [`docs/RUNBOOK_SETUP_AND_RUN.md`](docs/RUNBOOK_SETUP_AND_RUN.md).

> **Inheco Scila (pylabrobot driver `PLR_inheco`):** Optional extra **`incubator`** in `pyproject.toml`. Install with  
> `pip install -e ".[api,db,incubator]"` or `pip install "pylabrobot[sila]>=0.2.0"`. Set `SCILA_IP` in `.env` if the device IP is not in the DB configuration.

## Quick Start

### Network Ports

| Service | Port | URL |
|---------|------|-----|
| **UI**  | 8880 | http://localhost:8880 |
| **API** | 8881 | http://localhost:8881 |
| **DB**  | 5432 | postgresql://localhost:5432 |

For a **copy-paste runbook with zero code** (setup + run + verify), see **`docs/RUNBOOK_SETUP_AND_RUN.md`**.

### First-time setup (database and device)

Before the ExNode API can discover and control a device, the database must be set up and the PC/device must be registered. Do this once per environment.

1. **Start the database**
   ```bash
   docker compose up -d db
   ```

2. **Apply the schema**
   ```bash
   docker exec -i exnode_db psql -U exnode -d exnode < db/01_example_schema.sql
   ```
   Optionally apply the ontology: `db/02_example_ontology.sql`.

3. **Register this PC and your device** (choose one):
   - **Quick (development):** After starting the API (see below), call the bootstrap endpoint so the API can discover the device on this machine:
     ```bash
     curl -X POST http://localhost:8881/db/bootstrap \
       -H "Content-Type: application/json" \
       -d '{"pc_name": "my-pc", "device_name": "centrifuge-1", "device_type_name": "Centrifuge", "device_type_category": "centrifuge"}'
     ```
     Use your PC name, device name, and device type/category. Omit `ip_address` to auto-detect. Bootstrap creates a **mock** device: it writes no `configuration.driver`, so the device runs the mock driver until the row names one.
   - **Production:** Create a seed file from `db/03_centrifuge_seed.sql`, set your PC name, PC IP, device type, and device details, then run:
     ```bash
     docker exec -i exnode_db psql -U exnode -d exnode < db/my_lab_seed.sql
     ```
   See **`docs/DB_AND_PERSISTENCE.md`** for full database setup, discovery, and bootstrap details.

4. **Set the database URL** (so the API can connect)
   - In a `.env` file in the project root, or in your environment:
     ```
     DATABASE_URL=postgresql://exnode:exnode_dev@localhost:5432/exnode
     ```
   - For Docker-based API, set `DATABASE_URL` in `docker-compose.yaml` or `.env` as required by the `api` service.

### How to run the ExNode

**Option A: Full Docker**

```bash
docker compose up -d
# Starts db, ui and the api service (enabled in docker-compose.yaml)
```

On macOS, Docker Desktop's host networking (which the `api` service uses) is its VM, not the Mac, so the UI cannot reach the API: run the API on the host (Option B), or enable host networking in Docker Desktop's settings.

Or run `./scripts/setup_and_run.sh`, which also applies the schema and bootstraps an example `centrifuge-1` device.

**Option B: API on the host**

For a driver that needs something the container does not have (a vendor SDK installed on the host, a USB or serial device), run the database and UI in Docker and the API on the host:

```bash
docker compose up -d db ui
uv sync --extra api --extra db
uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881
```

`docker compose up -d db ui` starts only those two services, so no API container competes for port 8881.

After the API is running, open the UI at http://localhost:8880. Use **Connect** (and, if you use bootstrap, run the bootstrap request first so discovery works).

### Access the UI

Open http://localhost:8880 in your browser. Ensure the API is running and `DATABASE_URL` is set; use the bootstrap endpoint or seed data so the ExNode can discover the device for this PC.

### Troubleshooting

| Issue | Solution |
|-------|----------|
| **Serial port in use** | Another process still holds it: stop the old API process and connect again |
| **API timeout on status** | Ensure API is using the updated code with graceful status handling |
| **Module not found** | Reinstall package: `pip install -e .` in the correct Python environment |

See `docs/TROUBLESHOOTING.md` for detailed solutions.

## Deployment Modes

| Mode | API Location | When to Use |
|------|--------------|-------------|
| **Full Docker** | Docker container | Network-attached devices, mock drivers, cloud |
| **Host API** | Host Python process | Drivers that need host software or a USB/serial device |

The UI always runs in Docker and proxies to the API via the `EXNODE_UI_PROXY_API_HOST` (and `EXNODE_UI_PROXY_API_PORT`) environment variables, which docker-compose feeds into the UI container's proxy target.

## Infrastructure Options

### Database

| Option | When to use |
|--------|-------------|
| **Local PostgreSQL** | Development, standalone deployments |
| **Existing database** | Integration with LIMS, ELN, or lab infrastructure |

Every ExNode reads its databases through `DatabaseManager`
(`execution_node.core.database`) against the tables in
`db/01_example_schema.sql`. One database, named by `DATABASE_URL`, is all a node
needs; an existing lab database is used by pointing `DATABASE_URL` at it. A
deployment can optionally read plates and labware from a catalogue its lab
already keeps elsewhere; see
`docs/DB_AND_PERSISTENCE.md` ("Your Lab's Database, and Optional Extra Ones"). `docs/DB_ADAPTER_RULES.md`
is the target contract for a schema-agnostic adapter, which no ExNode uses yet.

### Protocol Adapters

| Adapter | Use case | Install |
|---------|----------|---------|
| **REST API** | Web UIs, general integrations (REQUIRED for UI) | `pip install -e ".[api]"` |
| **Incubator (Inheco Scila)** | Real hardware via pylabrobot TCP (`driver: PLR_inheco`) | `pip install -e ".[incubator]"` |
| **MCP** | AI agent tool integration (Claude, etc.) | `pip install -e ".[mcp]"` |
| **SiLA 2** | SiLA-compliant lab systems, vendor integrations | `pip install -e ".[sila2]"` |
| **Prefect** | Workflow orchestration, batch processing | `pip install -e ".[prefect]"` |

### MCP Integration (AI Agents)

Enable Claude or other AI assistants to control lab devices:

```bash
# Install MCP adapter
pip install -e ".[mcp]"

# Run MCP server
python -m execution_node.adapters.mcp
```

Configure Claude Desktop (`claude_desktop_config.json`):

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

Then ask Claude: *"Connect to the centrifuge and spin at 50% for 60 seconds"*

## Creating New ExNode Types

To add a new ExNode Type with zero or minimal code, copy `templates/exnode_type/` and follow **`docs/AGENT_ZERO_CODE_EXNODE.md`** for the full workflow and validation steps. In Claude Code, the `scaffold-exnode` skill (`.claude/skills/scaffold-exnode/`) walks through the same steps.

A new vendor or model for a category the repo already has (a second centrifuge, another incubator) is a new **driver** under the existing type's `drivers/` directory, not a new package. Either way, ship a guide `docs/<TYPE>_EXNODE_GUIDE.md` made from `templates/docs/EXNODE_GUIDE_TEMPLATE.md` and link it from `docs/README.md` and this README.

## Documentation

**[`docs/README.md`](docs/README.md)** groups these by what you are trying to do
— run it, understand it, add hardware, bring a real device up — which is the
part filenames cannot tell you. The full set:

### Setting up and running

| Document | Purpose |
|----------|---------|
| **[`docs/RUNBOOK_SETUP_AND_RUN.md`](docs/RUNBOOK_SETUP_AND_RUN.md)** | **Setup and run the ExNode (zero code; copy-paste commands and config)** |
| [`docs/DB_AND_PERSISTENCE.md`](docs/DB_AND_PERSISTENCE.md) | Database setup, discovery and seeding — read before the first run |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | Common issues and solutions |

### Architecture and contracts

| Document | Purpose |
|----------|---------|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Master normative architecture (shared `execution_node.core` §3 + ExNode Types §4) |
| [`docs/STATE_MODEL.md`](docs/STATE_MODEL.md) | Execution state machine |
| [`docs/PRIORITY_AND_SAFETY.md`](docs/PRIORITY_AND_SAFETY.md) | Priority classes and safety invariants |
| [`docs/UNIT_OPERATIONS.md`](docs/UNIT_OPERATIONS.md) | UO definition and resource model |
| [`docs/MANAGERS.md`](docs/MANAGERS.md) | Task/Log/Status/Resource managers and their contracts |
| [`docs/MULTI_DEVICE_NODE.md`](docs/MULTI_DEVICE_NODE.md) | Node boundaries and decision tree |
| [`docs/ADAPTERS.md`](docs/ADAPTERS.md) | Protocol adapters and SiLA 2 mapping |
| [`docs/DB_ADAPTER_RULES.md`](docs/DB_ADAPTER_RULES.md) | Database adapter contract |
| [`docs/SENSOR_PIPELINE.md`](docs/SENSOR_PIPELINE.md) | Sensor architecture |

### Adding hardware

| Document | Purpose |
|----------|---------|
| [`docs/AGENT_ZERO_CODE_EXNODE.md`](docs/AGENT_ZERO_CODE_EXNODE.md) | Deterministic agent-only build protocol (zero-code workflow) |
| [`templates/README.md`](templates/README.md) | Templates and patterns for new ExNode Types |
| [`docs/NEW_EXNODE_CHECKLIST.md`](docs/NEW_EXNODE_CHECKLIST.md) | Every file a new ExNode Type touches, in and out of the package |
| [`templates/docs/EXNODE_GUIDE_TEMPLATE.md`](templates/docs/EXNODE_GUIDE_TEMPLATE.md) | The guide doc every new ExNode ships with |

## Project Structure

```
├── cursor.rules                # AI coding rules (authoritative)
├── docker-compose.yaml         # Local infrastructure (ports: 8880, 8881, 5432)
├── pyproject.toml              # Python project config
├── docs/                       # Architecture documentation
├── scripts/
│   ├── setup_and_run.sh        # One-command setup: DB, UI, API, example device
│   └── lint_adapters.py        # Checks adapters are pure translators
├── flows/                      # Prefect flows (centrifuge spin)
├── src/execution_node/
│   ├── __init__.py             # Package exports
│   ├── api.py                  # Main FastAPI application
│   ├── core/                   # Base classes and protocols
│   │   ├── base.py             # ExecutionNodeBase + ExecutionState
│   │   ├── db_adapter.py       # DBAdapter Protocol + data types
│   │   ├── executor.py         # Single-thread executor
│   │   └── database.py         # Database manager
│   ├── adapters/               # Generic adapter base classes
│   │   ├── rest/               # REST/FastAPI adapter factory
│   │   └── mcp/                # MCP adapter for AI agents
│   └── ex_node_types/          # ExNode Type implementations
│       ├── centrifuge/         # Example: centrifuge ExNode (mock driver)
│       │   ├── __init__.py     # Metadata & exports
│       │   ├── primitives.py   # Hardware driver skeleton
│       │   ├── service.py      # Unit operations with executor
│       │   ├── drivers/        # Registered drivers
│       │   └── adapters/       # REST, MCP and Prefect endpoints
│       └── incubator/          # Example: Inheco SCILA incubator (PLR_inheco, mock)
├── ui/                         # React Control Panel (port 8880)
├── docker/
│   └── api/                    # API Dockerfile
├── templates/                  # Templates for new ExNode Types
│   └── exnode_type/            # Complete ExNode Type package template
├── db/                         # Numbered SQL scripts, applied in filename order
│   ├── 01_example_schema.sql   # Minimal physical schema
│   ├── 02_example_ontology.sql # Semantic mapping views
│   └── ...                     # Per-device seeds and additive DDL
└── tests/                      # Test suite
    ├── test_core.py            # Core module tests
    ├── test_centrifuge.py      # Centrifuge ExNode tests
    └── test_incubator_*.py     # Incubator ExNode tests
```

## License

MIT
