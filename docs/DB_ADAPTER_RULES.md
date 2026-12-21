# Database Adapter Rules
> ExNodeFactory Documentation

This document defines the **Database Adapter Contract** for the Execution Node
architecture.  
It specifies *capabilities and semantics*, not table names or schemas.

> **Status:** this is a target contract. No ExNode reads its database through
> a `DBAdapter` today: every node uses `DatabaseManager` (`core/database.py`)
> against the schema in `db/01_example_schema.sql` (or a lab database with the
> same tables). For how a node actually reads and writes its databases, see
> [`DB_AND_PERSISTENCE.md`](DB_AND_PERSISTENCE.md).

Any database (existing or new) may be used with this system **if and only if**
it satisfies the capabilities defined below, either directly or through a
semantic adapter layer.

This design intentionally avoids enforcing a single canonical schema in order
to support:
- existing laboratory databases
- LIMS and ELN integrations
- workflow-engine databases
- vendor-provided schemas
- user-preferred naming and structure

---

## 1. Core Principle

> **Databases provide facts.  
The execution system provides meaning.**

The database is treated as **durable infrastructure**, not as a control engine.
Execution logic, safety, scheduling, and state machines must not be implemented
inside the database.

---

## 2. Adapter-Based Integration Model

The execution system interacts with the database **only through a DB adapter
layer**. The adapter is responsible for translating between:

- the **user’s preferred schema**, and
- the **semantic concepts required by the Execution Node architecture**.

The execution system MUST NOT assume:
- specific table names
- specific column names
- a specific normalization strategy
- a specific database engine

---

## 3. Mandatory Database Capabilities

A database is compatible with this system if it can represent the following
seven capabilities.

### DBC-1: Device Registry Capability

The database must represent **physical devices** with:
- stable identifiers
- device type or class
- connection metadata (logical, not live handles)

Examples of acceptable representations:
- `devices`, `instruments`, `assets`, `equipment`
- relational tables, JSON documents, or graph nodes

The database MUST NOT store:
- live device handles
- open connections
- executor thread state

---

### DBC-2: Device Grouping / Execution Node Derivation

The database must allow the execution system to infer:
- which devices are controlled together
- which devices share physical resources
- which devices are co-located or bound to the same host

Grouping MAY be represented via:
- explicit grouping tables
- shared host identifiers
- shared workflow references
- metadata tags
- graph relationships

Execution Nodes MAY be **derived dynamically** and do not need to be stored as
first-class database entities.

---

### DBC-3: Execution History Capability

The database must persist records of execution, including:
- what was executed
- when it was executed
- execution outcome
- execution priority or class (if available)

This may be represented as:
- workflow runs
- job records
- audit logs
- deployment instances

The database MUST NOT store:
- live execution state
- transient executor status

---

### DBC-4: Resource and Storage Capability

The database must represent:
- logical resources (e.g. plates, samples, consumables)
- storage locations
- associations between resources and locations
- historical movement or usage (recommended)

Names and structure are flexible:
- `storage_locations`, `containers`, `inventories`, `slots`
- relational or document-based

The execution system treats storage state as **authoritative but asynchronous**.

---

### DBC-5: Sensor Observability Capability

The system must be able to associate sensors with:
- devices
- resources
- execution contexts

Sensor data MAY be stored:
- in the same database
- in a dedicated time-series database
- via streaming infrastructure (e.g. MQTT)

The execution system requires:
- sensor metadata
- references to sensor streams

It does NOT require ownership of sensor storage.

---

### DBC-6: Runtime Configuration Mutability

The database must allow changes to:
- device assignments
- execution node instantiation
- enable/disable state
- connection metadata

**Without modifying code or rebuilding containers.**

This capability is essential for:
- redeployment
- hardware replacement
- lab reconfiguration
- simulation modes

---

### DBC-7: Ontology / Semantic Mapping Capability (Strongly Recommended)

The database SHOULD support semantic mapping via at least one of:
- SQL views
- metadata tables
- JSON annotations
- labels or tags

This enables:
- alignment with the terminology used in `docs/ARCHITECTURE.md`
- avoidance of naming conflicts (e.g. biological vs execution “cells”)
- portability across labs and schemas

---

## 4. Physical Schema vs Ontology

The execution system explicitly distinguishes:

| Layer | Purpose | Stability |
|-----|--------|----------|
| Physical schema | Durable storage | High |
| Ontology / views | Semantic meaning | Medium |
| API / UI vocabulary | Human interaction | Flexible |

Physical schemas SHOULD be treated as immutable infrastructure.
Semantic meaning SHOULD be introduced via ontology views or adapters.

---

## 5. Explicit Non-Requirements

The following are **not required** for compatibility:

- a `nodes` table (or any specific table name for execution nodes)
- a specific execution schema
- foreign keys encoding control logic
- triggers implementing execution flow
- a single unified database

---

## 6. Explicitly Forbidden Practices

The following practices are forbidden:

- encoding execution logic in SQL triggers
- storing live executor or device state in the database as a source of
  truth (`device_live_state`, from `db/12_device_live_state.sql`, is
  observability only: it is published for dashboards and is never read to make
  a decision)
- using the database as a scheduler
- requiring schema renaming to integrate
- coupling UI behavior directly to physical tables

---

## 7. Adapter Responsibility Summary

A DB adapter MUST:
- translate user schema into semantic concepts
- expose device, resource, and execution facts
- remain stateless with respect to execution

A DB adapter MUST NOT:
- manage execution state
- implement priority logic
- access hardware
- enforce safety constraints

---

## 8. Relationship to Execution Nodes

Execution Nodes:
- load configuration from the database at startup
- observe database updates asynchronously
- cache execution state internally
- persist historical records non-blocking

The database is **never in the execution loop**.

---

## 9. One-Sentence Rule

> **If a database can describe devices, grouping, execution history, resources,
and sensors—by any naming or structure—it can be adapted to this system.**

---

## 10. Intended Use

This document is intended to:
- guide integration with existing databases
- prevent unnecessary schema rewrites
- support heterogeneous lab environments
- ensure architectural consistency across deployments
- provide a reviewer-facing statement of generality


## 11. Execution Node Instantiation Support

The database adapter must provide sufficient information to allow the
runtime to determine:
- which Execution Node Instances exist,
- which are enabled,
- where they should run.

How this information is represented is user-defined and schema-agnostic.

---

## 12. Canonical DBAdapter Interface

The framework defines a minimal, stable interface shape.
See `src/execution_node/core/db_adapter.py` for the Python Protocol.

### Required Methods

| Method | Purpose |
|--------|---------|
| `get_node_instances(host_id)` | Deterministic instantiation, prevents duplicates |
| `get_node_instance_config(node_instance_id)` | Bridge between Node Types (code) and Instances (data) |
| `get_devices_for_node(node_instance_id)` | Know exactly which devices the Execution Node owns |
| `get_resources_for_node(node_instance_id)` | Resource Manager starts from known inventory |
| `update_resource_state(resource_id, new_state)` | Handoff between execution and orchestration |
| `get_sensors_for_node(node_instance_id)` | Configure Sensor Manager without touching hardware |
| `record_execution_event(event)` | Provenance, debugging, auditing (non-blocking) |

### Optional Methods

| Method | Purpose |
|--------|---------|
| `get_unit_operation_metadata(node_type)` | UI/validation, not required for execution |

### Interface Design Goals

- [ ] Schema-agnostic
- [ ] Reflects Execution Node concepts, not DB tables
- [ ] Avoids leaking workflow or scheduler logic
- [ ] Supports cold start, runtime operation, and recovery
- [ ] Remains small and stable

If an adapter method is not required for execution correctness, it should not be mandatory.