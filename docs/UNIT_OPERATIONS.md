# Unit Operations
> ExNodeFactory Documentation

This document defines Unit Operations and their resource semantics.
All implementations MUST conform to this contract.

---

## Definition

A **Unit Operation (UO)** is a purposeful composition of primitives that:

- [ ] Declares required resources
- [ ] Defines explicit preconditions
- [ ] Exposes typed inputs and outputs
- [ ] Handles failures explicitly
- [ ] Executes atomically within one ExNode

**Centrifuge:** Preconditions for `load_plate`, `unload_plate`, and `spin_cycle` are enforced by **`CentrifugeResourceManager`** (occupancy of `Transfer-Station`, `plate_1`, `plate_2` in **`storage_locations`**). See **`docs/MANAGERS.md`** (Resource Manager) and **`docs/DB_AND_PERSISTENCE.md`**.

---

## Mechanical enforcement (atomicity)

Atomicity is enforced at runtime, not only by guideline.

- **Use the `@unit_operation` decorator** on every UO implementation (e.g. in the service layer or in methods returned by `get_unit_operations()`).
- The decorator:
  - **Forbids `await`**: decorating an `async def` raises `TypeError` at import time.
  - **Forbids thread spawning**: asserts executor thread identity at entry and exit; if the UO switches threads (e.g. spawns a thread or uses a callback that runs elsewhere), the exit assertion fails and raises `UnitOperationViolation`.
  - **Asserts executor thread**: the UO body runs on the single executor thread; if not already on it, the decorator runs it via `executor.call()`.
- Treat atomicity as a **runtime invariant**. Do not rely on convention alone.

Example:

```python
from execution_node.core.unit_operation import unit_operation

@unit_operation(timeout_s=65.0)
def home(timeout_s: float = 60.0) -> dict:
    if driver is None:
        raise RuntimeError("Not connected.")
    driver.home(timeout_s=timeout_s)
    return {"success": True, "message": "Home complete"}
```

Forbidden inside a UO:

- `async def` / `await`
- Starting threads or submitting work to another thread and waiting
- Sensor waits or callbacks that run on a different thread
- Any yield or partial completion that would break contiguous execution on the executor thread

### Documented exceptions (functions that are NOT decorated, by design)

Two narrow categories of service-layer functions intentionally do not carry
`@unit_operation`:

1. **P0 emergency & recovery operations** (`stop()` / `_stop_impl()`,
   `drop_session()`, and `release_e_stop()` / `_release_e_stop_impl()` where
   `stop` can interrupt work still running on the executor): these must
   bypass the executor queue. The executor may be stuck on the very operation
   being interrupted (e.g. a driver blocked mid spin cycle on an imbalance fault),
   which is exactly when an operator hits E-stop and then release. They run on the
   caller thread and call `_TASK_MANAGER.fail_running_tasks(...)` (stop) or drop the
   in-memory driver session immediately. Crucially, these ops bypass the executor's
   *wait*, not its *thread*: the in-memory session drop happens off-executor (so the
   request always returns), but any hardware teardown that still touches the device
   handle (`release_e_stop`'s latch release, `abort` and `disconnect`) is enqueued
   back onto the executor thread via the non-blocking `executor.submit(...)`, never
   a foreign thread, because a vendor handle may be thread-affine (a COM control
   is). If the executor is free the teardown runs at once on the owning thread; if
   it is wedged it stays queued until recovery, and an API restart clears it. The
   software session is already dropped, so re-`Connect` re-establishes a clean
   driver.
2. **Lifecycle composition helpers** (`switch_driver()`): these perform no
   hardware I/O themselves — they only sequence already-decorated UOs
   (`disconnect()` then `initialize()`), so every hardware-touching step still
   gets the full executor-thread, timeout, and task-tracking guarantees. The
   composite is deliberately not atomic: between the inner steps the driver is
   disconnected, so any interleaving UO is explicitly rejected with
   "Not connected" (the architecture's intended outcome) rather than racing
   hardware.

Anything outside these two categories that executes driver primitives MUST be
decorated.

**The rule for `release_e_stop`.** `stop` is never a `@unit_operation`.
`release_e_stop` must not be one when `stop` can interrupt work still running on
the executor, because the recovery would then queue behind the very operation it
is recovering from. That is the case for the centrifuge and the template, which
leave it undecorated. The incubator decorates its `release_e_stop`
(`@unit_operation(timeout_s=TIMEOUT_EMERGENCY)`), so a release there runs on the
executor and waits behind whatever the executor is still running. A new type
follows the template and leaves it undecorated.

---

## Per-driver capabilities (one ExNode Type, several machines)

`UNIT_OPERATIONS` is declared per **ExNode Type**, but a type serves every
vendor and model in its device category, and those do not have the same
hardware. One centrifuge offers a standalone rotor spin; another only runs the
compound load, spin and unload cycle. One incubator has drawers; another has an
automatic gate and no drawers. The type's operation set is therefore the
**union**, and a given machine may satisfy only part of it.

A driver declares its exceptions. The centrifuge `mock` mirrors a typical
plate-loading centrifuge, which exposes `spin_cycle` but not the standalone
`spin`:

```python
class MockDriver(CentrifugeDriverBase):
    UNSUPPORTED_OPERATIONS = frozenset({"spin"})
```

The driver base class's `supported_operations()` returns the type's
`UNIT_OPERATIONS` keys minus that set (on the incubator it is a classmethod, so it
can be asked of a driver that is not running). Three things then follow, and all
three are required:

- [ ] The **service** rejects an unsupported UO in `_run_tracked`, before the
      driver is touched. This is what makes the declaration authoritative for
      EVERY caller (REST, MCP, Prefect, UI) rather than a UI hint.
- [ ] `GET /{exnode}/status` publishes `supported_operations`, so a client can
      show only what the connected machine can do.
- [ ] The UI **hides** unsupported controls rather than disabling them. A control
      that is permanently dead teaches operators that disabled means "ignore
      me", so the day one is disabled for a real reason they will not look.

`/status` can only answer for the driver currently connected, which leaves a
client with nothing before the operator presses Connect. A type whose machines
differ in ANATOMY (not merely in transport) should therefore also answer for a
device row. The incubator does: `GET /incubator/capabilities?device_id=` reads the
device's `configuration.driver` and returns what that driver's class supports,
with no hardware I/O.

`supported_operations: null` there means UNKNOWN (no device, no configured
driver, an unreadable row, or a driver that is not registered), and a client must
keep offering the full set. Reading null as "supports nothing" would lock an
operator out of hardware that is simply not in the map yet.

Only genuine UO names are gated. P0 and recovery task types (`emergency_stop`,
`stop_spin`) are not `UNIT_OPERATIONS` keys and pass through untouched: an
emergency stop must never be refused on a capability check.

Implemented in `centrifuge` and `incubator`. When several drivers of one type
share a capability boundary (for example every model without drawers), name that
set once in the type's `constants.py` and compose it per driver, rather than
maintaining one list per driver. Separate lists drift, and a drifted list offers
an operator a control the machine in front of them does not have.

**This is not the multi-device rule.** A second *model* of an existing category
is a new DRIVER in the same ExNode Type (`cursor.rules` → "EXNODE TYPES VS
DRIVERS"). A physically *coupled* second device is a nested sub-device — see
`docs/MULTI_DEVICE_NODE.md`.

---

## Scope Rules

- [ ] UOs MAY span multiple devices within the same ExNode
- [ ] UOs MUST NEVER span multiple ExNodes
- [ ] External systems interact with ExNodes ONLY via UOs

---

## Examples

- `PickPlate`
- `PlacePlate`
- `MovePlateToIncubator`
- `AcquireImage`
- `HomeRobot`

---

## Resource Ownership Model

### Two Levels of Ownership

| Concept | Where it lives | What it means |
|---------|---------------|---------------|
| **Physical lock** | ExNode | "I am actively manipulating this right now" |
| **Logical ownership** | Workflow / DB | "This resource must remain here for a while" |

### The Rule

> **ExNodes enforce exclusive control only during the active manipulation of a resource.**
>
> Persistent resource ownership across multiple Unit Operations is expressed at the workflow layer through state and scheduling constraints, not through long-lived execution locks.

### Exception: safety interlocks on shared physical space

The rule above governs **resource ownership** — holding a plate, a bucket, a drawer
because a process will want it later. That is scheduling, and it belongs to the
workflow layer.

A **safety interlock** is a different thing: a combination of physical states that
must never occur, enforced by the ExNode because the consequence is a crash rather
than a delay. Interlocks are exempt from "active manipulation only", because the
unsafe condition persists whether or not an operation is running.

Two typical cases:

| Interlock | Why it cannot live in the workflow |
|---|---|
| A drawer is open while an in-chamber mechanism moves | moving into an open drawer is a crash, and a manual command can arrive at any time |
| Two arms share one bench | a **parked** arm occupies the space with no operation running |

The shared-bench case is the one that most obviously stretches the rule, so state
it plainly: the claim is held **across** unit operations, for as long as the arm is
physically standing on the shared location. It is released when the arm arrives
somewhere else, or when a reconnect confirms from the joints that it has left.
Holding it only during the move would free the bench while the arm was still on
it, and the dwell is far longer than the move.

Three constraints keep this from becoming the resource-hoarding the rule forbids:

- [ ] An interlock claim MUST correspond to a physical fact (where the arm is),
      never to process intent ("I will need this later")
- [ ] It MUST be released by observation (arrival elsewhere, or a joint match),
      not by a timer, a plan, or the end of a workflow step
- [ ] It MUST NOT block E_STOP or any P0 path: `stop`, `emergency_stop` and
      `release_e_stop` bypass the claim

**Scheduling still belongs upstream.** A Prefect global concurrency limit on a
shared location is the right way to stop two workflows contending for it, and
reduces how often the interlock has to refuse anything. It cannot replace the
interlock: manual commands from the UI reach the ExNode directly, and a scheduler
cannot know whether an arm actually retracted.

---

## Scenario 1: Plate stays in incubator across multiple UOs

### ❌ Incorrect mental model

"The incubator should lock the plate across multiple UOs."

This would:
- block other checks
- prevent manual access
- make recovery hard

### ✅ Correct model

**At the ExNode level:**
- Each UO:
  - acquires the plate resource
  - performs its action
  - releases the physical lock
- The plate remains physically inside the incubator, but not locked

**At the workflow / DB level:**
- The workflow:
  - marks the plate's logical location as "Incubator A"
  - does not schedule conflicting UOs elsewhere
- Other ExNodes see the plate as unavailable by policy, not by lock

**The plate is "where it is" by state, not by execution lock.**

### Why this works

- [ ] The incubator can still stream sensors
- [ ] The incubator can still accept manual commands
- [ ] The incubator can be interrupted safely
- [ ] The workflow retains semantic control
- [ ] Recovery is possible after failure or restart

---

## Scenario 2: Robot arm holds a resource during multi-step transfer

### Case A: Arm physically holds the object continuously

Example: `pick → move → place` (gripper never releases)

**Answer: ONE Unit Operation**

Why:
- the resource is physically locked the whole time
- releasing control mid-way would be unsafe
- execution must be atomic

So:
- one UO
- one resource lock
- one executor thread
- clean semantics

### Case B: Multiple steps with release points

Example: `pick → place on intermediate stand → wait → pick again → place elsewhere`

**Answer: MULTIPLE Unit Operations**

Why:
- the resource is not continuously controlled
- physical safety boundary exists
- human or system could intervene

Workflow handles:
- ordering
- delays
- conditional logic

ExNodes handle:
- each atomic manipulation safely

---

## The General Rule (resolves edge cases)

> **If releasing control would be unsafe or undefined → one Unit Operation.**
>
> **If releasing control is safe → multiple Unit Operations coordinated by workflow.**

---

## How Long-Lived Ownership is Expressed

### At the workflow layer

- Records resource intent (e.g. "plate stays incubating for 48h")
- Prevents scheduling conflicting operations
- May span hours or days

### At the DB layer

- Current location
- Assigned process
- Reservation metadata (optional)

### At the ExNode layer

- [ ] No awareness of "future intent"
- [ ] No persistent locks
- [ ] Only atomic enforcement during active UO

---

## Failure & Recovery

### With long-lived execution locks ❌

- lock lost on crash
- unclear ownership
- unsafe resumption
- manual recovery required

### With workflow-level ownership ✅

- DB still knows plate location
- DB still knows intended process
- ExNode can reconnect safely
- Operator can decide next step

**This is why the model matters.**

---

## Explicitly Forbidden

- [ ] Holding resources across UOs "for convenience"
- [ ] Treating incubators as "locking" plates
- [ ] Encoding process intent into execution locks
- [ ] Using ExNodes as schedulers
- [ ] Letting ExNodes remember future plans
- [ ] Long-lived execution locks
