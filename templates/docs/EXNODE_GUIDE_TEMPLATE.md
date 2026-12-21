# {DEVICE_DISPLAY_NAME} ExNode Guide

> Copy to `docs/{DEVICE_SLUG}_EXNODE_GUIDE.md` and fill every `{...}` and every
> **TODO**. Delete sections that genuinely do not apply, but delete them
> deliberately, not because they were left blank.
>
> This is the document a person who did not build this ExNode reads first. Write
> for them: what it is, what it can do, what has actually been proven, and what
> they must do next. Say plainly what is untested. A guide that overstates what
> works costs more than no guide.

**Device:** {vendor} {model}: {one line on what it physically does}
**ExNode Type:** `{exnode_type}` (`src/execution_node/ex_node_types/{exnode_type}/`)
**Device category:** `{device_category}` (the `device_types.category` value this device's row uses; it must be one the target database accepts, and belongs to no other ExNode Type. If it differs from the type name, it is listed in `CATEGORY_SYNONYMS` and both UI category maps)
**Drivers:** `{real_driver}` (hardware), `mock` (simulation/CI)
**Status:** {Scaffolded / Mock-verified / Hardware-verified on YYYY-MM-DD}

---

## 1. What this ExNode does

{2–4 sentences. The device's role in the workcell, and which operations another
ExNode or an orchestrator will actually call. Name the physical hazards up front
if there are any: a moving drawer, a heated chamber, a spinning rotor.}

**Not in scope:** {what this ExNode deliberately does not control, and why,
e.g. "moving plates to and from the transfer station is another ExNode's job".}

---

## 2. Structure

| File | What it holds |
|---|---|
| `__init__.py` | `EXNODE_TYPE_NAME`, `DEVICE_ROLES`, `UNIT_OPERATIONS`: the type's public surface |
| `constants.py` | Timeouts, per-UO guards, default profiles, `TASK_TYPE_MAP` |
| `primitives.py` | `{Category}DriverBase`: the abstract contract every driver implements |
| `drivers/{real_driver}.py` | Real hardware driver; owns the connection |
| `drivers/mock.py` | Simulation driver for CI and dry runs |
| `vendors/{name}/` | Protocol framing/parsing, pure functions, no I/O {or: not used} |
| `service.py` | Unit Operations: validate → driver → apply, all on the executor thread |
| `models.py` | Pydantic request/response models |
| `resource_manager.py` | Occupancy for {named positions} {or: not used, no tracked positions} |
| `telemetry.py` | Sensor stream / MQTT publishing {or: not used} |
| `adapters/rest.py` | HTTP routes (required; auto-mounted via `router`), built on the shared router |
| `__main__.py` | Main-thread entry point, started with `python -m execution_node.ex_node_types.{exnode_type}` {or: not used, the core API serves it} |
| `adapters/mcp.py` | Agent tool surface {or: not implemented} |
| `adapters/prefect.py` | Flow tasks {or: not implemented} |

**UI:** {`ui/src/pages/controls/{Name}Controls.tsx` + panels, or "generic catalog
entry in `ui/src/exnode-registry/{name}.ts`"}
**Flows:** {`flows/{name}_flow.py`, or "none"}
**DB:** `db/{NN}_{name}_seed.sql`{, `db/{NN}_bootstrap_{name}_resources.sql`}

---

## 3. Operations

| Unit Operation | Priority | Timeout | What it does | Driver support |
|---|---|---|---|---|
| `{uo_name}` | {P2} | {30s} | {one line} | {both / mock only / `{real}` only} |

**Declared unsupported** (`UNSUPPORTED_OPERATIONS`): {list per driver, or "none"}

A driver that cannot do something declares it, and the service refuses that task
type up front. An orchestrator must be able to tell "this machine has no such
feature" from "the machine broke", so never let an unsupported UO reach the
driver and fail as a device error.

**Emergency stop:** {what `stop`/`emergency_stop` actually does on this
hardware.} Be exact and be honest: if it stops the *operation* but not the
*mechanism*, say so. State whether motion in flight completes, and whether the
state latches.

---

## 4. Next steps

### 4a. Database (do this first: nothing persists without it)

1. **Edit the seed** `db/{NN}_{name}_seed.sql`. Every value marked `TODO`:
   - `network_pcs.computer_name` → `hostname` on the host that will run this ExNode
   - `device_ip_addresses.ip_address` → that host's real LAN IP (`ip -brief addr` / `ipconfig`)
   - `devices.serial_number`, `location`, and the `configuration` JSONB
     (`driver` **must** be set explicitly; omitting it resolves to `mock`)
   - Shipped placeholders are un-matchable on purpose (`192.0.2.x` is RFC 5737
     TEST-NET-1, `100.64.0.0` is the CGNAT network address). Replace them; do
     not "fix" them to a plausible-looking private address, because a
     placeholder that can match a real host resolves the wrong device silently.
   - The seed belongs to the database named by `DATABASE_URL`, and its
     `device_types.category` must be a value that database accepts.
2. **Apply it.** Seeds run automatically on **first** DB init only. Against a
   running database, apply by hand. For the development Docker database:
   `docker exec -i exnode_db psql -U exnode -d exnode < db/{NN}_{name}_seed.sql`
   (`exnode_db` is the container's name). For any other database, run the same
   file with `psql` against that server, by whoever administers it.
   The inserts are `WHERE NOT EXISTS` guarded, so re-running changes nothing,
   which also means **editing a seed does not update a database already running.**
   An existing row needs an explicit `UPDATE`.
3. **Verify discovery resolves.** `GET /db/devices` and `GET /db/nodes` must list
   this device. If they are empty, the IP match failed, and note that nothing
   raises when it does: the managers are best-effort, so the node will drive the
   hardware correctly while the dashboard stays empty. That is the failure mode
   to check for deliberately, because it looks like it is working.

### 4b. Run against the mock first

```bash
{uv run uvicorn execution_node.api:app --host 0.0.0.0 --port 8881}
curl -X POST localhost:8881/{exnode_type}/connect -H 'Content-Type: application/json' \
  -d '{"driver": "mock"}'
curl localhost:8881/{exnode_type}/status
```

Walk every UO against the mock and confirm `/status` reflects each one. Do this
before touching hardware: a scaffolding error found here is free.

### 4c. Hardware bring-up

**Prerequisites:** {SDK/vendor software install, licence, driver, cabling, OS;
name versions. Note if this must run on the device's own host rather than the
Linux container, and why.}

Work up in this order and **stop at the first surprise**:

| Phase | Check | Pass criteria |
|---|---|---|
| 0 | Prerequisites present, device powered, cabled | vendor software sees the device |
| 1 | `connect` with `driver={real_driver}` | `success: true`, `/status` shows `READY` |
| 2 | Read-only queries (status, position, temperature) | values match the device's own display |
| 3 | Smallest safe movement / shortest operation | completes; `/status` returns to `READY` |
| 4 | Emergency stop mid-operation | behaves exactly as §3 claims; verify **physically**, not by return code |
| 5 | Recovery after E-stop, then after a pulled cable | reconnects without a manual power cycle |
| 6 | Full UO sweep with real consumables | each completes; occupancy record matches reality |

> An operation "accepted" is not an operation "done". Confirm physically. A
> device can return success for a stop that does not stop anything until the
> current move finishes.

**Safety before phase 3:** {plate-free? empty carrier? arm clear? E-stop within
reach? interlocks confirmed?}

### 4d. Record what you found

Update this file's **Status** line, fill §5, and, if a defect turns up,
{add a row to the review tracker / open an issue} rather than leaving it in
someone's memory.

---

## 5. Known gaps

{Be specific and dated. "Unimplemented", "implemented but never run on
hardware", and "verified" are three different things and a reader cannot tell
them apart from the code.}

- {`{uo}`: implemented against the SDK docs, never run on hardware.}
- {Emergency stop ends the operation but the {mechanism} completes its travel.}
- {MCP/Prefect adapter not written.}

---

## 6. When it breaks

| Symptom | Likely cause | Where to look |
|---|---|---|
| `/db/devices` empty | IP mismatch in `device_ip_addresses` | §4a step 3 |
| connect returns `success: false` | vendor SDK missing or device unreachable | driver `initialize` |
| Operations queue but never run | executor thread wedged in a long UO | `GET /{exnode_type}/status`, executor health |
| Occupancy disagrees with reality | a peer wrote the row, or a failed op left it stale | `resource_manager`, `force_set` endpoint |

**General:** `docs/TROUBLESHOOTING.md`. **Architecture:** `docs/ARCHITECTURE.md`.
**This device's contracts:** the driver docstring is authoritative over this file
if they ever disagree; fix this file when that happens.
