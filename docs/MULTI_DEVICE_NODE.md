# Multi-Device Execution Node
> ExNodeFactory Documentation

This document defines the rules for ExNode boundaries and multi-device ExNodes.
All implementations MUST conform to this contract.

---

## Core Principle

> **An ExNode is defined by control coupling, not proximity, workflow order, or data flow.**

Two devices belong in the same ExNode **only if** separating them would make at least one Unit Operation unsafe, non-deterministic, or impossible to execute atomically.

---

## Boundary Rule (canonical)

> Two devices belong in the same ExNode if and only if at least one Unit Operation requires them to be controlled atomically under a single execution authority.

### Corollaries

- [ ] Shared physical objects → same ExNode
- [ ] Real-time coordination → same ExNode
- [ ] Safety interlocks → same ExNode
- [ ] Sequential dependency only → **separate ExNodes**
- [ ] Data flow only → **separate ExNodes**
- [ ] Proximity only → **separate ExNodes**

---

## Decision Tree

> **The operator makes the final decision.**
> This decision tree is a structured guide, not an automatic rule.
> ExNode boundaries are a design choice made by humans with domain knowledge.

When deciding whether Device A and Device B belong in the same ExNode, ask the following questions **in order**:

### Q1 — Do they share an exclusive physical resource?

(object, space, or energy that cannot be safely accessed independently)

Examples:
- the same plate
- the same robot workspace
- the same chamber interior
- the same motion envelope

| Answer | Result |
|--------|--------|
| ✅ Yes | **Same ExNode** |
| ❌ No  | Go to Q2 |

---

### Q2 — Must they be synchronised at sub–Unit Operation timescales?

(millisecond–second coordination, not "workflow order")

Examples:
- robot must move while camera observes
- door must stay open during placement
- sensor feedback gates motion in real time

| Answer | Result |
|--------|--------|
| ✅ Yes | **Same ExNode** |
| ❌ No  | Go to Q3 |

---

### Q3 — Would independent control create a safety hazard?

Examples:
- robot could move while door is closed
- incubator door could close on moving plate
- two actuators could collide

| Answer | Result |
|--------|--------|
| ✅ Yes | **Same ExNode** |
| ❌ No  | Go to Q4 |

---

### Q4 — Can at least one complete Unit Operation be executed without the other device?

| Answer | Result |
|--------|--------|
| ❌ No (mutually required) | **Same ExNode** |
| ✅ Yes | Go to Q5 |

---

### Q5 — Is the relationship purely sequential or logistical?

("do A, then B" without tight coupling)

| Answer | Result |
|--------|--------|
| ✅ Yes | **Separate ExNodes** |
| ❌ No  | Reconsider earlier answers |

---

## Examples

### Example 1: Robot arm + plate reader (shared workspace)

**Answer: SAME ExNode**

Why:
- Shared physical resource (plate, workspace)
- Synchronous coordination required (robot must complete before reader starts)
- Safety coupling (collision risk)

---

### Example 2: Two incubators on the same bench

**Answer: SEPARATE ExNodes**

Why:
- No shared physical resource
- No synchronous coordination
- No safety coupling
- Each can execute Unit Operations independently

**Proximity ≠ coupling.**

---

### Example 3: Robot arm + camera used only for logging

**Answer: SEPARATE ExNodes** (usually)

If:
- the camera does not gate motion
- the robot does not wait for camera feedback

Then the camera is:
- an observer
- not part of the execution authority

Camera data flows *around* the ExNode, not *inside* it.

---

### Example 4: Robot arm + camera for grasp verification

**Answer: SAME ExNode** (a multi-device ExNode)

Suppose a camera mounted on a robot arm checks every grasp: after the gripper
closes on a plate, the arm may lift only once the camera confirms the plate is
seated in the jaws. The camera is a *separate* device (its own driver, its own
connection, connected independently) but it belongs to the **same** ExNode as
the arm. Compare Example 3, where the same camera only records and the two stay
separate.

Why (see the decision questions above):
- **Feedback gates motion → same ExNode.** The camera's answer decides whether
  the next motion happens, in the middle of one `pick` Unit Operation. That is a
  sub-Unit Operation timescale (Q2); a workflow layer between them could not
  stop the lift in time.
- **Safety.** Lifting an unconfirmed grasp can drop or crush a plate, so the
  check cannot be skipped by calling the arm on its own (Q3).
- **The Unit Operation is inherently multi-device.** `pick` cannot be completed
  correctly by either device alone.

How it satisfies the rules despite being two devices:
- Both drivers are owned by the **one** executor thread and their primitives run
  serially on it: close gripper, capture and check, then lift. This is NOT two
  executor threads (which is forbidden); it is one thread owning two device
  handles.
- The check is coordinated **inside** the ExNode (`pick` calls the camera
  between closing and lifting, and releases or stops on a failed check); it is
  not a cross-ExNode call.

In code, the camera would live **nested** under the arm's ExNode
(`ex_node_types/<arm_type>/camera/`) with its own `primitives.py`, `drivers/`,
and `service.py`, so it attaches to the arm ExNode rather than being
auto-discovered as a standalone ExNode Type. See
[`ARCHITECTURE.md`](ARCHITECTURE.md) ("Multi-device ExNodes (nested
sub-devices)") for the package layout.

---

### Example 5: Transport robot + incubator

**Answer: SEPARATE ExNodes**

Why:
- Transport UO ends when plate is placed
- Incubator UOs begin after placement
- Coupling happens at the workflow level, not execution level

The handoff is a storage/resource update, not shared control.

---

### Example 6: Incubator + built-in sensors

**Answer: SAME ExNode**

Why:
- Sensors are intrinsic
- They gate readiness
- They are not optional observers

Built-in sensors are part of the execution authority.

---

## Single Executor Thread Rule

- [ ] Each ExNode has exactly ONE device executor thread
- [ ] The executor thread initializes ALL device connections
- [ ] The executor thread owns ALL hardware handles
- [ ] The executor thread executes ALL primitives serially
- [ ] NO other thread, manager, adapter, or UI may access hardware

> **Multi-device ExNodes:** "one executor thread" does NOT mean "one device." A
> single ExNode MAY own multiple device drivers/handles (e.g. a robot arm plus a
> nested grasp-verification camera); they all connect on, and run their primitives
> serially through, that ONE thread. Multiple *executor threads* per ExNode remain
> forbidden; multiple *devices* on one thread are expected for coupled hardware.
> Long-running background activities (a video stream, a sensor poll) must not
> hold the thread: submit short primitives one at a time and sleep/cancel-check
> off-thread between them, so higher-priority unit operations can interleave.

---

## Unit Operation Scope

- [ ] Unit Operations MAY span multiple devices within the same ExNode
- [ ] Unit Operations MUST NEVER span multiple ExNodes
- [ ] Cross-device coordination is internal to the ExNode

---

## Resource Management

- [ ] Exclusive physical resources MUST be declared explicitly
- [ ] Resource acquisition is scoped to Unit Operation lifetime
- [ ] Resource contention MUST be visible and enforceable

---

## Cross-ExNode Coordination

- [ ] ExNodes NEVER call each other directly
- [ ] Cross-ExNode coordination happens ONLY in external workflows
- [ ] Shared resources between ExNodes are managed via DB and workflow layer

### Shared Resources (e.g., robot corridor, central hotel)

Shared physical resources that span multiple ExNodes are managed by:

| Layer | Responsibility |
|-------|---------------|
| **Database** | Tracks resource state, location, availability |
| **Workflow** | Schedules access, prevents conflicts, enforces policy |
| **ExNode** | Acquires/releases during active UO only |

ExNodes:
- [ ] Query DB for resource availability before UO
- [ ] Do NOT communicate directly with other ExNodes
- [ ] Do NOT hold cross-ExNode locks, except a safety interlock on shared
      physical space

The one exception is a **safety interlock**: for example, an arm parked on a
bench another arm can reach holds its claim across unit operations, for as long
as it physically stands there. The claim lives in the database, not in a call
between ExNodes, and it never blocks a P0 path. See `docs/UNIT_OPERATIONS.md` ("Exception: safety interlocks on shared
physical space") for the rules such a claim must follow.

The database is the **source of truth** for shared resource state.

---

## Thread Safety Assumptions

- [ ] Assume all USB, serial, and vendor SDK calls are NOT thread-safe
- [ ] Concurrent device access is forbidden
- [ ] Deterministic serial execution is required for safety

---

## Explicitly Forbidden

- [ ] Hardware access outside the executor thread
- [ ] Concurrent device access within an ExNode
- [ ] Cross-ExNode calls
- [ ] Unit Operations spanning multiple ExNodes
- [ ] Multiple executor threads per ExNode
- [ ] Grouping devices by proximity alone
- [ ] Grouping devices by workflow order alone
- [ ] Grouping devices by data flow alone
