---
name: scaffold-exnode
description: Conversationally scaffold and wire hardware into the execution_node_factory repo, either as a new ExNode Type for a device category the repo has no package for, or (more commonly) as a new DRIVER for a new vendor/model under an ExNode Type that already exists. Gathers device identity, driver details, primitives, unit operations, and resources, then produces a working package or driver with a mock variant, capability gating, mounted REST endpoints, DB seeds, UI wiring, optional Prefect flows and MCP tools, tests in the area's test file, and the ExNode guide doc. Use this skill whenever the user mentions adding a new ExNode, integrating or wiring up a lab device (centrifuge, liquid handler, incubator, plate reader, imager, robot arm, pipettor, barcode reader, spectrophotometer, shaker, etc.), says "we got a new <vendor/model>" for a category already in the repo (e.g. a different incubator model when incubator/ exists), or opens/creates files under src/execution_node/ex_node_types/<new_dir>/, an ex_node_types/*/drivers/ directory, or templates/exnode_type/, even if they don't use the word "ExNode" explicitly. Do NOT trigger for changing the behaviour of a driver that already exists (editing centrifuge UOs, debugging the centrifuge mock or the incubator's PLR_inheco driver), or for work on core/shared infrastructure (executor, managers, adapters base classes).
---

# Scaffold a new ExNode

Help the developer go from "I have device X" to "I have a working ExNode with a mock driver, a real driver wired to the vendor SDK, REST endpoints mounted by the API, a DB seed that names the real driver, and a guide doc."

The work runs in this order, and the sections below follow it: interview, package, drivers, service, REST, DB seed, UI, Prefect and MCP (if asked for), tests, smoke test, guide.

**This is conversational, not one-shot.** Walk the user through requirement gathering step-by-step and confirm each section before moving on. Do not generate code until you have enough information about the device and its primitives to do it correctly — half-scaffolded packages that don't match the SDK are worse than taking one more turn to ask.

---

## When to walk the user through this

Trigger enthusiastically on any of:

- "add/create/scaffold a new ExNode", "wire up device X", "integrate <hardware>", "build an ExNode for …"
- "we just got a new <device category>, want to get it controllable"
- **"we got a new `<vendor/model>`"** where the repo already has an ExNode for that *category* (a second incubator model when `incubator/` exists, a real centrifuge when `centrifuge/` has only its mock). This is the **new-driver path**, not a new ExNode Type: jump to *Adding a driver for a new device model* below. It is the most common request, and the most commonly got wrong.
- User creating/editing files under `src/execution_node/ex_node_types/<new_pkg>/` that don't yet exist on main
- User browsing `templates/exnode_type/`

Skip when:

- User is changing behaviour of an **existing driver** (a centrifuge UO tweak, debugging the `PLR_inheco` driver). That is not scaffolding. Adding a *new* driver alongside it is.
- User is working on core infra (`src/execution_node/core/*`, executor, manager base classes, adapter base contracts).

---

## Before anything else: read the authoritative sources

The repo has a detailed build contract. Don't invent conventions — extract them. On the first turn of a scaffold session, read these in order so your answers match the repo's current rules:

1. `templates/README.md` — what gets copied, placeholder list, key patterns
2. `docs/AGENT_ZERO_CODE_EXNODE.md` — the build runbook + agent contract
3. `docs/ARCHITECTURE.md`: the sections "Execution Node Core (shared framework)", "Execution Node Types vs Execution Node Instances" and "Single-Threaded Execution Model"
4. `docs/UNIT_OPERATIONS.md` — UO contract
5. `docs/MANAGERS.md` — TaskManager/LogManager/StatusManager APIs and `device_category`/`source_name` conventions
6. `docs/PRIORITY_AND_SAFETY.md` — P0/P1/P2/P3 priority classes
7. `docs/DB_AND_PERSISTENCE.md` — device/`device_types` ontology + category rules
8. `docs/ADAPTERS.md` — REST (required), MCP/Prefect (optional) contracts
9. `cursor.rules` — repo-specific constraints (layering, simulator, tagging, etc.)
10. `docs/SENSOR_PIPELINE.md` — only if the device has sensors
11. `docs/STATE_MODEL.md` — device state lifecycle
12. `docs/MULTI_DEVICE_NODE.md` — ExNode boundary rules; read this whenever the device might be **physically coupled** to another (shared envelope, real-time coordination, or a safety interlock). It decides whether you scaffold a NEW ExNode Type or a nested SUB-DEVICE under an existing one.

Always consult `templates/exnode_type/` as the scaffold source of truth and the two live ExNode Types under `src/execution_node/ex_node_types/` as working references: `centrifuge/` (a `mock` driver only, resource-managed rotor buckets and a transfer station, a REST, MCP and Prefect surface, the flow in `flows/centrifuge_spin_flow.py`) and `incubator/` (a real `PLR_inheco` driver over the async pylabrobot SDK plus `mock`, per-driver capability gating and setpoint limits, the fullest resource-manager persistence contract, a P3 sensor stream).

The template was rebuilt on 2026-11-11 and is now ahead of the live types in several places: its REST adapter is built entirely on the shared router (including `/connect`, `/release_e_stop` and `/ready`), its connect forwards `driver` and `device_id` and resolves the driver from the device row, and its replies keep operation data. When a live type does one of these by hand, follow the template, not the live type.

---

## Adding a driver for a new device model (the common path — read this first)

Most "we got a new device" requests are **a new driver inside an existing ExNode Type**, not a new type. Get this triage right before anything else; it decides the whole shape of the work.

**The rule:** one ExNode Type per device **CATEGORY**, one driver per **vendor/model** inside it. A second incubator model is a new *driver* under `incubator/`, beside `drivers/PLR_inheco.py`; a real centrifuge is a new driver under `centrifuge/`, beside `drivers/mock.py`. Only reach for a new ExNode Type when the device is a category the repo has no package for.

Three near-misses, all resolved elsewhere (do not re-litigate them here):
- Same category, different vendor → **new driver** (this section).
- Same hardware, different SDK → new driver, named after the **access stack** (`PLR_inheco.py` reaches the Scila through pylabrobot; a second route to the same Scila gets its own prefix), because the vendor no longer disambiguates.
- Physically coupled to another device (shared envelope, real-time coordination, safety interlock) → **sub-device**, see `docs/MULTI_DEVICE_NODE.md`.

### Confirm the shape, then do these in order

Ground every step in the existing package: read its `primitives.py` and one existing driver before writing anything. Worked example: the Scila under `incubator/` (`drivers/PLR_inheco.py`, `db/09_inheco_scila_seed.sql`, `db/10_bootstrap_inheco_resources.sql`).

1. **The driver file.** `ex_node_types/<category>/drivers/<vendor_or_model>.py`, subclassing the package's existing `*DriverBase`, ending with `register_driver("<name>", <Class>)`. If the new model's capabilities differ from what the existing `"mock"` models, also register a **mock** variant for it (`register_driver("mock_<model>", Mock<Model>Driver)`): CI and the simulator need a mock that behaves like the machine. If the package maps device types to drivers (`DEVICE_TYPE_DRIVERS` in `incubator/drivers/__init__.py`), add the new driver to its device type's entry, or the connect dropdown never offers it and a connect that names it explicitly is refused.

2. **Protocol code goes in `vendors/`, not the driver.** If the device speaks a raw protocol (serial telegrams, a custom TCP dialect), put framing/parsing in `ex_node_types/<category>/vendors/<name>/` as pure functions with no I/O, and keep the driver as the thing that owns the connection. That is what makes the protocol testable without hardware.

3. **Declare what the model CANNOT do.** A new model rarely supports every UO the category defines. Set `UNSUPPORTED_OPERATIONS: ClassVar[frozenset[str]]` on the driver; `supported_operations()` subtracts it and the service refuses those task types up front (`_capability_error()` in `incubator/service.py`). **Never** let an unsupported UO reach the driver and fail as a device error — an orchestrator cannot tell "this machine has no such feature" from "the machine broke".

4. **Per-driver physical limits belong on the driver.** Different models have different safe ranges, and a range hardcoded for one is a hazard on another. The incubator does this with `SETPOINT_RANGE_C: ClassVar[SetpointRange]`.

   **Type-check it when you read it back.** `getattr(driver, "LIMIT", DEFAULT)` never reaches its default on a `MagicMock`: the mock answers `.contains()` with a truthy mock, so *every* value passes validation and the guard silently disappears in exactly the tests meant to protect it. Use `isinstance` and fall back explicitly (`_setpoint_range()` in `incubator/service.py`).

5. **Resources, if the layout differs.** A model with different slots needs its own layout (its own `DEFAULT_RESOURCES`-style list) and possibly its own resource-manager subclass. Occupancy is **three-state** whenever the hardware cannot prove a slot is empty: `occupied` / `available` / `unknown`. Reporting `unknown` as `available` tells a scheduler it can load a full incubator.

6. **DB seed.** An idempotent `db/NN_<model>_seed.sql` for the device row (driver name must match the `register_driver` string) plus `db/NN_bootstrap_<model>_resources.sql` for its locations. `NN` is the next free number in `db/`, and the prefix stays: files run in filename order. The device seed guards every insert with `WHERE NOT EXISTS`, as `db/03_centrifuge_seed.sql` does. The resource bootstrap uses `ON CONFLICT (device_id, location_number) DO NOTHING`, as `db/10_bootstrap_inheco_resources.sql` does. Either way, re-running changes nothing. The full seed checklist is in step 14 of *Scaffold step by step*; it applies to a new driver too. Never hardcode serials, ports or IPs in Python: they come from the DB (`cursor.rules`). **Any placeholder IP you ship must be one that cannot match a real host**: `192.0.2.x`, `198.51.100.x` or `203.0.113.x` (RFC 5737 documentation ranges) for LAN/host addresses, `100.64.0.0` for Tailscale, a visibly fake sentinel like `TODO-VENDOR-HOST` for hostnames. Never `192.168.x.x` or `10.x.x.x`. Discovery resolves this node's `device_id` by matching local IPs against `device_ip_addresses`, so a placeholder that happens to be some *other* machine's address resolves the WRONG device, and nothing raises, because the task/log/status managers are best-effort. The node drives the hardware correctly while the dashboard stays empty.

   **The seed MUST set `configuration.driver` explicitly**: `'{"driver": "<your register_driver name>", ...}'::jsonb`. Every ExNode Type's driver resolution ends its chain at `mock`, so a row that omits it gets a **simulated** driver: the node connects, reports READY, completes UOs and writes healthy task rows while the hardware does nothing. That is the same hazard as `fallback_to_mock` (below), arriving through the database instead of through code, and it is quieter because nothing failed. Do not rely on a `device_type`→driver table to supply it: no driver resolution in the repo guesses a driver from the device type, for exactly this reason (the incubator's `DEVICE_TYPE_DRIVERS` only limits which drivers may be chosen for a device, it never picks one). If you add a fallback-to-mock path of your own, **log a warning naming the device and what to set** (`resolve_driver` in `centrifuge/drivers/__init__.py`).

   Seeds are INSERT-only and run automatically **on first database init only**, in filename order. So editing a seed fixes new deployments and does **not** touch a database already running. When the device row already exists (the lab registered it before this driver did), give the user the `UPDATE devices SET configuration = configuration || '{"driver": "<name>"}'::jsonb WHERE ...` to run by hand against each existing deployment, naming the row the way the lab does.

7. **UI adapts to capabilities; it is not forked per model.** Read `supported_operations()` and hide what the connected driver cannot do: one controls page, capability-gated (`ui/src/pages/controls/incubator/useIncubatorCapabilities.ts`). Do not copy a controls page per model.

8. **If the device already publishes telemetry, match it.** A machine whose own backend publishes to the lab broker has a `sensor_type` string the dashboard **routes on**. Reuse it verbatim (`SENSOR_TYPE_BY_DRIVER` in `incubator/telemetry.py` maps each driver to its string; a new driver gets an entry there), or the migration silently removes telemetry the lab already had.

9. **Tests go in the existing area-scoped file**, not a new file per driver: extend `tests/test_<category>*.py` (for the incubator, `tests/test_incubator_drivers.py`). Cover: the capability refusal, the per-driver limit, the protocol parsing (no hardware), and anything three-state.

10. **Install, threading and docs.** A new vendor SDK gets its own `pyproject.toml` extra (see step 8 of *Scaffold step by step*), so a node running only the other model does not install it. If the SDK must own the main thread and the package has no main-thread entry point yet, that step applies too. Add the driver to the type's guide doc, when it has one; otherwise write the guide (see the final step).

### What you do NOT do on this path

- Do not copy `templates/exnode_type/` — the package exists.
- Do not add an ExNode Type directory, a new REST prefix, or a new registry entry.
- Do not widen the base class for one model's quirk. Prefer `UNSUPPORTED_OPERATIONS` and driver-level constants.
- Do not change another driver's defaults to make yours fit.

---

## The interview (ask in order, confirm before proceeding)

Each stage depends on the previous. Ask one stage at a time, summarize what you captured, and wait for the user to say "go" (or equivalent) before moving on.

### 1. Device identity

- **Module name = device CATEGORY, not the specific product.** Short, lowercase name of the *kind of thing* (e.g. `centrifuge`, `incubator`, `shaker`, `liquid_handler`), NOT the vendor/model (`scila`, `multidrop`, `microlab_prep`). This becomes `src/execution_node/ex_node_types/<name>/` and the URL prefix `/<name>/`. The matching repo precedent is `ex_node_types/incubator/` containing `drivers/PLR_inheco.py`: one package per category, driver files inside disambiguate products. Don't prematurely collapse the category into a single product (e.g. don't use `scila/` just because the lab currently only has one incubator model); it blocks adding a second product later without a rename. If the user proposes a product-named module (`scila`, `multidrop`, `microlab_prep`), push back with the right category name and confirm before scaffolding.
- **Display name**: human-readable (e.g. `Centrifuge`, `Incubator`, `Liquid Handler`).
- **Category** (`DEVICE_CATEGORY` in `constants.py`): the `device_types.category` value of this device's rows. Discovery, the device-row lookup and every manager filter on it, so it **MUST** be a value the deployment's database accepts for `device_types.category` (check its constraint, or ask the user what their database uses). Cross-check against `docs/DB_AND_PERSISTENCE.md`. If the user wants a category the database does not accept, flag it: the value has to be accepted before any row can use it.
- **One category value, one ExNode Type.** Discovery and the UI map a category value to exactly one type, so a value another type already maps (check `CATEGORY_SYNONYMS` in `core/database.py` and the UI maps) cannot be reused. If the database files the new device under a value another type owns, stop and ask: either the device is filed under another value, or it really belongs to that other type (then it is the new-driver path).
- **When the database's category word differs from the module name** (it says `mixing`, the package is `shaker`), the mapping goes in three places in the same change: `CATEGORY_SYNONYMS` in `core/database.py` (backend discovery and flows), `dbCategoryToExnodeName` in `ui/src/lib/exnodeTypes.ts`, and `EXNODE_DEVICE_CATEGORIES` in `ui/src/lib/exnodeDeviceCategories.ts`. Missing the first one makes discovery find no device; missing a UI one empties a dropdown, with no error either way.
- **The `device_types.name`** for this model, exactly as the user's database writes it (if a row already exists). A seed that guards on a slightly different name inserts a duplicate type or updates nothing.

Before moving on, restate (`module_name`, `display_name`, `category`, `device_types.name`) and ask the user to confirm.

**Multi-device check (do this now, before committing to a package):** Ask whether this device is *physically coupled* to a device an existing ExNode already controls: a shared motion envelope, a need for real-time coordination, or a **safety interlock** with it. If yes, this is likely NOT a new top-level ExNode Type: read `docs/MULTI_DEVICE_NODE.md` and scaffold it as a **nested sub-device** under the existing ExNode instead (for example, a camera mounted on a robot arm whose grasp check decides whether the arm may lift). No shipped ExNode Type has a sub-device, so the layout comes from that doc and the registry rather than from a live example. A sub-device lives at `ex_node_types/<parent>/<sub_device>/` with its own `primitives.py`/`drivers/`/`service.py`, connects independently but shares the parent ExNode's single executor thread, and its interlock lives in the parent's `service.py`. Registry discovery only registers top-level dirs, so a nested sub-device is intentionally not a standalone ExNode Type. Key differences from a normal scaffold: the sub-device's UOs are namespaced into the parent's `UNIT_OPERATIONS`, its routes mount under the parent (`/<parent>/<sub_device>/*`), the parent declares a second entry in `DEVICE_ROLES`, and any interlock is wired as off-executor wrappers around the parent's decorated UOs (so a stop/park action can itself use the shared executor without deadlock).

### 2. Driver details (for the real driver)

**Critical: get the real Python API before writing any driver code.** Vendor naming varies wildly ("SDK", "DLL", "bindings", "API") and vendor-shipped Python modules are frequently thin wrappers over COM/DLL, async SiLA clients, or don't exist at all — the lab may be using a community library instead. Nail down the concrete import surface first.

Ask, in this order:

1. **Is there a known community/open-source Python library for this device?** Check first, before assuming the vendor ships bindings. The most common ones in lab automation:
   - **pylabrobot**: hardware-agnostic SDK covering many devices (liquid handlers, plate readers, centrifuges, some Inheco hardware, etc.). The incubator's `PLR_inheco` driver uses it. If the lab already uses pylabrobot for anything, they almost certainly want to use it here too. Ask: "Do you use pylabrobot in this or another app? If yes, what's the import path for this device?" (e.g. `from pylabrobot.storage.inheco.scila import SCILABackend`).
   - SiLA2 clients (`sila2` package) — many modern lab devices are SiLA-compliant.
   - Device-family libraries (`opentrons`, `labelle`, etc. depending on domain).
2. **Ask for the exact import line and class name** the real driver will use. Not "the vendor DLL" — literally `from x.y.z import Foo`. If the user doesn't know, ask them to paste a working snippet from another app where they already use this device, or point to the library's source.
3. **Ask for the method surface** of that class — connect, set_temperature, open_drawer, etc. Either from docs, a link to the source file, or a reference implementation. You need real method names and signatures to write glue that compiles against the library.
4. **Connection + auth + threading** as above, but these are usually encoded in the library (pylabrobot backends, for example, typically wrap the IO layer themselves).
5. **Thread affinity.** Ask plainly: "Must the SDK's calls come from the process main thread?" Some COM / ActiveX controls hang or fail when called from a background thread. If yes, the package ships a main-thread entry point; see step 8 of *Scaffold step by step*.
6. **Install footprint.** Which pip packages does the real driver import? A vendor SDK becomes a `pyproject.toml` optional extra; see step 8.
7. **Known quirks**: reconnection behavior, whether the library is async (`await` in the backend, which means the driver's sync primitives submit each coroutine to an event loop of their own; reuse `AsyncLoopBridge` in `incubator/drivers/_async_bridge.py`, as `PLR_inheco` does, rather than writing a second bridge), whether it needs a specific Python version, licensing gotchas.

**Never fabricate a driver API.** If you don't know the exact method names and signatures of the library the user will plug in, stop and ask before writing any driver code. A driver that references `self._backend.open_drawer(1)` when the real method is `await self._backend.open_position(1)` is worse than no driver at all — it looks correct to review but blows up at runtime. When in doubt, ask the user to paste the `__init__` and a couple of method signatures from the backend class, or to link you to the source file.

**Always scaffold a `drivers/mock.py`** in addition to the real driver, even if the user only asked for the real one. Mock is the CI/simulation driver, requested explicitly via `driver="mock"` or `simulator=True`. It is also available as an **opt-in** fallback when a real driver fails to init (`fallback_to_mock=True`), but that must **NOT** be the default: a failed real connection must return `success=False`, not silently substitute a mock and report success (an orchestrator would believe a physical action happened when it did not). See `src/execution_node/ex_node_types/centrifuge/service.py` (`fallback_to_mock` defaults to `False`; the `_try_driver("mock")` branch runs only when opted in). Never ship an ExNode with only one driver.

**Driver-file naming**: inside the category package, name each real driver file after the specific **vendor or product** it drives, whichever disambiguates best if the lab later adds a second driver in the same category. A real centrifuge driver for a hypothetical "Acme C10" would be `centrifuge/drivers/acme_c10.py` (class `AcmeC10Driver`, `register_driver("acme_c10", ...)`): the *product* inside the `centrifuge/` *category*. The filename should tell a reader *what is being controlled* at the product/vendor level; the library in use is visible in the imports (`from pylabrobot... import ...`) and is an implementation detail. Keep `drivers/mock.py` as the mock; its filename is already unambiguous.

**When the product name stops disambiguating, name the access stack instead.** If two drivers control the *same* hardware through different SDKs, the vendor/product no longer tells the two apart, so prefix the stack. The repo's example is the Inheco Scila incubator: `ex_node_types/incubator/drivers/PLR_inheco.py` (`register_driver("PLR_inheco", ...)`) names pylabrobot, the stack it goes through, so a second route to the same Scila (a vendor DLL, a SiLA client) gets its own prefix beside it instead of making a plain `inheco.py` ambiguous. This is the exception to "the library is an implementation detail": it stops being an implementation detail once it is the only thing distinguishing two drivers.

**"A second driver in the same category" means another VENDOR/MODEL of the same device (e.g. a Thermo incubator alongside the Inheco one), NOT a physically distinct second device.** If the device is a separate device that happens to be mounted on/inside another device (e.g. a grasp-verification camera on a robot arm), that is a **multi-device ExNode / sub-device** question, not a second driver: see stage 1's multi-device check and `docs/MULTI_DEVICE_NODE.md`. A sub-device gets its OWN base class and driver registry in a nested package (`<parent>/<sub_device>/drivers/`), not another file in the parent's `drivers/`.

### 3. Driver capabilities → primitives

Ask: **what does the vendor SDK / hardware expose?** List every operation the SDK call surface supports that is relevant to this device. These become the abstract methods in `primitives.py`.

Examples to prompt with (never dictate — match what the actual SDK offers):

- Centrifuge: `initialize`, `disconnect`, `get_status`, `home`, `park`, `door_open`, `door_close`, `spin`, `emergency_stop`.
- Liquid handler: `aspirate`, `dispense`, `transfer`, `wash_tips`, `prime`, `pick_up_tip`, `eject_tip`.
- Incubator: `set_temperature`, `set_co2`, `open_door`, `close_door`, `get_environment`.

Some primitives are internal helpers and won't surface as UOs — that's fine. Note which ones in the user's answer.

Confirm the list before moving on.

### 4. Primitives → Unit Operations

From the primitive list, identify which become UOs. Usually 1:1, but sometimes a UO chains multiple primitives atomically. Centrifuge `spin` is the canonical example: it orchestrates `load → close_door → spin → open_door → unload` as a single atomic UO. Ask whether any composite UOs apply.

For each UO, also capture:

- **Priority class** (per `docs/PRIORITY_AND_SAFETY.md`):
  - **P0** emergency — E_STOP, must bypass the executor queue. No `@unit_operation` decorator; runs on caller thread; must call `_TASK_MANAGER.fail_running_tasks(...)` and set driver state. See `stop()` / `_stop_impl()` in the service template.
  - **P1** manual — UI/CLI-driven commands (connect, disconnect, most user-triggered operations).
  - **P2** automation — workflow/Prefect-driven operations.
  - **P3** sensor/background — sensor reads. MUST NEVER block execution.
- **Operation timeout** (`TIMEOUT_X`) and **guard timeout** (`TIMEOUT_X_GUARD`) in seconds. Guard > operation; guard is what the decorator enforces and must cover executor queueing overhead.
- **Inputs** (parameter name + type + default + constraints).
- **Outputs** (what the response dict contains beyond `success`/`message`).

**Reserved names.** `status`, `connect`, `disconnect`, `stop`, `release_e_stop` and `ready` are routes the shared router and the shared UI header already own. No device operation may use one of them. In particular a device's "stop moving" or "stop shaking" is not `stop`: `/stop` is the P0 emergency stop, and the header's E-STOP button posts to it. Name it for what it stops (`stop_shaking`, `stop_spin`, `abort_run`).

Confirm each UO individually if the list is long (>5).

### 5. Managers (opt in per need — don't scaffold what the user doesn't ask for)

The service layer can compose several managers. All of them are **opt-in choices driven by device needs**, not default scaffolding. Ask about each one explicitly, state a sensible default, and only include what the user actually says yes to. Restate the final manager set before moving on so there are no surprises in the scaffold.

**a) Task / Log / Status managers + `_run_tracked()` orchestration.** The DB-backed task/log/status layer that persists operation lifecycle, structured logs, and device status.

- The MANAGERS section of `cursor.rules` wires every service operation through `_run_tracked()` as the canonical repo pattern. Most ExNodes want this.
- **Default: YES** — for any ExNode that should show up in the UI dashboard, emit persistent logs, or have its ops visible via `/db/tasks` / `/db/logs`.
- **Say NO only for narrow cases** — a DB-less testbed, a prototype ExNode whose lifecycle doesn't need to be tracked, an ExNode that will never ship past local dev. If the user says no, note that this diverges from the MANAGERS section of `cursor.rules` and ask them to confirm.
- **If yes:** the template already has module-level `_TASK_MANAGER`, `_LOG_MANAGER`, `_STATUS_MANAGER` built with `device_category=DEVICE_CATEGORY` and `source_name="<module_name>_service"`, and every template UO wraps its `_op` via `_run_tracked(...)`. Keep them.
- **If no:** UOs just execute their `_op` directly; skip the tracked-helper boilerplate.

**b) Direct `DatabaseManager` access in `service.py`** (beyond what Task/Log/Status already wrap under the hood).

- Ask: "Does your service need custom DB queries or writes beyond task/log/status persistence?" (Examples where yes: reading device-specific configuration from `devices.configuration`, querying a shared ontology table, writing to a custom audit table. Rare.)
- **Default: NO.** The three core managers usually cover everything.
- **If yes:** get the handle from `get_database_manager(device_category=DEVICE_CATEGORY, source_name="<module_name>_service")` and never create your own engine: use the shared database handles, which share one connection pool per process. By default everything lives in one database (`DATABASE_URL`); the core can be pointed at separate databases if a deployment needs it (see `docs/DB_AND_PERSISTENCE.md`). Hold a connection only inside `with engine.connect()`. Wrap DB code in try/except with `_log.warning(...)` on failure; the MANAGERS section of `cursor.rules` says never silence DB errors. A lookup the connect depends on refuses instead of degrading: the template's `_load_device_config` raises `DeviceConfigUnreadable` rather than return an empty configuration.

**c) `ResourceManager`** — only if the device has **named physical locations** the ExNode must track (rotor buckets, drawer plates, transfer stations, tip racks).

- Ask: "Does the device have named slots/positions the ExNode needs to reason about (e.g. for validating 'don't load into an occupied bucket')?"
- **Default: NO.** Only scaffold when there's actual occupancy logic to enforce.
- **If yes:** scaffold `resource_manager.py` modeled on `src/execution_node/ex_node_types/incubator/resource_manager.py` (the fullest example of the persistence contract; `centrifuge/resource_manager.py` is a simpler variant). Follow the **persistence contract** in `docs/MANAGERS.md` → *Resource Manager → Persistence contract*. Key rules:
  1. **Instantiate it *inside* `initialize()` after `device_id` is resolved**, never at module import time — the DB-backed constructor needs the id.
  2. Resources are backed by the shared `storage_locations` table (`device_id`, `location_number`, `location_name`). The manager **self-seeds** its rows on connect (`INSERT … ON CONFLICT (device_id, location_number) DO NOTHING`), so **no manual seed step is required** — do NOT tell the user they must run a seed first. Still ship an idempotent `db/NN_bootstrap_<module_name>_resources.sql` (pattern: `db/04_bootstrap_centrifuge_resources.sql`) whose `location_number`/`location_name` match `DEFAULT_RESOURCES`, for out-of-band provisioning of a fresh database.
  3. On persist: **check the UPDATE rowcount** (warn on 0) and **route the typed column** — int plate id → `plate_id` (INTEGER), string barcode/id → `plate_barcode` (TEXT); never a string in `plate_id`.

**d) Sensor stream (P3 background polling)** — only if the device produces **readings that need continuous streaming** rather than just an on-demand UO.

- Ask: "Does the device produce sensor readings (temperature, pressure, position feedback, barcode reads) that should stream in the background at a fixed interval — not just be read on demand?"
- **Default: NO.** An on-demand `read_*` UO is usually sufficient; sensor streams add a background thread, a second `LogManager`, and P3 dispatch plumbing. Only scaffold when persistent streaming is a real requirement.
- **If yes:** read `docs/SENSOR_PIPELINE.md` and `docs/MANAGERS.md` (Sensor Manager). **Compose `execution_node.core.sensor_manager.SensorManager`; never hand-roll a polling loop.** The incubator uses it (`incubator/service.py`), and it already carries the parts that are silent when wrong: telling a BUSY executor from a BROKEN link (by exception *type*, which is race-free), counting only real failures, and caching the last good reading so `/status` never touches hardware. Start from the commented block at the end of `templates/exnode_type/service.py`.

  Ask about poll interval and source name (convention: `source_name="<category>_sensor"`), then **walk these four decisions explicitly — each is safety-relevant and each is silent when wrong.** Do not copy another device's answers; ask.

  | Decision | Field | Get it wrong and… |
  |---|---|---|
  | Does a P0 stop wait for the sensor thread? | `stop(join=False)` on emergency paths | an E-stop pauses for a telemetry read before stopping the device |
  | Does a skip forget failures already counted? | `ReadDecision.SKIP` vs `SKIP_AND_RESET` | failures carry across a skip, and one more declares a healthy link dead (a device that skips reads while it moves reconnects as the motion ends) |
  | How eagerly is recovery retried? | `SensorSchedule.reset_failures_on_loss` | either a dead device is hammered every poll, or an unreachable one waits three more polls per attempt |
  | Does every failed read write a DB row? | `SensorLogging.log_failures` | a 1 s poll writes thousands of near-identical rows over an hour of downtime and buries the trail |

  Also settle: does this stream **publish** telemetry (`SensorHooks.publish`)? Default **no**. Say yes only when something already consumes it — and if the device already had a publisher, the wire format and `sensor_type` string are a **contract** with the existing dashboard, not a choice (`docs/SENSOR_PIPELINE.md` → *The wire format is a contract*).

**Checkpoint before moving on:** restate the opted-in manager set. Example: *"Task/Log/Status + ResourceManager (4 drawers, storage_locations seed) + on-demand read_temperature UO; no direct DB access, no sensor stream."* Wait for the user to confirm before scaffolding.

### 6. Surfaces beyond REST and the UI (opt in per need)

REST is always built. Ask about each of these, and build only what the user says yes to:

- **Prefect.** "Should workflows run this device from Prefect?" If yes, you add an HTTP adapter (`adapters/prefect.py`) and a flow file (`flows/<module_name>_flow.py`). Ask which operations a flow should run and which deployments the lab wants served. See *Prefect and MCP* below.
- **MCP.** "Should an AI agent drive this device through MCP tools?" If yes, you add `adapters/mcp.py`. An MCP surface with a stop tool must also have a release tool, for the same reason REST needs `/release_e_stop`.
- **Custom UI page.** "Is the generic Controls page enough, or does this device need its own page?" Default: the generic page. See the GUI section.

Restate the answers with the manager set before you scaffold.

---

## Check existing scaffolding before copying the template

Before copying `templates/exnode_type/`, look at the live ExNodes under `src/execution_node/ex_node_types/` for the patterns the device needs:

- `centrifuge/`: driver registry and `resolve_driver` (`drivers/__init__.py`), a mock that declares `UNSUPPORTED_OPERATIONS`, a composite UO (`spin_cycle`), a small resource manager with a transfer station, the MCP adapter, the Prefect adapter and `flows/centrifuge_spin_flow.py`
- `incubator/`: a real driver over an async SDK (`drivers/PLR_inheco.py`, `drivers/_async_bridge.py`), per-driver capability gating and setpoint limits (`_capability_error()`, `_setpoint_range()` in `service.py`), the fullest resource-manager persistence contract (self-seed, rowcount, typed columns), a P3 sensor stream with telemetry, and a custom controls page

Neither ships a main-thread entry point; for an SDK that needs one, see step 8. Copy **patterns** from the closest match (driver method structure, init sequence, REST handler shape) on top of the template scaffold. The template is the canonical layout and the live ExNodes are the working references (single source of truth; no separate `examples/` copy to drift).

---

## Scaffold step by step

1. **Copy the template** to `src/execution_node/ex_node_types/<name>/`:
   ```bash
   cp -r templates/exnode_type src/execution_node/ex_node_types/<name>
   ```

2. **Replace all placeholders** in every file:
   - `{EXNODE_NAME}` → display name (e.g. `Centrifuge`)
   - `{exnode_name}` → module name (e.g. `centrifuge`)
   - `{ExNode Name}` → same as display name
   - `{category}` → the DB category from stage 1

3. **Update `__init__.py`**: set `EXNODE_TYPE_NAME`, `EXNODE_DISPLAY_NAME`, `EXNODE_TYPE_VERSION`, `DEVICE_ROLES`, and `UNIT_OPERATIONS`. Each UO dict entry needs `description`, `priority` (P0-P3), `timeout_s`, and `parameters` (each with `type`, and `required` / `min` / `max` / `default` where they apply); the dashboard's generic Controls page and the MCP tools read this metadata. The template's role key is `"primary"`; keep it unless the device has more than one role (a sub-device adds a second entry).

4. **Update `constants.py`**: set `DEVICE_CATEGORY` to the category from stage 1 (the template defaults it to the module name, which is right only when the database uses that word). Add `TIMEOUT_<UO>` and `TIMEOUT_<UO>_GUARD` for every new UO, and a `TASK_TYPE_MAP` entry for every operation. Keep any other device-specific constants (default profiles in `DRIVER_DEFAULT_PROFILES`, resource names) here. If the database's category word differs from the module name, add the `CATEGORY_SYNONYMS` entry in `core/database.py` now, in the same change (stage 1 lists the two UI maps that go with it).

5. **Update `primitives.py`**: add an abstract method per primitive from stage 3, and replace or delete the template's `home` / `park` examples. Keep `initialize`, `disconnect`, `get_status` and the abstract `emergency_stop`. Renaming `DeviceDriverBase` to `<Category>DriverBase` (as `CentrifugeDriverBase` and `IncubatorDriverBase` are) is optional; if you rename it, update every import of it (`__init__.py`, `drivers/__init__.py`, `drivers/mock.py`, `service.py`). If some future model may lack an operation, add `UNSUPPORTED_OPERATIONS` and `supported_operations()` to the base now (pattern: `centrifuge/primitives.py`) and return `supported_operations` from `get_status`, because the UI hides controls from it.

6. **Write `drivers/mock.py`**: implement every abstract method — return plausible success shapes, simulate timing with `time.sleep(…)` where appropriate. End the file with `register_driver("mock", MockDriver)`.

7. **Write `drivers/<vendor>.py`**: real driver against the vendor SDK. Implement every abstract method, `emergency_stop` included: it must send the device's halt command, not only latch the state. Register with `register_driver("<vendor>", <Vendor>Driver)` at module end. Device I/O happens on the executor thread; if the SDK needs the process main thread, see step 8.

8. **Update `drivers/__init__.py`**: import the new vendor driver alongside mock so it self-registers. Guard the import if the vendor SDK is not installable everywhere (CI runs on Linux), so the package still imports. Check, do not rewrite, `resolve_driver`: the template's version already implements the rule (explicit `driver`, then `configuration.driver` from the device row, then `mock` with a WARNING). Never extend it with a guess from the device type.

   **Install footprint.** A vendor SDK the real driver imports becomes an optional extra in `pyproject.toml` `[project.optional-dependencies]`, named for the package or the model (the repo's `incubator` extra installs pylabrobot for `PLR_inheco`), with a comment saying which driver needs it. A Docker deployment installs it by adding the extra to `EXNODE_EXTRAS` in `.env` (`docker-compose.yaml` passes it to the build; `env.example` shows the form). Name the extra in the seed's header comment and the guide.

   **Main-thread SDKs (from stage 2).** When the SDK's calls must come from the process main thread, switch the template's `__main__.py` to its "OPTION B": it installs `MainThreadExecutor` (core/executor.py) with `set_executor`, calls `start_on_main_thread()`, serves HTTP from a background thread and gives the main thread to `run_forever()` (or to `drain_queue()` from the SDK's own event loop, for Qt). No shipped type uses this mode, so `docs/ARCHITECTURE.md` (vendor stacks that need the main thread) and the `MainThreadExecutor` docstring are the references. The node then starts with `python -m execution_node.ex_node_types.<module_name>`, never with uvicorn. The real driver's `initialize` checks `threading.current_thread() is threading.main_thread()` first and refuses, naming that command, when it is not, so a node started the wrong way fails with an instruction instead of a hang.

9. **Write UOs in `service.py`**. First check what the template already does, and keep it: connect (`initialize`) forwards `driver` and `device_id`, discovers the device id when none is given (`_discovered_device_id`), resolves the driver through `resolve_driver`, refuses when the device row cannot be read (`DeviceConfigUnreadable`), refuses a second connect while a session is open, and defaults `fallback_to_mock` to False. `disconnect` and `release_e_stop` clear the driver, driver name and bound device id (`_clear_session`), so `/ready` stops reporting a held device. `get_ready_status` publishes `ready`, `driver`, `driver_type`, `driver_initialized` and `session_device_id`. None of this is yours to write; it is yours not to break. Then add the device's operations:
   - Each UO is a plain `def`, decorated with `@unit_operation(timeout_s=TIMEOUT_X_GUARD)`. The decorator dispatches to the executor; never call `get_executor()` or `executor.call(...)` by hand.
   - Body builds `def _op(): …` that starts with `driver = _require_driver()` and calls primitives; passes `_op` to `_run_tracked(name=…, task_type=…, parameters=…, simulator=simulator, fn=_op)`. The template's commented "your_operation" block is the pattern.
   - Raise `OperationRejected` (core/errors.py) for a request the node declines before touching the device (not connected, unsupported, a failed precondition). `_run_tracked` then puts the status back to offline or idle, and REST answers `success: false` with the reason. Any other exception is a fault and latches the status to error, which is right only when the device may have done something.
   - `task_type` values need a `TASK_TYPE_MAP` entry whose value is in `VALID_TASK_TYPES` (core/constants.py), which mirrors the DB `valid_task_type` constraint.
   - P0 emergency ops: **no decorator**, call `_TASK_MANAGER.fail_running_tasks(...)` inside, set driver state. Pattern: `stop()` / `_stop_impl()` in the service template. `release_e_stop` is undecorated too; the template already has it.
   - `get_status` reads cached fields only, never the device: it runs off the executor, concurrently with operations.

10. **Write `models.py`**: rename `NodeConnectRequest` for the device if you like (it already carries `driver`, `device_id`, `profile`, `simulator` and `fallback_to_mock`) and add a request model per UO that takes parameters, subclassing `BaseUnitOpRequest` from `execution_node.adapters.rest` so `simulator` and `timeout_s` come with it. Put the physical bounds on the fields (`ge` / `le`), so a bad value is refused before a task row exists.

11. **Wire `adapters/rest.py`**. The template is already built on `create_exnode_router(ExNodeRouterConfig(...))`, which generates `GET /status`, `POST /connect` (with the template's own request model), `POST /disconnect`, `POST /stop`, `POST /release_e_stop`, `GET /ready`, and one `POST /<op>` per `_UNIT_OP_REQUESTS` entry. Do not hand-write those routes. For each new operation add one entry in **both** dicts:
   - `_UNIT_OP_REQUESTS["<op>"] = <Op>Request` (the request model from step 10, or `BaseUnitOpRequest` when it takes no parameters);
   - `_UNIT_OP_CALLS["<op>"] = lambda r: {"fn": service.<op>, "<param>": r.<param>, "timeout_s": float(r.timeout_s)}`.

   An entry in only the first gives a route that answers "Unknown operation". Replies are `OperationResponse`, which keeps the extra keys a service result returns (a reading, a device id); a route declared with plain `CommandResponse` would silently drop them, because FastAPI filters a reply to its declared model. Build status explicitly into `StatusResponse` as the template's `status_handler` does (never `StatusResponse(**service_dict)`). Mount a route by hand only for something that is not an operation, such as a read-only listing, and make it a GET only if it reads memory: anything that touches hardware or writes a task is a POST, because browsers, health checks and OpenAPI tools call GETs unprompted. Adapters call `service.py` only. Expose `router` at module scope.

12. **(Optional) `resource_manager.py`**: if stage 5 said yes, model it on `incubator/resource_manager.py`, the fullest example of the persistence contract (the template's `resource_manager.py` docstring names it too). Make its `ResourceConflictError` an `OperationRejected`, as `centrifuge/resource_manager.py` does, so a refused load is a rejection and not a fault. Instantiate it from inside `initialize` after `device_id` is known. Use one shared name for a handoff slot across your nodes, from a constant (the repo's types use `TRANSFER_STATION = "Transfer-Station"`), because peers find slots by name; the constant and its `storage_locations` row change together. Implement the full persistence contract in `docs/MANAGERS.md`: self-seed, rowcount check on persist, typed-column routing (int → `plate_id`, string → `plate_barcode`), and **`refresh_from_db()` called at the top of every `validate_*` that gates a physical action**. That last one is the easiest to miss and the least forgiving: hydrating only in `__init__` means the manager reads the database once per `connect`, so a plate **another ExNode** placed and recorded mid-session is invisible until the next connect. Cross-ExNode handoff would then work only if the handoff preceded connect, and another device loading your carrier or transfer station mid-session is the normal case, not an edge one. Make it best-effort (return a bool, never raise) so a database blip cannot block an operation the last known state can still judge, split the hydrate into `_fetch_rows()`/`_apply_rows()` so the query does not run while holding the lock, and skip the refresh where the validator has nothing to validate. `tests/test_exnode_contracts.py` checks these rules on every hydrating manager.

13. **Leave discovery alone**: the router auto-mounts because `api.py:mount_exnode_routers()` iterates `ex_node_types/*/adapters/rest.py`. No manual registration needed. (Confirm the adapter file actually exposes `router` — it's a silent failure otherwise.)

    **Frontend:** the backend auto-mounts, but the **GUI does not auto-discover** a new ExNode — it needs a registry entry (and, if you want a bespoke page, a custom `ControlsPage`). See **"GUI: generic catalog vs custom controls page"** below. Ask the user whether they want the default generic controls or a custom page before scaffolding UI.

14. **Write the DB seed**, now, before the UI: the UI's device dropdown and every real connect read this row. Copy the shape of `db/03_centrifuge_seed.sql` (written to be copied; `db/09_inheco_scila_seed.sql` shows one with a real driver) into `db/NN_<module_name>_seed.sql`, where `NN` is the next free number in `db/` (the prefix stays; files run in filename order). It must:
    - insert `device_types` with the `name` from stage 1 and a `category` the database accepts, which is `DEVICE_CATEGORY` or one of its `CATEGORY_SYNONYMS`;
    - insert the `devices` row with `configuration` naming the driver explicitly: `'{"driver": "<register_driver name>", ...}'::jsonb`. A row without it resolves to the mock, which reports READY and completes operations while the instrument does nothing;
    - use only unmatchable placeholder addresses for the host PC: `192.0.2.x`, `198.51.100.x` or `203.0.113.x` (RFC 5737), `100.64.0.0` for Tailscale, and a visibly fake `TODO-...` host name. Discovery matches local IPs against `device_ip_addresses`, so a plausible private address that belongs to another machine resolves the wrong device and nothing raises. `tests/test_exnode_contracts.py` checks this;
    - guard every insert with `WHERE NOT EXISTS`, and write `status` as `'offline'`, the value the status managers use for a disconnected device;
    - open with a header comment listing every `TODO` value, the driver names, the extra to install, and how to apply it by hand.

    If the device has resources, add `db/NN_bootstrap_<module_name>_resources.sql` (pattern: `db/10_bootstrap_inheco_resources.sql`) whose names and numbers match the constants exactly.

    Seeds run automatically on **first database init only**. Against a database that is already running the user applies the file by hand, and if the device row already exists they run an `UPDATE` setting `configuration.driver`; give them that statement.

    Do not register a real device with `POST /db/bootstrap`. It fills in a default category rather than yours and writes no driver, so the device it creates runs the mock. It is fine for a throwaway mock device in development, and should be described that way.

---

## GUI: generic catalog vs custom controls page

The UI (`ui/`) is a separate React app that talks to the ExNode over REST. It does
**not** auto-discover a new ExNode from the backend — you register it in the
frontend registry. There are two levels; pick per what the user wants.

**The discriminator** (`ui/src/pages/Controls.tsx`, see `CustomControlsPage`):
if the registry config sets `ControlsPage`, that component renders; otherwise the
Controls page auto-builds a **generic catalog** from the ExNode's
`UNIT_OPERATIONS` (a connect/driver/simulator header plus a per-UO parameter form).

### Option A: generic catalog (default; least work)

Good enough for most single-device ExNodes with simple, independent UOs; the
centrifuge uses it (`ui/src/exnode-registry/centrifuge.ts` sets no
`ControlsPage`). Steps:

1. **`ui/src/lib/api.ts`**: add one method per endpoint: `<name>Status`,
   `<name>Connect`, `<name>Disconnect`, and one per UO, each hitting `/<name>/*`
   (mirror the `centrifuge*`/`incubator*` blocks). Requests go through nginx's
   `/api` proxy in Docker, so use paths like `'/<name>/connect'`.
2. **`ui/src/exnode-registry/<name>.ts`**: export an `ExNodeUIConfig` with `name`,
   `displayName`, and `api.basePath` + `api.methods` (map friendly names to the
   `api.ts` calls). Do **not** set `ControlsPage`.
3. **`ui/src/exnode-registry/index.ts`**: `import` the config and
   `exnodeUIRegistry.register(<name>Config)`.
4. **`ui/src/lib/exnodeTypes.ts`** and **`ui/src/lib/exnodeDeviceCategories.ts`**:
   add the segment to `SUPPORTED_EXNODES`, map the category in
   `dbCategoryToExnodeName`, and list the categories in `EXNODE_DEVICE_CATEGORIES`.
   `Controls.tsx` decides which types show through `isSupportedExnode` and
   `dbCategoryToExnodeName`, both imported from `exnodeTypes.ts`; it keeps no list
   of its own. The wire-up section below says why each one matters. Two tests in
   `tests/test_api.py` fail until the UI maps know the type, which is expected
   until this step is done.

The generic page then renders connect + a dropdown of UOs with parameter inputs.
Whichever option you pick, hide the controls the connected driver does not
support, using `supported_operations` from `/status`. No UI code goes inside the
ExNode package.

### Option B: custom controls page (bespoke UX)

Use when the device needs a purpose-built layout: multiple panels, tabs,
device-specific widgets (a location tree, a transfer-plate flow), or, importantly,
a **multi-device ExNode** where one page drives two devices. Precedent:
`ui/src/pages/controls/IncubatorControls.tsx` (a connect panel plus the
capability-gated `incubator/IncubatorPanel.tsx`).

Do everything in Option A, plus:

5. **Build the page** at `ui/src/pages/controls/<Name>Controls.tsx` and set
   `ControlsPage: <Name>Controls` on the registry config. The page owns:
   - a **connect panel**: device dropdown via `filterDevicesForExnode(devices, '<category>')`
     (the incubator calls it in `incubator/useIncubatorDeviceSelection.ts`),
     driver select from `api.exnodeReady('<name>')`, a simulator toggle
     (`useSimulatorMode`), and connect/disconnect/E-stop mutations. Copy
     `IncubatorConnectPanel` in `IncubatorControls.tsx`.
   - a **tab bar** (`useState`) and one panel component per tab.
6. **Panels** go under `ui/src/pages/controls/<name>/`: self-contained
   TanStack-Query components (`useQuery` for status/`useMutation` for actions), no
   connect UI of their own. Model on `ui/src/pages/controls/incubator/*Panel.tsx`.

**Multi-device ExNode GUI** (a parent with a nested sub-device): render **two connect
panels** (one per device; the second calls the sub-device connect, e.g.
`/<parent>/<sub_device>/connect`), a **tab per device**, and gate the sub-device's
panel/availability on the parent status (e.g. a `supported` flag the parent's
`/status` reports for it). Do NOT keep a separate route/sidebar/registry entry for a
nested sub-device; it lives inside the parent's page. The sub-device's
`api.ts` methods hit the parent prefix (`/<parent>/<subdevice>/*`).

### Notes

- `ui/` deps are not installed in this repo checkout; the user builds the GUI on
  deploy (Docker `docker compose up -d --build ui`) or runs `npm run dev` for
  hot-reload. You generally can't `tsc`/build here — match existing patterns
  closely and rely on review. The `ExNodeApiExtension.methods` type is
  `Record<string, …>`, so extra method names don't need type-declaring.
- Keep the simulator toggle wired: with it on, requests carry `simulator:true`
  and skip real hardware — essential for GUI testing against mock.

---

## Prefect and MCP (only what stage 6 said yes to)

Both are adapters: they validate input, call the service (MCP) or the REST API
(Prefect), and return the result. Neither adds behaviour of its own.

### Prefect

Two files. The centrifuge's are the shape to copy; the flow rules below go
further than `flows/centrifuge_spin_flow.py` does today, so follow the rules
where the two differ.

1. **`adapters/prefect.py`**: one Prefect task per operation, each calling exactly
   one REST endpoint through `ExNodeAPIClient` (`execution_node.adapters.prefect`).
   Copy the shape of `centrifuge/adapters/prefect.py`: the `_task(name)` wrapper
   that passes through when Prefect is not installed, and a check on every task
   that acts which raises `ExNodeAPIError` on a `success: false` reply, so the
   task fails instead of being recorded as Completed (the centrifuge writes that
   check inline in each task; a small `_raise_if_failed(endpoint, result)` helper
   does the same once). A task that only asks a question (status) returns the
   payload as is. Do not expose `fallback_to_mock` on the connect task: a workflow
   must never silently connect to a simulator.
2. **`flows/<module_name>_flow.py`**: the flows and their deployments, calling the
   REST API only (never importing the service layer). Copy
   `flows/centrifuge_spin_flow.py`: one `@flow` per workflow, a precondition
   checked before the device moves (`_require_plate_on_transfer_station`),
   `serve()` of every deployment under `__main__`, and these rules, which it
   follows:
   - every flow that drives hardware takes a `device_id`, passes it to the
     connect task, and first calls a guard (`_require_a_real_target(device_id,
     simulator)`) that refuses `device_id=None` with `simulator=False`. Without a
     device the ExNode can fall back to the mock and the flow would report a
     successful run in which nothing moved. `simulator=True` with no device is a
     deliberate dry run and is allowed;
   - when the deployments are served, the default `device_id` comes from
     `/db/devices`, keeping the rows whose category is in
     `categories_for(DEVICE_CATEGORY)` (core/database.py), and stays unset unless
     exactly one row matches. Do not use `/db/discovery` (which
     `ExNodeAPIClient.get_device_info()` calls): it returns one device per PC,
     whatever its type;
   - tags: `device_tag:<id>` (or `device_tag:xx` when unknown) and `device_id:<id>`,
     which the dashboard filters on. The centrifuge flow's `_device_tags` builds
     both from the device's id, and adds `device-<id>`, its name and location
     from the same `/db/devices` row (`_centrifuge_devices`, `_default_device_id`).

   `python flows/<module_name>_flow.py` SERVES the deployments (it calls `serve()`)
   and needs a Prefect server. For a local run, call the flow function directly.

Register both, or the flow is silently never served:

- `docker/adapters/prefect/start.sh`: add the flow file's stem to `FLOWS=(...)`.
- `tests/test_prefect_container.py`: add it to `ALL_FLOWS`.
- `tests/conftest.py`: add the adapter module to `_PREFECT_ADAPTERS`, so task
  bodies can log when a test calls them outside a flow run.

The Prefect version is named twice, in `docker/adapters/prefect/requirements.txt`
and in the `prefect` extra in `pyproject.toml`; the rule is that the two name the
same version. If you see them differ, tell the user rather than picking one.

### MCP

`adapters/mcp.py`, modelled on `centrifuge/adapters/mcp.py` or
`incubator/adapters/mcp.py`: a `register_<module_name>_tools(mcp)` function that
defines one typed tool per operation calling `service.<op>`, a
`create_<module_name>_mcp_server()` that starts the executor and registers the
tools, and a `main()` that runs it on stdio
(`python -m execution_node.ex_node_types.<module_name>.adapters.mcp`).

- Validate the same bounds the REST request models enforce (the centrifuge's
  `_require_range`), so the two surfaces agree on what a valid request is.
- A stop tool needs a release tool beside it (`<module_name>_release_e_stop`),
  for the same reason REST needs `/release_e_stop`: an agent that can latch the
  device must be able to unlatch it.
- Under `from __future__ import annotations` every name a tool's signature uses
  must be imported, or FastMCP fails when it builds the schema. The MCP test below
  checks it.

---

## Wire-up: the registrations that fail SILENTLY

The router auto-mounts and the registry auto-discovers, so a new ExNode Type
looks finished long before it is. What is left are registrations that produce no
error when missed -- a page stops filtering, a flow stops being served, a
listing quietly widens. Each has been a real defect on an ExNode Type built here.

Work this list, then run `pytest tests/test_api.py -k ReadyStatusContract` and
`pytest tests/test_scaffold_template.py`, which enforce the parts that can be
enforced.

### 1. `get_ready_status()` must publish `session_device_id`

**The UI scopes on it.** It polls every ExNode's `/ready` to learn which device
each session holds, then narrows Resources, Tasks and Logs to those devices.

```python
session_device_id = _SESSION_DEVICE_ID   # bind before returning: disconnect
return {                                 # clears it from another thread
    "ready": is_ready(),
    "driver": _CURRENT_DRIVER_TYPE,
    "driver_type": _CURRENT_DRIVER_TYPE,  # the generic Controls page reads this name
    "driver_initialized": _DRIVER is not None,
    "session_device_id": session_device_id,
    "device_id": session_device_id,
}
```

Omit it and nothing raises. The ExNode is simply never seen as connected, so the
listing pages' `auto` scope **widens to every device on the PC** instead of
narrowing to one. It reads as a broken filter, not a silent ExNode, so it gets
debugged in the wrong file. The template already does this -- do not remove it.

### 2. Two UI lists, both in `ui/src/lib/exnodeTypes.ts`

Add the segment to `SUPPORTED_EXNODES`, and a branch to
`dbCategoryToExnodeName` mapping your DB category to it.

**Both live in that one file on purpose.** `dbCategoryToExnodeName` was
previously copied into three files; adding an ExNode updated two, and the third
kept answering `null`. Import from `@/lib/exnodeTypes` -- never redefine it. A
test fails if a second definition appears.

The mapping is not the identity function: a category is a DB ontology value that
may predate these packages, the segment is where the ExNode mounts. A database
may, for example, file a shaker under `mixing` while the package mounts at
`/shaker`.

When the database's category word differs from the module name, the backend needs the same
mapping: `CATEGORY_SYNONYMS` in `core/database.py`. Discovery and the flows'
`categories_for` read it, so without it the node finds no device of its own,
again with no error.

### 3. `ui/src/lib/exnodeDeviceCategories.ts`

`EXNODE_DEVICE_CATEGORIES[<segment>] = [<db categories>]`. This is what fills
the device dropdown on a Controls page. Miss it and the dropdown is empty, with
no error -- the page just offers nothing to connect to.

### 4. `ui/src/lib/api.ts` + `ui/src/exnode-registry/`

One `api.ts` method per endpoint, a config in `exnode-registry/<name>.ts`, and a
`register()` call in `exnode-registry/index.ts`. Without the registry entry the
Controls page has no ExNode to render.

### 5. Prefect, only if you added a flow file

`docker/adapters/prefect/start.sh` -> `FLOWS=(...)`,
`tests/test_prefect_container.py` -> `ALL_FLOWS`, and
`tests/conftest.py` -> `_PREFECT_ADAPTERS`. A flow file that is not in `start.sh`
is never served: Prefect accepts the run and nothing picks it up.
`tests/test_prefect_container.py` catches this one for you.

### 6. `/release_e_stop`, or the operator stays latched

A `/stop` without a matching `/release_e_stop` is the one on this list that
strands a human.

The shared header (`ui/src/components/layout/HeaderEmergencyStop.tsx`) shows a
RELEASE button for **every** ExNode once it has been latched. It does not ask
whether the node implements one -- it posts to `/<segment>/release_e_stop`. A
node without that route answers 404, the operator sees "Release not found",
and there is no way out of the latch from the UI at all.

Three things, all required together:

- `service.release_e_stop(simulator=False)` -- **undecorated**, like `stop`.
  An emergency stop interrupts whatever the executor was doing, so it may
  still be inside that operation. A `@unit_operation` would queue the recovery
  behind the thing it is recovering from, and a latched node becomes an
  unrecoverable one.
- A `/release_e_stop` route. The template's router generates it from
  `release_handler` in `ExNodeRouterConfig`; keep that option set. Implementing
  the service function is half of it; the 404 the operator sees is the missing
  route.
- **Tear the session down, do not reset a flag.** The latch lives on the
  driver, whose connection was abandoned mid-operation. Drop it and let
  `connect` build a clean one.

And do not assert anything the emergency stop made unknowable: a resource whose
occupancy went `unknown` when the device stopped stays unknown. Clearing a latch
does not make anyone more certain where a plate is.

The template ships all of this, and
`pytest tests/test_scaffold_template.py -k latched` fails if it is removed.

### 7. `TASK_TYPE_MAP`, for every operation you add

`constants.py` -> `TASK_TYPE_MAP[<operation>]`. An unmapped operation raises
nothing: `_run_tracked` silently files it as `manual_command`, so a movement or
a transfer is recorded as a manual command and nothing says so. Only a mapped value outside `VALID_TASK_TYPES` (which mirrors
the `tasks.type` CHECK) fails, when its first task row is inserted. Covered by
`test_every_unit_operation_maps_to_a_valid_db_task_type` in the area's test
file; add the same test if your package has none.

### 8. The device row

`configuration.driver` set explicitly in the seed. Every resolution chain ends
at `mock`, so a row without it gets a simulator that reports READY and completes
unit operations while the instrument does nothing.

### What "one ExNode, one API" costs you

The UI's nginx has a SINGLE upstream, and the Prefect container reads a SINGLE
`EXNODE_API_URL`. If this ExNode runs on its own host -- which it must whenever
the driver is in-process, as COM and ActiveX are -- then one UI and one Prefect
worker cannot serve it alongside ExNodes on other machines. Plan for one of each
per host, or repoint them; do not assume a central UI will see the new node.

---

## Tests

**Tests go in the existing area-scoped test file for the type** (for example `tests/test_centrifuge.py` or `tests/test_incubator_drivers.py`). A second driver for an existing type extends that file; it does not get a file of its own. A new ExNode Type gets one area file, `tests/test_<module_name>.py` (or `tests/test_<module_name>_<vendor>.py` when the repo already names that area's files that way). `tests/test_scaffold_template.py` and `tests/test_exnode_contracts.py` already hold the template to the shared contracts (connect and session behaviour, the release route, linting as a real package, every REST service call exists), so do not copy those tests; write the ones that are about this device.

   Before writing a single line of the test file, list the files that were actually created in `src/execution_node/ex_node_types/<name>/`:

   ```bash
   find src/execution_node/ex_node_types/<name> -name "*.py" | sort
   ```

   Use that list as the ground truth. **Generate exactly one test section per component that exists: nothing more, nothing less.** The table below maps each file to its test class:

   | File present? | Test class to generate |
   |---|---|
   | always | `Test<Name>Primitives` |
   | always | `Test<Name>Service` |
   | always | `Test<Name>Metadata` |
   | `adapters/rest.py` (always) | `Test<Name>RESTAdapter` |
   | `adapters/mcp.py` | `Test<Name>MCPAdapter` |
   | `adapters/prefect.py` | `Test<Name>PrefectAdapter` |
   | `resource_manager.py` | `Test<Name>ResourceManager` |
   | sensor stream opted in (background poll thread in `service.py`) | `Test<Name>SensorStream` |

   Use `tests/test_centrifuge.py` and `tests/test_incubator_drivers.py` as structural references. The canonical shape for each section is below.

   ---

   ### Always-generated sections

   **`Test<Name>Primitives`** — covers every primitive defined in `primitives.py` via MockDriver; no real hardware required.

   ```python
   class Test<Name>Primitives:
       def _make_driver(self):
           from execution_node.ex_node_types.<name>.drivers.mock import MockDriver
           return MockDriver()

       def test_initial_state_disconnected(self):
           from execution_node.ex_node_types.<name>.constants import STATE_DISCONNECTED
           driver = self._make_driver()
           assert driver.state == STATE_DISCONNECTED
           assert not driver.is_ready

       def test_initialize_transitions_to_ready(self):
           from execution_node.ex_node_types.<name>.constants import STATE_READY
           driver = self._make_driver()
           driver.initialize(profile="default")
           assert driver.state == STATE_READY
           assert driver.is_ready

       def test_disconnect_returns_to_disconnected(self):
           from execution_node.ex_node_types.<name>.constants import STATE_DISCONNECTED
           driver = self._make_driver()
           driver.initialize()
           driver.disconnect()
           assert driver.state == STATE_DISCONNECTED
           assert not driver.is_ready

       def test_operations_require_ready(self):
           driver = self._make_driver()
           with pytest.raises(RuntimeError, match="not ready"):
               driver.<first_non_trivial_primitive>(...)

       def test_emergency_stop(self):
           from execution_node.ex_node_types.<name>.constants import STATE_E_STOP
           driver = self._make_driver()
           driver.initialize()
           driver.emergency_stop()
           assert driver.state == STATE_E_STOP
           assert driver.last_error is not None

       # Add one happy-path + one invalid-input-raises test per primitive from stage 3.

       def test_get_status_keys(self):
           driver = self._make_driver()
           driver.initialize()
           status = driver.get_status()
           # The keys the template's mock returns; add any your get_status adds
           # (supported_operations, cached readings).
           for key in ("state", "state_text", "profile", "last_error", "driver"):
               assert key in status
           assert status["driver"] == "mock"
   ```

   **`Test<Name>Service`**: exercises the service layer with a live in-process executor and no database; resets module-level state in teardown.

   ```python
   class Test<Name>Service:
       @pytest.fixture(autouse=True)
       def _executor(self, monkeypatch):
           from execution_node.core import database
           from execution_node.core.executor import Executor, set_executor
           from execution_node.ex_node_types.<name> import service
           # No database: discovery finds nothing and the managers stay quiet.
           monkeypatch.delenv("DATABASE_URL", raising=False)
           database.set_database_manager(None)
           executor = Executor()
           executor.start()
           set_executor(executor)
           yield
           executor.stop()
           set_executor(None)
           service._clear_session()   # driver, driver name and bound device id

       def test_service_status_before_init(self):
           from execution_node.ex_node_types.<name> import service
           assert "state" in service.get_status()

       def test_service_is_not_ready_before_init(self):
           from execution_node.ex_node_types.<name> import service
           assert not service.is_ready()

       def test_service_initialize_with_mock(self):
           from execution_node.ex_node_types.<name> import service
           result = service.initialize(driver="mock", profile="default", simulator=False)
           assert result["success"] is True
           assert result["driver"] == "mock"
           assert service.is_ready()

       def test_service_driver_type_after_init(self):
           from execution_node.ex_node_types.<name> import service
           service.initialize(driver="mock", profile="default", simulator=False)
           assert service.get_driver_type() == "mock"

       def test_an_operation_without_a_session_is_refused(self):
           from execution_node.core.errors import OperationRejected
           from execution_node.ex_node_types.<name> import service
           with pytest.raises(OperationRejected):
               service.<first_device_operation>(...)

       # Add one test per device operation: connect the mock, run it, assert the
       # result carries what the operation returns. For a driver with
       # UNSUPPORTED_OPERATIONS, assert the service refuses each one with
       # OperationRejected before the driver is called.
   ```

   **`Test<Name>Metadata`** — checks `__init__.py` exports and registry discovery.

   ```python
   class Test<Name>Metadata:
       def test_metadata_fields(self):
           from execution_node.ex_node_types.<name> import (
               EXNODE_TYPE_NAME, EXNODE_TYPE_VERSION, DEVICE_ROLES, UNIT_OPERATIONS,
           )
           assert EXNODE_TYPE_NAME == "<name>"
           assert EXNODE_TYPE_VERSION is not None
           assert "primary" in DEVICE_ROLES   # the template's role key
           for op in (<uo_list>):   # every UO name from stage 4
               assert op in UNIT_OPERATIONS, f"missing UO: {op}"

       def test_every_unit_operation_maps_to_a_valid_db_task_type(self):
           # An unmapped operation is silently filed as manual_command.
           from execution_node.core.constants import VALID_TASK_TYPES
           from execution_node.ex_node_types.<name> import UNIT_OPERATIONS
           from execution_node.ex_node_types.<name>.constants import TASK_TYPE_MAP
           for op in UNIT_OPERATIONS:
               assert op in TASK_TYPE_MAP, f"{op} has no TASK_TYPE_MAP entry"
               assert TASK_TYPE_MAP[op] in VALID_TASK_TYPES

       def test_no_operation_uses_a_reserved_name(self):
           from execution_node.ex_node_types.<name> import UNIT_OPERATIONS
           reserved = {"status", "connect", "stop", "release_e_stop", "ready"}
           assert not reserved & set(UNIT_OPERATIONS)

       def test_exnode_type_discovered_by_registry(self):
           from execution_node.ex_node_types import registry
           registry.refresh()
           assert "<name>" in registry.get_all()
           assert registry.get("<name>").name == "<name>"
   ```

   **`Test<Name>RESTAdapter`** — always present; device-specific routes reflect the actual UOs scaffolded.

   ```python
   class Test<Name>RESTAdapter:
       def test_router_exists(self):
           from execution_node.ex_node_types.<name>.adapters.rest import router
           assert router is not None

       def test_standard_routes_present(self):
           from execution_node.ex_node_types.<name>.adapters.rest import router
           paths = [r.path for r in router.routes]
           for expected in (
               "/status", "/connect", "/disconnect", "/stop", "/release_e_stop", "/ready",
           ):
               assert expected in paths, f"missing route: {expected}"

       def test_device_specific_routes_present(self):
           from execution_node.ex_node_types.<name>.adapters.rest import router
           paths = [r.path for r in router.routes]
           for expected in (<device_specific_paths>):  # one entry per UO route beyond the standard six
               assert expected in paths, f"missing route: {expected}"

       def test_every_operation_route_has_a_service_call(self):
           # A request model without a call answers "Unknown operation".
           from execution_node.ex_node_types.<name>.adapters import rest
           assert set(rest._UNIT_OP_REQUESTS) == set(rest._UNIT_OP_CALLS)

       def test_request_models_valid(self):
           # Instantiate each Pydantic request model from models.py with valid minimal
           # args and assert the fields round-trip, then one out-of-bounds value per
           # bounded field that must raise pydantic.ValidationError.
           pass
   ```

   For an operation that returns data, also post it through a `TestClient` on a `FastAPI()` that includes `router` (the fixture in `tests/test_scaffold_template.py::TestScaffoldedConnectBindsTheRealDevice` shows the setup) and assert the data is in the reply. That is the test that catches a route declared with plain `CommandResponse`.

   ---

   ### Conditional sections (generate only when the corresponding file exists)

   **`Test<Name>ResourceManager`**: only if `resource_manager.py` was scaffolded (stage 5c opt-in). The template's `resource_manager.py` is a contract, not a class, so these tests are written against the manager you built on `incubator/resource_manager.py`: `occupy` / `release` / `is_occupied` / `get_all` / `force_set` / `reset`, one `validate_<op>` per physical action that raises `ResourceConflictError`, and `refresh_from_db() -> bool`. Rename to your methods after reading the file. Built with `device_id=None` the manager runs in memory, so no database is needed. Mirror `tests/test_incubator_resources.py` (or `tests/test_centrifuge.py` for a smaller manager).

   ```python
   class Test<Name>ResourceManager:
       def _make_manager(self):
           from execution_node.ex_node_types.<name>.resource_manager import <Name>ResourceManager
           return <Name>ResourceManager(device_id=None)   # in memory

       def test_every_default_resource_exists_and_starts_empty(self):
           from execution_node.ex_node_types.<name>.constants import DEFAULT_RESOURCES
           names = set(self._make_manager().get_all())
           assert names == {r["location_name"] for r in DEFAULT_RESOURCES}

       def test_occupy_then_release(self):
           mgr = self._make_manager()
           mgr.occupy("<slot_name>", occupied_by="PLATE-1")
           assert mgr.is_occupied("<slot_name>")
           mgr.release("<slot_name>")
           assert not mgr.is_occupied("<slot_name>")

       def test_a_conflicting_action_is_refused_not_a_fault(self):
           from execution_node.core.errors import OperationRejected
           from execution_node.ex_node_types.<name>.resource_manager import ResourceConflictError
           mgr = self._make_manager()
           mgr.occupy("<slot_name>", occupied_by="PLATE-1")
           with pytest.raises(ResourceConflictError) as exc:
               mgr.validate_<op>(<args that load the occupied slot>)
           assert isinstance(exc.value, OperationRejected)

       def test_refresh_without_a_database_reports_false_and_keeps_state(self):
           mgr = self._make_manager()
           mgr.occupy("<slot_name>", occupied_by="PLATE-1")
           assert mgr.refresh_from_db() is False
           assert mgr.is_occupied("<slot_name>")

       def test_reset_empties_every_slot(self):
           mgr = self._make_manager()
           mgr.occupy("<slot_name>", occupied_by="PLATE-1")
           mgr.reset()
           assert not any(mgr.is_occupied(n) for n in mgr.get_all())

       # If the hardware cannot prove a slot is empty, add the three-state case:
       # a slot reported "unknown" must never read back as available.
   ```

   **`Test<Name>SensorStream`** — only if sensor streaming was opted into in stage 5d. Test that after initialization the background poll thread is alive and that `get_latest_sensor_reading()` (or equivalent) returns a non-None value within a reasonable timeout.

   ```python
   class Test<Name>SensorStream:
       # Same fixture as Test<Name>Service: no database, a live executor, and
       # service._clear_session() in teardown. Stop the stream in teardown too.

       def test_sensor_thread_starts_after_init(self):
           import threading, time
           from execution_node.ex_node_types.<name> import service
           service.initialize(driver="mock", profile="default", simulator=False)
           time.sleep(0.2)  # let the poll thread fire once
           alive = any(
               "<name>_sensor" in t.name
               for t in threading.enumerate()
           )
           assert alive, "sensor poll thread not found after initialize"

       def test_latest_sensor_reading_non_none(self):
           import time
           from execution_node.ex_node_types.<name> import service
           service.initialize(driver="mock", profile="default", simulator=False)
           time.sleep(0.2)
           reading = service.get_latest_sensor_reading()
           assert reading is not None
   ```

   **`Test<Name>MCPAdapter`**: only if `adapters/mcp.py` was scaffolded. Register the tools against a mocked `FastMCP` with the service patched, the way `tests/test_centrifuge_mcp.py` does, so no MCP server or hardware is needed. Not every adapter has a `get_tools()` helper, so do not rely on one.

   ```python
   from unittest.mock import MagicMock, patch

   @pytest.fixture
   def mcp_tools():
       registered = {}
       mock_mcp = MagicMock()
       mock_mcp.tool.return_value = lambda fn: registered.update({fn.__name__: fn}) or fn
       with patch("execution_node.ex_node_types.<name>.adapters.mcp.service") as svc:
           from execution_node.ex_node_types.<name>.adapters.mcp import register_<name>_tools
           register_<name>_tools(mock_mcp)
           yield registered, svc

   class Test<Name>MCPAdapter:
       def test_every_tool_annotation_resolves(self, mcp_tools):
           # FastMCP resolves the lazy annotations when it builds the schema.
           import typing
           registered, _ = mcp_tools
           assert registered, "no MCP tools registered"
           for fn in registered.values():
               typing.get_type_hints(fn)

       def test_a_stop_tool_has_a_release_tool(self, mcp_tools):
           registered, _ = mcp_tools
           assert "<name>_stop" in registered
           assert "<name>_release_e_stop" in registered

       def test_connect_forwards_device_id(self, mcp_tools):
           registered, svc = mcp_tools
           registered["<name>_connect"](device_id=42)
           assert svc.initialize.call_args.kwargs["device_id"] == 42

       # One test per tool: it calls the matching service function with the
       # arguments it was given, and refuses out-of-range input before the call.
   ```

   **`Test<Name>PrefectAdapter`**: only if `adapters/prefect.py` was scaffolded. Call each task's undecorated function (`task.fn`) with a mocked `ExNodeAPIClient` and assert which endpoint it posts and with what payload; `tests/conftest.py` stubs the run logger once the adapter is in `_PREFECT_ADAPTERS`. Not every adapter has a `get_flows()` helper, so do not rely on one. Mirror `tests/test_centrifuge_prefect.py`.

   ```python
   from unittest.mock import MagicMock

   class Test<Name>PrefectAdapter:
       def test_connect_posts_the_device_id_and_never_the_mock_opt_in(self):
           from execution_node.ex_node_types.<name>.adapters import prefect
           client = MagicMock()
           client.post.return_value = {"success": True}
           prefect.<name>_connect.fn(client, device_id=42)
           endpoint, payload = client.post.call_args.args
           assert endpoint == "<name>/connect"
           assert payload["device_id"] == 42
           assert "fallback_to_mock" not in payload

       def test_a_failed_reply_fails_the_task(self):
           from execution_node.adapters.prefect import ExNodeAPIError
           from execution_node.ex_node_types.<name>.adapters import prefect
           client = MagicMock()
           client.post.return_value = {"success": False, "message": "refused"}
           with pytest.raises(ExNodeAPIError):
               prefect.<name>_<first_operation>.fn(client)

       # One test per task for endpoint and payload. If flows/<name>_flow.py
       # exists, also test that its flows refuse device_id=None with
       # simulator=False (_require_a_real_target) without calling the API.
   ```

   ---

   After writing the tests, run the area file and the shared contract tests:
   ```bash
   PYTHONPATH=src python -m pytest tests/test_<area_file>.py tests/test_scaffold_template.py \
       tests/test_exnode_contracts.py tests/test_api.py -q
   ```
   The template already exposes `_READY`, `_clear_session()` and `get_driver_type()`; if a test needs one of them and it is missing, the service was changed away from the template, so put it back rather than adding a shim. If a conditional section references a class or method name you guessed from the pattern rather than read from the actual file, read the file first and correct it.

---

## Validate against the architecture rules

Once the tests pass and before the smoke test, walk the scaffold against the binding rules in `docs/ARCHITECTURE.md` and `cursor.rules`:

- [ ] Every UO is `def`, not `async def`. No `await` inside `@unit_operation` bodies.
- [ ] All hardware I/O happens on the executor thread. The `@unit_operation` decorator dispatches; there is no `get_executor()` or `executor.call(...)` in a UO.
- [ ] Adapters call into `service.py`; they never import from `drivers/` directly.
- [ ] No cross-package imports leaking driver internals into adapters.
- [ ] `DEVICE_CATEGORY` is a category the database accepts, mapped to no other type; if it differs from the module name, `CATEGORY_SYNONYMS` and both UI maps have it.
- [ ] Every database handle comes from the shared handles (`get_database_manager`); no engine is created in the package.
- [ ] No local `database.py` or `executor.py` in the package; use `execution_node.core.database` and `execution_node.core.executor`.
- [ ] Both mock and real driver implement every abstract method from `primitives.py`, and the real `emergency_stop` sends the halt command.
- [ ] P0 ops are not decorated with `@unit_operation` and call `fail_running_tasks`.
- [ ] `release_e_stop` exists in `service.py`, undecorated, and the router still has `release_handler` set, so `/release_e_stop` is generated (see the wire-up section). Without it the header's RELEASE button 404s.
- [ ] No operation uses a reserved name (`status`, `connect`, `disconnect`, `stop`, `release_e_stop`, `ready`).
- [ ] Every operation has a `TASK_TYPE_MAP` entry, and an entry in both `_UNIT_OP_REQUESTS` and `_UNIT_OP_CALLS`.
- [ ] Operations that return data answer with `OperationResponse` (or a subclass), not plain `CommandResponse`.
- [ ] Timeouts: guard > operation for every UO.
- [ ] If `resource_manager.py` exists, it's instantiated after `device_id` is known.
- [ ] The template's connect behaviour is intact: `driver` and `device_id` forwarded, `resolve_driver` used, `DeviceConfigUnreadable` refuses, second connect refused, `fallback_to_mock` False by default.
- [ ] `get_ready_status()` returns `session_device_id` — see the wire-up section.
- [ ] The seed sets `configuration.driver`, uses placeholder IPs only, and uses the `device_types.name` from stage 1.
- [ ] The ExNode is in `SUPPORTED_EXNODES` and `dbCategoryToExnodeName` (one file) and `EXNODE_DEVICE_CATEGORIES`.
- [ ] If a flow exists: `_require_a_real_target` first in every hardware flow, `device_id` from `/db/devices` by category, registered in `start.sh`, `ALL_FLOWS` and `_PREFECT_ADAPTERS`.
- [ ] If MCP exists: a release tool beside the stop tool.
- [ ] If the SDK needs the main thread: `__main__.py` with `MainThreadExecutor`, and the driver refuses off the main thread.
- [ ] `pytest tests/test_api.py -k ReadyStatusContract` passes.

Run `python -m py_compile` on each generated `.py` file as a cheap syntax check.

---

## Smoke-test in two stages

Don't declare done until the mock path works end-to-end. Real hardware is second.

### Stage A: mock driver (framework wiring)

Purpose: prove the framework is wired correctly independent of hardware.

```bash
uvicorn execution_node.api:app --reload --port 8881
# For an SDK that must own the main thread (step 8), start it this way instead:
#   python -m execution_node.ex_node_types.<name>
```

Then:

```bash
curl localhost:8881/<name>/ready
curl localhost:8881/<name>/status
curl -X POST localhost:8881/<name>/connect -H 'Content-Type: application/json' -d '{"driver": "mock"}'
# exercise every UO; each POST needs a JSON body ('{}' is enough)
curl -X POST localhost:8881/<name>/<op> -H 'Content-Type: application/json' -d '{}'
curl -X POST localhost:8881/<name>/stop
curl -X POST localhost:8881/<name>/release_e_stop -H 'Content-Type: application/json' -d '{}'
curl localhost:8881/<name>/ready      # session_device_id is null again
```

If any endpoint 404s, check that `adapters/rest.py` exposes `router` and the package was copied into `src/execution_node/ex_node_types/` (not somewhere else).

### Stage B: real driver (actual hardware)

Only after Stage A is green, and with the seed from step 14 applied to the database the node uses. Connect by device, not by driver name, so the run proves the row names the driver:

```bash
curl -X POST localhost:8881/<name>/connect -H 'Content-Type: application/json' -d '{"device_id": <id>}'
# the reply's "driver" must be the real one, not "mock"; /ready must show session_device_id = <id>
# exercise each UO against real hardware
```

If the user doesn't have the hardware accessible yet, stop after Stage A and document the next steps (which UOs need physical verification, any SDK licensing prerequisites, any wiring/connection checks).

---

## Final step: write the ExNode guide (do not skip this)

**Before the hand-back summary, produce a guide doc for the new ExNode.** Copy
`templates/docs/EXNODE_GUIDE_TEMPLATE.md` to `docs/<DEVICE_SLUG>_EXNODE_GUIDE.md`
and fill it in. Then link it from both indexes: under "I have the hardware in
front of me" in `docs/README.md`, and in the documentation tables of the root
`README.md`.
`tests/test_exnode_contracts.py::TestEveryDocIsReachableFromAnIndex` fails for a
doc that either index misses. A new driver for an existing type updates that
type's guide instead, when it has one.

This is a deliverable, not a courtesy. The person who deploys this ExNode is
usually not the person who scaffolded it, and the things they most need — which
values in the seed are placeholders, what the E-stop actually does on this
hardware, which operations have never been run on a real device — are exactly
the things that live nowhere in the code. A scaffolded ExNode without this doc
is unfinished.

Fill in, from what you actually did rather than from the template's prompts:

1. **What it does**, and what it deliberately does not — including which
   neighbouring ExNode owns the parts it does not.
2. **Structure** — the file map, with one line each. Delete rows for files you
   did not create; do not leave a row describing a file that does not exist.
3. **Operations** — every UO with its priority and timeout, which drivers
   support it, and what `UNSUPPORTED_OPERATIONS` declares. State plainly what
   the emergency stop does *physically*: if it ends the operation but the
   mechanism finishes its travel, write that down. A device can return success
   for a stop that stops nothing until the current move completes.
4. **Next steps** — the DB seed edits (naming each `TODO` value), how to apply a
   seed to an already-running database, how to verify discovery resolved, the
   mock-first run commands, then the phased hardware bring-up.
5. **Known gaps** — dated, and distinguishing *unimplemented* from *implemented
   but never run on hardware* from *verified*. A reader cannot tell these apart
   from the source, and guessing wrong is how someone trusts an untested UO with
   a real plate.
6. **When it breaks** — the symptom/cause table, with the silent-discovery-
   failure row kept, because that one looks like success.

**Be accurate about status over being encouraging.** If you never touched the
device, the Status line says "Mock-verified", not "complete". Overstating what
works is worse than saying nothing.

---

## Hand-back summary

End the session with:

1. **Files changed / created** — full list.
2. **The guide doc** — path to `docs/<DEVICE_SLUG>_EXNODE_GUIDE.md`, and which sections still need the user's input (hardware prerequisites, real IPs, serials).
3. **Driver status** — mock complete; real driver complete or partial (list unimplemented primitives if any).
4. **Smoke-test evidence** — endpoints hit, responses observed, any red flags.
5. **Open items** — unimplemented primitives, DB seed not yet applied, SDK pieces the user still needs to provide, hardware verification skipped.
6. **Next commands** — the exact curl/uvicorn commands to reproduce from clean state.

---

## Gotchas — be loud about these

- **The `@unit_operation` decorator dispatches to the executor thread.** No UO calls `get_executor()` or `executor.call()` by hand; the template's `initialize` resolves the driver inside its `_op`, on the executor, with no manual dispatch.
- **Resource manager construction MUST happen after `device_id` is resolved**, inside `initialize` — never at module import time. The DB-backed constructor needs the id.
- **`DEVICE_CATEGORY` must be a category the target database accepts, and one no other type owns.** Discovery and every manager filter on it; a wrong value finds no device and raises nothing.
- **Discovery's last-resort pass is a hazard, not a fix.** When nothing matches by category, discovery can fall back to "any active device on this PC", which binds the lowest device id on the host and can pick another ExNode's device. Pass `device_id` explicitly whenever more than one device shares a PC.
- **Always scaffold mock + real together.** Mock is the CI/simulation driver (explicit `driver="mock"`/`simulator=True`), and an **opt-in** fallback only (`fallback_to_mock=True`) — NOT the default. A failed real-driver init must fail loudly (`success=False`), never silently become a successful mock (see `centrifuge/service.py`: `fallback_to_mock` defaults to `False`). Never ship with only one.
- **UOs are derived from driver primitives, not user imagination.** Don't accept a UO list before establishing what the SDK actually exposes — you'll end up with operations the driver can't implement.
- **Driver primitives are derived from the real library, not your guesses.** If you don't know the actual class name, import path, and method signatures of the Python library the user will use, STOP and ask. Plausible-looking fake APIs (`import vendor_sdk; vendor_sdk.connect()`) pass syntax checks and package imports but fail the moment real hardware is involved — which is the one moment you can't afford the driver to be wrong. Always check whether a community library like pylabrobot covers this device before assuming the vendor ships Python bindings.
- **`task_type` strings must be in `TASK_TYPE_MAP`** (see `constants.py`) and map to values allowed by the DB `valid_task_type` CHECK constraint (`manual_command`, `movement`, etc.). An unmapped type does not raise: `_run_tracked` silently files it as `manual_command`, which is why the metadata test checks every operation. A mapped value outside `VALID_TASK_TYPES` raises when `_run_tracked` creates the task row.
- **P0 emergency ops bypass the executor queue** — they have no decorator, run on the caller thread, and must clean up in-flight tasks via `_TASK_MANAGER.fail_running_tasks(...)`. The executor may be stuck on the operation being interrupted; that's the whole point.
