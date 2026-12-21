# Priority and Safety
> ExNodeFactory Documentation

This document defines the priority model and safety invariants for Execution Nodes. 

The priority model can be customized by the users according to their needs.

---

## Priority Classes (fixed, mandatory)

| Priority | Class      | Description                    |
|----------|------------|--------------------------------|
| P0       | EMERGENCY  | E_STOP                         |
| P1       | MANUAL     | UI / CLI commands              |
| P2       | AUTOMATED  | Workflow-driven operations     |
| P3       | SENSOR     | Sensor reads / background tasks|

---

## Priority Invariants

- [ ] Higher priorities MUST preempt lower priorities
- [ ] Manual commands (P1) MUST preempt automation (P2)
- [ ] Sensor tasks (P3) MUST NEVER block execution
- [ ] Priority classes are fixed—do not add or reorder

---

## Cancellation and Abort

- [ ] Cancellation MUST be implemented as a primitive
- [ ] Abort MUST be implemented as a primitive
- [ ] Both are subject to priority rules

---

## Emergency Stop (E_STOP)

- [ ] E_STOP MUST bypass all software queues
- [ ] E_STOP MUST immediately place hardware in a safe state
- [ ] E_STOP MUST function even if the software stack is unresponsive
- [ ] E_STOP is always P0—highest priority, no exceptions

---

## Task Queue Rules

- [ ] All execution is governed by a priority-aware task queue
- [ ] The executor thread processes tasks in priority order
- [ ] Preemption is mandatory for higher-priority tasks

---

## Explicitly Forbidden

- [ ] Sensor tasks blocking execution
- [ ] Automation overriding manual commands
- [ ] E_STOP being queued or delayed
- [ ] Priority logic implemented in the database or adapters

---

## Implementation Status (current)

What is implemented today vs. what this contract still requires:

**Implemented:**
- P0 emergency bypass: `stop()` is not queued — it has no `@unit_operation`
  decorator, runs on the caller thread, and calls
  `_TASK_MANAGER.fail_running_tasks(...)`. E_STOP is never delayed by the
  executor queue.
- P3 isolation: sensor streams run on a dedicated background thread
  (`core.SensorManager`, used by `incubator`) and dispatch reads
  through `executor.call(...)` with short timeouts — they never block UOs. Since
  the queue is FIFO rather than priority-aware, this thread-plus-timeout
  arrangement IS the P3 mechanism: a read that cannot get the executor within its
  timeout is skipped rather than queued ahead of anything.

  The stronger requirement is that **background tasks execute only when the device
  is idle and never interrupt active operations.** The second half holds
  unconditionally — the executor is single-threaded and non-preemptive,
  so a queued read cannot interrupt anything. The first half is approximated rather
  than enforced: a read is enqueued and runs when the executor reaches it, and the
  short timeout turns "the device was busy" into a skip. A type whose motions hold
  a hardware lock can go further and check that lock in its readiness gate
  (`SKIP_AND_RESET` in [`SENSOR_PIPELINE.md`](SENSOR_PIPELINE.md)), so it genuinely
  does not poll while a motion owns the device. Full enforcement waits on the priority-aware
  queue below.
- P0 vs P3 on teardown: a P0 stop signals the sensor stream and does **not** wait
  for it (`SensorManager.stop(join=False)`). Joining would put a P3 read's
  remaining budget in front of an emergency action, inverting the ordering this
  document exists to protect.
- Priority classes are declared as metadata on every UO
  (`UNIT_OPERATIONS[*]["priority"]`) and accepted in REST request bodies.

**Not yet implemented (planned):**
- A priority-aware queue in the Task Manager / Executor. Today the single
  executor processes admitted UOs strictly FIFO; the P1-preempts-P2 and
  background-only-when-idle orderings are not enforced, and the `priority`
  field on requests is informational only.

Until the priority queue lands, the safety posture is: emergency stop bypasses
the queue entirely, and everything else is first-come-first-served.

### What a driver's `emergency_stop` must do

The two requirements above are separate, and an implementation has to meet both:

1. **Reach the hardware promptly** — do not queue behind an in-flight command.
2. **Leave the hardware safe** — stop motion *and* retain any held load.

Requirement 2 is the one that is easy to get wrong. Cutting power stops motion,
but on a device holding a load it can also drop it (an arm whose servos lose power
releases its grip and sags): a stop, but not a safe state. Use the controller's
halt or abort command, which stops the work while keeping the device under
control.

The incubator's `PLR_inheco` driver is the worked example. Its `emergency_stop`
sends the SCILA's `Abort` first, over a path no running command can block
(`_send_p0_abort`), and only then disables temperature control, best-effort,
because that goes through pylabrobot's locked path and may fail while a drawer
command holds the lock. It also shows the limit of software: the abort ends the
operation at its next boundary, and a drawer already moving completes its
travel. A motion that must stop mid-travel needs a hardware interlock, and the
physical E-stop is the answer when the software path is gone.

Because only the driver knows which commands its controller offers,
`CentrifugeDriverBase.emergency_stop` is abstract: every centrifuge driver has to
make this decision rather than inherit a silent default.

### Every stop needs a release

An E_STOP stays latched until `release_e_stop`, which tears the session down.
Every ExNode that mounts `/stop` must therefore also mount `/release_e_stop`:
the shared UI header shows RELEASE for every node it can latch, and a node
without the route leaves the operator with a latched device and a 404. For the
same reason, an MCP adapter that offers a stop tool must offer a
release tool next to it. `abort` and `acknowledge_error` move ERROR to IDLE,
not to READY, so operations wait for a fresh connect; they never clear an E_STOP.
