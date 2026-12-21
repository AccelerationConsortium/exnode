"""
Optional: resource / occupancy manager for {EXNODE_NAME}.

Replace {EXNODE_NAME} with your display name or delete this file if the device has no
named positions to track.

When to implement
-----------------
- The device has discrete locations (slots, buckets, transfer stations) and unit
  operations must enforce rules (e.g. "cannot load if destination occupied").

Reference implementation
------------------------
``src/execution_node/ex_node_types/incubator/resource_manager.py`` is the fullest
example: it implements the whole persistence contract below (self-seed, rowcount
check, typed-column routing). ``centrifuge/resource_manager.py`` is a simpler variant.

Persistence contract (keep consistent across ExNodes, see docs/MANAGERS.md)
---------------------------------------------------------------------------
A manager that persists to ``storage_locations`` MUST:

- **Self-seed on connect.** For each entry in ``DEFAULT_RESOURCES`` run
  ``INSERT INTO storage_locations (device_id, location_number, location_name, status)
  VALUES (…, 'available') ON CONFLICT (device_id, location_number) DO NOTHING``.
  Idempotent — creates missing rows, never touches an existing row — so no manual
  seed step is needed and occupancy always has a row to persist to.
- **Keep ``DEFAULT_RESOURCES`` and the bootstrap ``.sql`` identical** (location_number + name).
- **Check the rowcount on persist**: warn if an ``UPDATE`` changed 0 rows (never lose a write
silently).
- **Route the typed column**: int plate id → ``plate_id`` (INTEGER), string barcode/id →
  ``plate_barcode`` (TEXT, leave ``plate_id`` NULL), empty → both NULL. Never a string in
  ``plate_id``.
- **Degrade to in-memory on a genuine DB error** (unreachable) rather than failing connect.
- **Refresh before physical-action validation** (if this manager reads its state
  back from ``storage_locations``; a write-only mirror has nothing to refresh from). Ship
  ``refresh_from_db() -> bool`` and call it at the top of every ``validate_*``
  that gates something physical. In-memory state stays authoritative for READS
  (``/status`` is polled and must not query the DB per poll), but hydrating only
  in ``__init__`` means a plate ANOTHER ExNode placed and recorded mid-session
  is invisible until the next connect -- so cross-ExNode handoff would only work
  if the handoff preceded connect. Another device loading a carrier or a
  transfer station mid-session is the normal case, not an edge one. Make it best-effort: return a
  bool, never raise, so a DB blip cannot block an operation the last known state
  can still judge. Skip it where the validator has nothing to validate.
- **Fetch outside the lock, apply inside.** Split the hydrate into
  ``_fetch_rows()`` (does the query, no locking) and ``_apply_rows(rows)``
  (copies into ``_state``, caller holds the lock). Holding the lock across a
  database round-trip blocks every other reader for its duration.
- **A persisted ``unknown`` must survive the refresh path**, not just the
  ``__init__`` path -- reading it back as ``available`` turns "nobody has
  looked" into "confirmed empty" on every refresh.

Documentation
--------------
- ``docs/MANAGERS.md`` — Resource Manager → Persistence contract
- ``docs/DB_AND_PERSISTENCE.md`` — ``storage_locations`` (DBC-4)

Database
--------
Ship an idempotent bootstrap SQL file under ``db/`` (pattern:
``db/04_bootstrap_centrifuge_resources.sql``) whose ``location_number`` / ``location_name``
match your ``DEFAULT_RESOURCES``. It is OPTIONAL at runtime (the manager self-seeds);
keep it for out-of-band provisioning of a fresh DB. Use ``ON CONFLICT … DO NOTHING``.

Wiring in service.py
--------------------
After ``device_id`` is known on successful connect/initialize::

    global _RESOURCE_MANAGER
    _RESOURCE_MANAGER = YourResourceManager(device_id=device_id)

Call validation before driver primitives and apply transitions after success.
"""

# Implement your manager class here, or remove this module if not needed.
