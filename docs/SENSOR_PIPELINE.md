# Sensor Pipeline
> ExNodeFactory Documentation

This document defines the sensor architecture for ExNodes.
All implementations MUST conform to this contract.

---

## Core Principle

> **Sensors are observers, not controllers.**

---

## Sensor Manager Responsibilities

- [ ] Mediates all sensor access
- [ ] Schedules sensor primitives
- [ ] Rate-limits and throttles sensor reads
- [ ] Prevents interference with execution

---

## Sensor Read Invariants

- [ ] Sensor reads MAY be delayed or skipped
- [ ] Sensor reads MUST NEVER block Unit Operation execution
- [ ] Sensor reads run at priority P3 (lowest)

---

## Data Streaming

- [ ] Sensor data MUST be streamed asynchronously
- [ ] Preferred transport: MQTT
- [ ] Sensor data is published, not polled by consumers

---

## Sensor Logic Constraints

- [ ] Sensor logic MUST NOT change execution state directly
- [ ] Sensors do not control—they observe
- [ ] Sensor-triggered actions require workflow-level logic (external)

### Where the line falls in practice: reporting vs acting

The rule in full: **UOs must not depend on continuous sensor streams, and
execution control is determined by validated state transitions rather than by live
telemetry.** A precondition that genuinely needs a live value queries it
explicitly, on the executor — that is allowed, and is different from a stream
driving behaviour.

So the forbidden thing is **a sensor VALUE driving execution** — "temperature is
high, so open the drawer", or a UO whose admission consults the stream. Neither
ExNode does it, and that is structural rather than a convention:
`SensorManager` holds no driver reference, no UO reads the cached reading, and
neither ExNode supplies an `on_reading` hook that could act.

Loss of the transport is a different input: not a measurement of the process, but
the node discovering it can no longer reach its own device. Recovering from
disconnection is ExNode responsibility, so the watchdog belongs here — but it is
split in two, because only the second half is an action:

| Half | Is it an action? | Gate |
|---|---|---|
| **Report** — stop advertising READY, mark the device DISCONNECTED (`_report_connection_lost`) | **No.** The node describing *itself* truthfully. It commands no hardware and reads no sensor value; the input is the *transport* failing, not a measurement. | Always runs |
| **Recover** — re-initialise the driver (`_recover_connection`) | **Yes**, and the only one an ExNode performs on itself. | `AUTO_RECONNECT_ON_CONNECTION_LOSS` |

Reporting is not optional, and suppressing it is a known defect, not a
simplification: **H-IN5** was a node that kept answering READY over a dead socket
for hours while a scheduler dispatched work into nothing. Refusing to advertise a
capability you cannot deliver is honesty about state, not control of hardware.

Recovery is a **named switch in `constants.py` rather than behaviour buried in a
watchdog**. It defaults to `True`, because recovering from a dropped connection is
ExNode responsibility and an unattended device that heals itself is worth more than
one that waits for a human. Set it to `False` and the node reports the fault and
waits for an explicit `reconnect` from an operator or a workflow.

Whichever way it is set, the watchdog releases its own latch when nothing is in
flight — a latch left set turns the watchdog into a one-shot that silently
swallows every later connection loss.

### A lost link is DISCONNECTED, never ERROR

This one is not cosmetic, and getting it wrong makes the reconnect illegal.

`STATE_MODEL.md` reaches `ERROR` by exactly one route — *"fault during execution"*
— so `READY → ERROR` is not a transition the model has. It then **forbids
automatic recovery from ERROR**, and requires leaving `ERROR` to be an explicit
acknowledgement. Label a dead cable an error and the reconnect that follows is a
self-heal out of `ERROR`: two rules broken, one of them named in the
*Explicitly Forbidden* list.

`READY → DISCONNECTED` **is** in the table, and the model deliberately does not
prescribe *"whether disconnect/reconnect is required"* — that is left to the
implementer. So reporting a lost link as `DISCONNECTED` and then reconnecting is
simply connecting again: `DISCONNECTED → IDLE → READY`, the same path taken at
startup. Self-healing survives, and nothing recovers from `ERROR`.

`last_error` always carries the reason, because `DISCONNECTED` on its own reads
identically to "nobody ever connected this". Telling "never started" apart from
"was working and the link died" is the entire point of reporting it.

The state stays `DISCONNECTED` if recovery exhausts its retries — but
`_report_recovery_exhausted` still re-asserts it rather than assuming, because
each attempt runs `initialize`, which moves the state on as it goes and can leave
it part-way when it fails.

---

## Sensor Access Path

```
Sensor Hardware
      ↓
Executor Thread (owns hardware)
      ↓
Sensor Manager (schedules, rate-limits)
      ↓
MQTT Broker (async publish)
      ↓
Consumers (UI, workflows, storage)
```

---

## Explicitly Forbidden

- [ ] Sensor reads blocking the executor thread
- [ ] Sensor logic modifying execution state
- [ ] Direct sensor access bypassing the Sensor Manager
- [ ] Synchronous sensor queries from UI or workflows

---

## Implementation Status (current)

**Implemented:**
- A shared `SensorManager` in `core/sensor_manager.py`, used by
  `incubator`. It owns the poll cadence, the busy-vs-broken
  distinction, consecutive-failure counting, the reading cache and the publish
  cadence. Each ExNode supplies only what the loop cannot know: the read, a
  readiness gate, a recovery handler, and optionally a telemetry publisher.
  Reads are dispatched through `executor.call(...)` with a short timeout (P3 —
  never blocks a UO) and persisted via a dedicated `LogManager` source
  (`<category>_sensor`). Do not hand-roll a new loop; compose one of these.
- MQTT publishing, via `core/telemetry.py` (the message) and
  `core/mqtt_publisher.py` (the transport). **Off unless `MQTT_ENABLED`** is set:
  two publishers on one topic with the same `client_id` produce duplicate
  readings, so moving a device across is a deliberate step. Requires the `mqtt`
  extra (`uv sync --extra mqtt`); without it, or without a broker, publishing is
  a silent no-op and the DB log trail is unaffected.

### The readiness gate, and two kinds of skip

`SensorSchedule` covers cadence; `SensorHooks.should_read` covers whether there is
a session to read at all. A closed gate **skips the tick without dispatching and
without counting a failure** — because the failure count means "the driver was
asked and it raised", which is evidence about the link, and a caller that already
knows there is no session has learned nothing.

This matters because the stream outlives individual sessions. A watchdog reconnect
clears readiness and then re-runs `initialize` repeatedly, tearing the driver down
and rebuilding it. Polling through that window puts sensor traffic on a serial port
mid-reopen, and every read fails by construction — so an ungated stream would keep
re-declaring the very connection loss the reconnect is busy fixing.

A gate may return a `bool`, or a `ReadDecision` when the two skip flavours differ:

| Return | Meaning |
|---|---|
| `READ` / `True` | Poll now. |
| `SKIP` / `False` | No read; **counted failures stand**. You do not know why a read would fail. |
| `SKIP_AND_RESET` | No read; **counted failures are cleared**. You know exactly why a read would fail and it is not the link. |

Use `SKIP_AND_RESET` sparingly and deliberately: it discards evidence. The
canonical case is a device whose motions hold a hardware lock. While a motion
holds it, reads fail because the hardware is busy, not because the link is down.
Without the reset, two failures before a move plus one after reach the threshold
and reconnect the device just as it finishes moving.

Worked gates:

```python
# incubator — one kind of skip, so a bool is enough
def _sensor_gate() -> bool:
    return _DRIVER is not None and _READY.is_set()

# a device whose motions hold a lock: two kinds, so the distinction has to be expressed
def _sensor_gate() -> ReadDecision:
    if _DRIVER is None or not _DRIVER.is_ready:
        return ReadDecision.SKIP             # nothing learned about the link
    if _hw_lock_busy():
        return ReadDecision.SKIP_AND_RESET   # motion owns the hardware, not a fault
    return ReadDecision.READ
```

### Stopping: never from an emergency path with a join

`stop()` waits up to `join_timeout_s` for the thread to wind down. **Pass
`stop(join=False)` from any P0 path.** A P0 operation bypasses the executor queue
precisely so it waits on nothing, and a read already in flight can take as long as
its own budget — so a joining stop would put telemetry latency in front of cutting
power. Signalling is what stops the stream; the join only makes it observable.

Keep the manager instance across stop/start rather than rebuilding it. Only the
manager that owns the old thread can wait it out on the next `start()`, instead of
leaving two loops polling one device.

### Reading is not the same as publishing to the log trail

`SensorLogging` decides how a stream writes itself to `/db/logs`: the message
operators search on, the details format they scan, and whether **every failed
read** writes a warning row. That last one scales with the poll rate — the
incubator at 10 s can afford a row per failure, a device polled every second would
write thousands over an hour of downtime and bury the trail. An ExNode moving onto this
manager keeps the exact line it already wrote, so its history stays one format.

### Separate poll and publish schedules

`SensorSchedule.publish_every` is a ratio, not a second interval: publish on
every Nth reading. The cache backs a 2-second UI poll so it is refreshed often;
a telemetry consumer needs nothing like that rate and the broker may be remote.
The incubator polls every 10 s and publishes every 6th reading (~60 s).

### The wire format is a contract

The envelope is a shared sensor-handler format: other publishers in a lab can
emit it too, and a dashboard subscribing to it routes a reading to a display
section **by its `sensor_type` string**.
Renaming a key renames it for every subscriber; changing `sensor_type` makes the
reading vanish from the dashboard. An ExNode taking over publishing for a device
must emit what that device's previous publisher emitted, or the migration
silently removes telemetry the lab already had. See
`incubator/telemetry.py` for the mapping and `core/telemetry.py` for the shape.

**Not yet implemented (planned):**
- A broker in `docker-compose.yaml` — mosquitto is still commented out, on the
  assumption that a lab already running this format has a broker to point at.
