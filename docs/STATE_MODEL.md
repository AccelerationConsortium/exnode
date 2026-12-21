# Execution State Model
> ExNodeFactory Documentation

This document defines the execution state machine for Execution Nodes (ExNodes).
All implementations MUST conform to this contract.

---

## States (exactly six, no others)

- [ ] **DISCONNECTED** – hardware not connected
- [ ] **IDLE** – connected, but execution preconditions not satisfied
- [ ] **READY** – all physical and logical preconditions satisfied
- [ ] **RUNNING** – a unit operation is executing
- [ ] **ERROR** – fault requiring operator intervention
- [ ] **E_STOP** – emergency stop engaged

---

## State Invariants

- [ ] Only **READY** permits Unit Operation execution
- [ ] **READY** is distinct from **IDLE**
- [ ] Execution state MUST be cached in memory
- [ ] Status queries MUST NEVER touch hardware
- [ ] State MUST be observable (Status Manager)

---

## Readiness Contract

**READY** is the result of this predicate:

```
READY ⇔ connections_ok ∧ device_state_ok ∧ resources_ok ∧ safety_ok
```

| Predicate | Meaning |
|-----------|---------|
| `connections_ok` | All devices connected and responding |
| `device_state_ok` | Devices in expected operational state (e.g. homed, initialized) |
| `resources_ok` | Required resources available and not locked |
| `safety_ok` | No active faults, interlocks satisfied |

### Transition Rules

- [ ] If **all** terms are true → transition to READY
- [ ] If **any** term becomes false → transition back to IDLE
- [ ] Predicate terms are ExNode-type-specific but the structure is fixed

---

## Permitted Transitions

| From         | To           | Trigger                        |
|--------------|--------------|--------------------------------|
| DISCONNECTED | IDLE         | connect succeeds               |
| IDLE         | READY        | preconditions satisfied        |
| IDLE         | DISCONNECTED | disconnect                     |
| READY        | RUNNING      | unit operation starts          |
| READY        | IDLE         | preconditions lost             |
| READY        | DISCONNECTED | disconnect                     |
| RUNNING      | READY        | unit operation completes       |
| RUNNING      | ERROR        | fault during execution         |
| RUNNING      | E_STOP       | emergency stop                 |
| ERROR        | IDLE         | error acknowledged / recovered |
| ERROR        | DISCONNECTED | disconnect                     |
| E_STOP       | DISCONNECTED | `release_e_stop` (clears the latch, tears the session down) |
| ANY          | E_STOP       | emergency stop (always valid)  |

---

## Error Recovery

> **Error recovery patterns are ExNode-type-specific.**

The architecture defines:
- [ ] ERROR → IDLE requires explicit acknowledgment (not automatic)
- [ ] ERROR → READY is forbidden (must pass through IDLE)
- [ ] ERROR → RUNNING is forbidden

The architecture does NOT prescribe:
- Specific recovery primitives
- Whether disconnect/reconnect is required
- Physical intervention requirements

These are left to implementers based on:
- Device characteristics
- Fault types
- Safety requirements

---

## Explicitly Forbidden

- [ ] Starting a Unit Operation from any state other than READY
- [ ] Querying hardware to determine state
- [ ] States not listed above
- [ ] Automatic recovery from ERROR
- [ ] Transitioning ERROR → READY directly
