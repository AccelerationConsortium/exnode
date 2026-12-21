# ExNodeFactory documentation

Start here. The documents are grouped by **what you are trying to do**, because
the filenames alone do not tell you which of them you need.

An **ExNode** (Execution Node) is a small service that owns one piece of lab
hardware: it exposes that hardware's operations over HTTP (and optionally MCP
and Prefect), enforces the safety rules around them, and records what happened
to a database. One ExNode **Type** per category of device (this repo ships a
centrifuge and an incubator as examples); one **driver** per vendor/model within
a type.

---

## I want to run it

| Start with | For |
|---|---|
| [`../QUICK_START.md`](../QUICK_START.md) | The shortest path to a running node |
| [RUNBOOK_SETUP_AND_RUN.md](RUNBOOK_SETUP_AND_RUN.md) | Full setup with no code changes — Docker, env, the UI |
| [DB_AND_PERSISTENCE.md](DB_AND_PERSISTENCE.md) | The database it needs, and **why an unedited seed leaves your dashboard silently empty** |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | When it does not work |

**Read the seed section before your first run.** A node finds its own identity by
matching its IP against the database. Get that wrong and nothing raises an
error — the hardware works and the dashboard stays blank, which is the hardest
failure to diagnose because it looks like success.

## I want to understand how it works

Read in this order; each assumes the one before it.

| Document | What it explains |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | The layers, the single executor thread, and what may touch hardware |
| [STATE_MODEL.md](STATE_MODEL.md) | The device state machine every driver obeys |
| [UNIT_OPERATIONS.md](UNIT_OPERATIONS.md) | What a Unit Operation is and its resource semantics |
| [PRIORITY_AND_SAFETY.md](PRIORITY_AND_SAFETY.md) | P0–P3 priorities, and why emergency stop bypasses the queue |
| [MANAGERS.md](MANAGERS.md) | Task/Log/Status/Resource managers, and the resource persistence contract |
| [ADAPTERS.md](ADAPTERS.md) | REST (required), MCP and Prefect (optional) |
| [SENSOR_PIPELINE.md](SENSOR_PIPELINE.md) | Telemetry and MQTT publishing |
| [MULTI_DEVICE_NODE.md](MULTI_DEVICE_NODE.md) | When a device is a new ExNode Type vs a sub-device of one |
| [DB_ADAPTER_RULES.md](DB_ADAPTER_RULES.md) | The database adapter contract |

## I want to add hardware

**First decide which you are doing** — it changes almost everything:

- **A new vendor or model in a category that already exists** (another
  centrifuge, another incubator) → you are adding a **driver**, not an ExNode Type.
- **A device category with no package yet** → a new **ExNode Type**.

[MULTI_DEVICE_NODE.md](MULTI_DEVICE_NODE.md) settles the case where a device is
physically coupled to another.

| Then | |
|---|---|
| `.claude/skills/scaffold-exnode` | The guided path. Ask Claude to scaffold it; the skill runs the interview and follows the rules below |
| [AGENT_ZERO_CODE_EXNODE.md](AGENT_ZERO_CODE_EXNODE.md) | The same build, described as a runbook |
| [NEW_EXNODE_CHECKLIST.md](NEW_EXNODE_CHECKLIST.md) | Every file a new ExNode Type touches, in and out of the package |
| [`../templates/README.md`](../templates/README.md) | What the template contains and which placeholders to replace |
| [`../cursor.rules`](../cursor.rules) | The repo's binding constraints — layering, seeds, resource managers, safety |

The last step of any new ExNode is its own guide doc, from
[`../templates/docs/EXNODE_GUIDE_TEMPLATE.md`](../templates/docs/EXNODE_GUIDE_TEMPLATE.md).
Whoever deploys the hardware is usually not whoever built it, and what they need
most — which seed values are placeholders, what the emergency stop does
physically, which operations have never run on a real device — is not visible
anywhere in the code.

## I have the hardware in front of me

Each ExNode Type you add ships a guide (`docs/<TYPE>_EXNODE_GUIDE.md`, from
[`templates/docs/EXNODE_GUIDE_TEMPLATE.md`](../templates/docs/EXNODE_GUIDE_TEMPLATE.md))
that covers bring-up: the seed, the mock smoke test, and the order to exercise the
hardware in.

An operation that *returns* success is not an operation that *did* something.
Confirm physically: a device can accept a stop command and then finish its move
anyway.

---

**If a document and the code disagree, the code is right** — and the document is
a bug worth fixing.
