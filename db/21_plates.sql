-- =============================================================================
-- Plate registry
-- ExNodeFactory - Shared, device-agnostic
-- =============================================================================
--
-- The plates the lab is currently working with. A row is a PHYSICAL plate, not
-- a plate type: "the GFP timecourse plate from Tuesday", carrying a barcode if
-- it has one and a pointer to what KIND of labware it is.
--
-- This is the table db/19_labware_types.sql already assumed. Its header
-- describes the intended flow in exactly these terms:
--
--     caller  : plate selected? derive its type from plates.labware_id
--               no plate?       user picks a type
--
-- and explains why the type is NOT copied onto storage_locations: what kind a
-- plate is belongs to the plate, and duplicating it onto the slot stores a
-- derived fact that can then contradict its own source. So the slot keeps
-- ``plate_id``, which has been in the schema from the beginning as "External
-- reference to plate/sample" -- this table is what it finally references.
--
-- WHAT THIS IS NOT
-- ----------------
-- Not a replacement for a lab's own plate or experiment system, if it has one.
-- This table exists so an ExNode can name the plate it is acting on WITHOUT
-- that integration -- an ExNode host may have no route to such a system at all,
-- and a device that cannot say which plate it handled produces data that cannot
-- be traced afterwards.
--
-- ``external_plate_id`` is the join for later, following the precedent
-- ``labware_types.external_labware_id`` already sets. Populating it is how a
-- plate here becomes the same plate there; nothing reads it yet.
--
-- Keep ``name`` unique and ``barcode`` at 100 characters if you plan to move
-- these rows into another system: a column laxer than the destination's
-- accepts rows the migration then rejects one at a time.
--
-- Usage:
--   psql -h localhost -U exnode -d exnode -f db/21_plates.sql
--   docker exec -i exnode_db psql -U exnode -d exnode < db/21_plates.sql
--
-- Safe to re-run: CREATE TABLE IF NOT EXISTS, and no seed rows. Deliberately
-- no seed rows -- a plate is a physical object someone is holding, and inviting
-- a deployment to start from four invented ones would put plate ids in task
-- history that never corresponded to anything.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS plates (
  id                SERIAL PRIMARY KEY,

  -- What an operator calls it. Required, because a plate nobody can identify
  -- in a dropdown is not usable as a selection.
  --
  -- UNIQUE, so that two plates cannot share a name in a selection list.
  name              VARCHAR(255) NOT NULL UNIQUE,

  -- The barcode, when the plate carries one. Nullable: plenty do not, and
  -- forcing a value would produce invented ones. Unique WHERE NOT NULL, via the
  -- partial index below -- a plain UNIQUE would allow only one unlabelled plate.
  barcode           VARCHAR(100),

  -- What KIND of labware this is. The single source for well count and grid,
  -- and (via labware_types.height_mm) for a storage device's fit check.
  -- ON DELETE SET NULL rather than CASCADE: retiring a labware type must not
  -- delete the plates that were made with it, and the history that references
  -- them.
  labware_id        INTEGER REFERENCES labware_types(id) ON DELETE SET NULL,

  -- The same plate's id in an external plate system, if you link one. Nothing
  -- reads it yet; it is here so the join does not require a migration later.
  external_plate_id INTEGER,

  notes             TEXT,

  -- Retired plates stay for the task history that references them, and drop out
  -- of selection lists.
  is_active         BOOLEAN NOT NULL DEFAULT TRUE,

  created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Unique barcodes, but any number of unlabelled plates.
CREATE UNIQUE INDEX IF NOT EXISTS plates_barcode_unique
  ON plates (barcode) WHERE barcode IS NOT NULL;

-- Selection lists are "active plates, newest first".
CREATE INDEX IF NOT EXISTS plates_active_idx ON plates (is_active, created_at DESC);

COMMIT;

-- =============================================================================
-- Verification
-- =============================================================================

SELECT '=== plates ===' AS section;
SELECT count(*) AS plate_rows FROM plates;

SELECT '=== plates joined to their labware (what a selector shows) ===' AS section;
SELECT p.id, p.name, p.barcode, lt.name AS labware, lt.wells_count, lt.rows, lt.columns
FROM plates p
LEFT JOIN labware_types lt ON lt.id = p.labware_id
WHERE p.is_active
ORDER BY p.created_at DESC
LIMIT 20;
