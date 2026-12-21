# New ExNode Checklist
> ExNodeFactory Documentation

Every file a new ExNode Type touches, in the order you will reach them. Several of them live outside the package, and missing one rarely raises an error: the device dropdown comes up empty, the wrong control panel is drawn, or the node connects the mock instead of the instrument. Tick each line off as you go.

**A new vendor or model for a category the repo already has** is a new driver under that package, not a new type: do steps 2, 5, 7 and 8 against the existing package and its existing area test file.

How to fill each file in is in [`templates/README.md`](../templates/README.md); the rules behind each line are in `cursor.rules`.

## 1. The package

- [ ] `src/execution_node/ex_node_types/<name>/`, copied from `templates/exnode_type/`, placeholders replaced.
- [ ] `__init__.py`: `EXNODE_TYPE_NAME`, `EXNODE_DISPLAY_NAME`, `EXNODE_TYPE_VERSION`, `DEVICE_ROLES`, and a `UNIT_OPERATIONS` entry per operation (priority and parameters included; the MCP server is generated from it). No operation uses a standard route's name (`stop`, `connect`, `disconnect`, `status`, `ready`, `release_e_stop`).
- [ ] `constants.py`: `DEVICE_CATEGORY`, a `TIMEOUT_<OP>` and larger `TIMEOUT_<OP>_GUARD` per operation, a `TASK_TYPE_MAP` entry per operation. A slot where one node hands a plate to another has the same name on every node.

## 2. Drivers

- [ ] `drivers/mock.py` implements every abstract method, including a latching `emergency_stop`.
- [ ] `drivers/<vendor>.py` for the real instrument, registered with `register_driver`. `emergency_stop` sends the device's halt command. Deployment facts (IP, port, paths) come from the device row's `configuration`, not from code.
- [ ] If the vendor SDK must own the process main thread (a COM control, for example): a `__main__.py` that installs `MainThreadExecutor` and serves HTTP from a background thread, and a thread check at the top of the driver's `initialize`. See [`ARCHITECTURE.md`](ARCHITECTURE.md) §3.4.
- [ ] A vendor SDK that is an optional dependency gets an extra in `pyproject.toml` `[project.optional-dependencies]`, and the Docker note on `EXNODE_EXTRAS` in `docker-compose.yaml` says which extras a node of this type needs.

## 3. Service and REST

- [ ] `service.py`: one `@unit_operation` function per operation, through `_run_tracked`, using `_require_driver()`.
- [ ] `models.py`: a request model per operation, subclassing `BaseUnitOpRequest`.
- [ ] `adapters/rest.py`: each operation in `_UNIT_OP_REQUESTS` and `_UNIT_OP_CALLS`. Any hand-mounted route that touches hardware or writes a task is a POST; a GET reads memory only.

## 4. Category and discovery

- [ ] The category your device row uses is one your database's `device_types.category` accepts, and maps to no other type.
- [ ] If that category differs from the module name, the same change adds it to all three maps: `CATEGORY_SYNONYMS` in `src/execution_node/core/database.py`, `dbCategoryToExnodeName` in `ui/src/lib/exnodeTypes.ts`, and `EXNODE_DEVICE_CATEGORIES` in `ui/src/lib/exnodeDeviceCategories.ts`. They must agree, or discovery binds a different device or the UI draws another type's panel.

## 5. Database seed

- [ ] `db/NN_<name>_seed.sql`, numbered after the last file in `db/`: the device type (with the name your database already uses for that model, character for character), the device with `configuration` naming its `driver`, and the PC rows. Idempotent with `WHERE NOT EXISTS`. Only placeholder IPs (`192.0.2.x`, `198.51.100.x`, `203.0.113.x`); a contract test rejects anything else.
- [ ] If the type has named positions: `db/NN_bootstrap_<name>_resources.sql`, whose names and numbers match the constants.
- [ ] Any table of the type's own goes in the same database, created by a numbered `db/NN_*.sql` file. One database is all a new type needs; pointing the core at separate databases is a deployment choice (see `docs/DB_AND_PERSISTENCE.md`).
- Do not register a real device with `POST /db/bootstrap`: it writes no driver, so the device connects the mock.

## 6. UI

- [ ] `ui/src/exnode-registry/<name>.ts`, and its entry in `ui/src/exnode-registry/index.ts`.
- [ ] The type in `SUPPORTED_EXNODES` (`ui/src/lib/exnodeTypes.ts`), plus the category maps from step 4.
- [ ] Calls in `ui/src/lib/api.ts`, and a controls page under `ui/src/pages/controls/` if the generic one is not enough. Controls the driver does not support are hidden using `supported_operations` from `/status`.

## 7. Tests

- [ ] One area test file for the type, e.g. `tests/test_<name>_<area>.py`; a later driver for the same type extends it instead of adding a file.
- [ ] The repo-wide checks pass: `tests/test_api.py` (fails until the UI maps know the type) and `tests/test_exnode_contracts.py` (every REST route calls a service function that exists, and every `/stop` has a `/release_e_stop`).
- [ ] With the mock: connect, status, ready (shows `session_device_id`), one operation, stop, release, disconnect.

## 8. Docs

- [ ] `docs/<NAME>_EXNODE_GUIDE.md` from `templates/docs/EXNODE_GUIDE_TEMPLATE.md`, linked from both `docs/README.md` and the root `README.md` (a contract test fails otherwise).

## 9. Optional: Prefect

- [ ] `adapters/prefect.py` (tasks that call the REST API) and `flows/<name>_flow.py`, following `flows/centrifuge_spin_flow.py`: each flow checks its preconditions before the first hardware step, and its deployment tags follow [`ADAPTERS.md`](ADAPTERS.md) (Prefect Deployment Tags).
- [ ] The flow in `FLOWS` in `docker/adapters/prefect/start.sh`, and the adapter in `_PREFECT_ADAPTERS` in `tests/conftest.py`.

## 10. Optional: MCP

- [ ] `adapters/mcp.py`. A stop tool needs a release tool next to it, for the same reason the REST routes do.
