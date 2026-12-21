# Agent-Only Reproducible ExNode Build (Zero-Code)
> ExNodeFactory Documentation

This runbook defines how to reproducibly build an ExNode by interacting with the agent only (no manual coding), using the **template** and examples (if they exist).

The goal is deterministic outcomes across reruns and branches. **You can create an ExNode (e.g. centrifuge) on any branch according to your requirements and the template**—copy the template and replace placeholders.

---

## Creating a new ExNode Type with zero code

1. **Use the template**  
   Copy `templates/exnode_type/` to `src/execution_node/ex_node_types/{name}/` (e.g. `centrifuge`, `incubator`, `liquid_handler`). Use a short, lowercase name. The template is self-contained; no existing ExNode Type is required on the branch.

2. **Replace placeholders**  
   Search and replace across the new package:
   - `{EXNODE_NAME}` → Display name (e.g. `Centrifuge`, `Incubator`)
   - `{exnode_name}` → Module name (e.g. `centrifuge`, `incubator`)
   - `{ExNode Name}` → Same as display name
   - `{category}` → Device role category in `DEVICE_ROLES` (e.g. `centrifuge`, `liquid_handler`)

3. **Customize metadata and operations**  
   - In `__init__.py`: set `DEVICE_ROLES` and `UNIT_OPERATIONS` from the structure and TODOs in the template (see inline examples for centrifuge, liquid handler, incubator, reader).
   - In `primitives.py`: optionally rename the base class; add or replace abstract methods to match your unit operations.
   - In `drivers/mock.py`, `service.py`, `models.py`, `adapters/rest.py`: follow the template’s patterns; add one handler and (if needed) one request model per unit operation. The template wires every manager and `get_database_manager(device_category=...)` to `DEVICE_CATEGORY` in `constants.py`, which defaults to the `{exnode_name}` placeholder.
   - In `constants.py`: set `DEVICE_CATEGORY` to the `device_types.category` value the target database really uses for this device, which is not always the package name (a plate reader package might use `"imaging"`, for example). A category value maps to one ExNode Type only.

4. **Register what the registry cannot discover**  
   The ExNode Type **registry auto-discovers** any package under `ex_node_types/` that has an `adapters/` directory, and the API mounts its REST router at `/{name}` on startup. The rest is wired by hand, in the same change:
   - **Category maps**, when your database's category word differs from the type name: `CATEGORY_SYNONYMS` in `src/execution_node/core/database.py`, `dbCategoryToExnodeName` in `ui/src/lib/exnodeTypes.ts`, and `EXNODE_DEVICE_CATEGORIES` in `ui/src/lib/exnodeDeviceCategories.ts`. Without them discovery falls back to "any device on this PC" and can bind the wrong device.
   - **`TASK_TYPE_MAP`** in the type's `constants.py`: one entry per `task_type` its operations pass to `_run_tracked`. An unmapped task type is silently filed as `manual_command`.
   - **`/release_e_stop`** next to `/stop` (the template's router generates it from `release_handler`), and a release tool next to the stop tool in `adapters/mcp.py`.
   - **The UI registry entry:** `ui/src/exnode-registry/<name>.ts` plus `index.ts`, `SUPPORTED_EXNODES` in `ui/src/lib/exnodeTypes.ts`, calls in `ui/src/lib/api.ts`, and pages under `ui/src/pages/controls/`. Two tests in `tests/test_api.py` fail until the UI maps know the type.

5. **Verify**  
   Start the API and check `GET /ready` and `GET /{name}/status`. Use the mock driver to test without hardware.

**References:**
- **Template:** `templates/exnode_type/` — single source of truth; works on any branch without an existing ExNode Type
- **Example (optional):** `src/execution_node/ex_node_types/centrifuge/` — when available on your branch, use as a working reference
- **Step-by-step:** `templates/README.md` — section "Creating a new ExNode Type (zero-code / minimal code)"

**Optional — resources / occupancy:** If the device has named slots or stations, add a type-local **`resource_manager.py`**, wire it in **`initialize`/`connect`** with `device_id`, seed **`storage_locations`** (idempotent SQL), and document constants to match DB rows. See **`docs/MANAGERS.md`**, **`docs/DB_AND_PERSISTENCE.md`**, and **`db/04_bootstrap_centrifuge_resources.sql`** as a pattern.

**Invariants (do not add):**
- No `database.py` or `executor.py` in the ExNode Type; use `execution_node.core.database` and `execution_node.core.executor` only.
- No UI code inside the ExNode Type; the UI is a separate service that calls the REST API.
- No device-specific executor; one core executor per process.

---

## Scope

Use this when you want to:
- scaffold or extend an ExNode from the template (with or without an existing ExNode Type on the branch),
- wire API/UI/Prefect consistently,
- and verify the same expected outputs every time.

This runbook assumes current repo structure and conventions in `cursor.rules`.

---

## Preconditions (must be true before starting)

1. Start from a known branch and capture commit SHA:
   - `git rev-parse --abbrev-ref HEAD`
   - `git rev-parse HEAD`
2. Ensure Docker Desktop is healthy if UI/Prefect checks are required.
3. Ensure API expectations are clear:
   - global health: `/ready`, `/status`
   - ExNode endpoints under `/{exnode}/...` on the API (the `/api/{exnode}/...` form only works through the UI proxy, which strips `/api`)
4. Confirm DB/bootstrap assumptions (local vs existing DB).

---

## Agent Prompt Contract (copy/paste)

Use this exact structure in your request to the agent:

1) **Target and source**
- ExNode type to build (or update), e.g. centrifuge, incubator
- Source: **template only** (`templates/exnode_type/`). If an existing ExNode Type (e.g. centrifuge) exists on the branch, it may be used as an optional reference; the template alone is sufficient.

2) **Required outputs**
- backend (service + REST adapter)
- frontend integration (controls + API payload compatibility)
- Prefect flows/deployments
- docs and rules updates

3) **Hard constraints**
- no direct hardware access outside executor/service layer
- adapters are translator-only
- support simulator pass-through if needed
- Prefect deployment tags must include `device_tag:<id>` or fallback `device_tag:xx`

4) **Verification commands to run**
- API health/ready
- UI availability
- Prefect deployment listing/logs

5) **Acceptance checklist**
- exact endpoints available
- expected deployments visible
- expected tags visible
- no linter/syntax errors in changed files

---

## Mandatory Validation Sequence

After agent changes, require these checks in order:

1. **Syntax/lint checks**
- Python compile/lint for changed Python files
- UI lint/type checks for changed TS/TSX files

2. **Backend readiness**
- `GET /ready` succeeds
- `GET /{exnode}/status` succeeds (direct to the API; via the UI proxy it's `/api/{exnode}/status`)

3. **UI availability**
- UI endpoint responds on configured port

4. **Prefect reproducibility**
- worker container rebuilt/recreated
- logs show expected deployment names
- logs/tags include `device_tag:*`

5. **Docs/rules consistency**
- any behavior change reflected in:
  - `cursor.rules`
  - `docs/ADAPTERS.md`
  - `docs/TROUBLESHOOTING.md`
  - this runbook when process changes

---

## Required Deliverables from Agent

Every substantial change request should end with:
- changed file list,
- exact runtime evidence summary,
- remaining risks/open assumptions,
- next command(s) to reproduce from clean state.

If any item cannot be verified, agent must explicitly mark it as unverified.

---

## Common Failure Modes

- stale container/image serving old flow definitions
- mixed endpoint assumptions (`/api/ready` vs `/ready`)
- missing payload body for BaseUnitOp-based POST endpoints
- missing deployment-level `device_tag:*` tag
- doc updates done in one file but not reflected in rules

See `docs/TROUBLESHOOTING.md` for concrete command-level recovery steps.

