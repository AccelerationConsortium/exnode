-- =============================================================================
-- Labware types (this node's own catalogue)
-- =============================================================================
--
-- Labware TYPES: what kind of plate, rack or reservoir something is, and its
-- dimensions. The physical plate INSTANCES that carry samples live in
-- ``plates`` (db/21_plates.sql), linked by ``plates.labware_id``.
--
-- If your lab already maintains a labware catalogue in another database, point
-- IMAGE_DATABASE_URL at it and the plate routes read that one instead (see
-- docs/DB_AND_PERSISTENCE.md). ``external_labware_id`` below is how a row here
-- maps onto a row there. Do not then maintain both by hand: two catalogues
-- edited separately drift apart.
--
-- WHAT THIS FILE DELIBERATELY DOES NOT DO: it does not touch
-- ``storage_locations``. A slot records WHICH plate is in it (``plate_id``,
-- ``plate_barcode``, already present); what KIND that plate is belongs to the
-- plate, via ``plates.labware_id``. Copying the type onto the slot would store
-- a derived fact that can then contradict its own source.
--
-- HOW THE FIT CHECK IS INTENDED TO USE THIS (not implemented yet):
--   caller  : plate selected? derive its type from plates.labware_id
--             no plate?       user picks a type
--   ExNode  : resolve type -> height_mm (+ lid_height_mm when stored lidded),
--             compare against the slot height the driver read off the device
--   The catalogue is loaded into memory at connect, so nothing queries the
--   database inside the path that decides whether a plate may move.
--
-- Idempotent: CREATE TABLE IF NOT EXISTS and ON CONFLICT DO NOTHING. Safe to
-- re-run.
--
-- Usage:
--   docker exec -i exnode_db psql -U exnode -d exnode < db/19_labware_types.sql
-- =============================================================================

CREATE TABLE IF NOT EXISTS labware_types (
  id                  SERIAL PRIMARY KEY,

  -- Identity. Keyed on NAME, not on well count: well count does not determine
  -- height. A standard 96-well plate is ~14 mm and a deep-well 96 is ~44 mm,
  -- and both are wells_count = 96. Any rule that routes plates by well count
  -- alone sends a deep-well 96 into the tightest slot -- which is exactly
  -- the failure this table exists to prevent. Well count is a FIELD, never the
  -- identity. If a lab uses both variants they need SEPARATE rows.
  name                VARCHAR(120) NOT NULL UNIQUE,
  category            VARCHAR(32)  NOT NULL DEFAULT 'plate',
  vendor              VARCHAR(120),
  catalogue_number    VARCHAR(120),

  -- ---------------------------------------------------------------------------
  -- STORAGE FIT (what a storage device's fit check consumes)
  -- ---------------------------------------------------------------------------
  -- height_mm is the BARE labware. A lid is added at move time, because whether
  -- a plate is stored lidded is a per-move choice and not a property of the
  -- type -- so it is an operation parameter, not a column here.
  height_mm           NUMERIC(8,3),
  lid_height_mm       NUMERIC(8,3),

  -- Outer footprint, ANSI/SLAS 1: 127.76 x 85.48 mm. A strict standard, and the
  -- reason plates from different vendors interchange in the same carriers --
  -- deep-well plates share it too, differing only in height. Labware that does
  -- NOT conform will not seat in a nest at all, which is a different failure
  -- from being too tall.
  --
  -- !! AXIS CONVENTION, AND IT IS COUNTERINTUITIVE !!
  -- These follow the external catalogue's ``labware`` convention (the table read
  -- through IMAGE_DATABASE_URL) so the two reconcile without translating, and
  -- that catalogue has:
  --     width  = the LONG  side (127.76)   <- documented placeholder "e.g., 127.8"
  --     length = the SHORT side (85.48)    <- documented placeholder "e.g., 85.5"
  -- That is the opposite of how most people read the words. Do NOT "correct" it
  -- here without changing the external catalogue too, or the two silently disagree.
  --
  -- This matters beyond bookkeeping: the gripper closes across one of these
  -- axes. Swapping them would have the jaws close on the wrong dimension.
  -- Confirm against a physical plate before any grip value derived from them is
  -- trusted.
  width_mm            NUMERIC(8,3),
  length_mm           NUMERIC(8,3),

  -- ---------------------------------------------------------------------------
  -- DESCRIPTIVE
  -- ---------------------------------------------------------------------------
  -- Well count and grid. The plate pages show them, and a UI can identify a
  -- plate type by its well count.
  wells_count         INTEGER,
  rows                INTEGER,
  columns             INTEGER,
  well_volume_ul      NUMERIC(10,2),

  -- Maps this row onto the external catalogue's labware.labware_id. NULL until
  -- reconciled, and always NULL on a node with no external catalogue.
  external_labware_id INTEGER,

  notes               TEXT,
  is_active           BOOLEAN DEFAULT TRUE,
  created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

  -- VARCHAR + CHECK rather than a Postgres ENUM: adding a category later is a
  -- constraint swap instead of ALTER TYPE. 'plate' is not the only thing that
  -- will be picked and placed -- tip racks are already anticipated.
  CONSTRAINT valid_labware_category CHECK (
    category IN ('plate', 'tip_rack', 'reservoir', 'lid', 'tube_rack', 'other')
  ),
  -- Dimensions are physical: a negative one is a data-entry error, and it must
  -- fail at write time rather than surface as a plate that "fits" every slot.
  CONSTRAINT labware_dimensions_non_negative CHECK (
    (height_mm     IS NULL OR height_mm     >= 0) AND
    (lid_height_mm IS NULL OR lid_height_mm >= 0) AND
    (width_mm      IS NULL OR width_mm      >= 0) AND
    (length_mm     IS NULL OR length_mm     >= 0)
  ),
  CONSTRAINT unique_catalogue_per_vendor UNIQUE (vendor, catalogue_number),

  -- The grid must agree with the count it is a grid of.
  --
  -- rows/columns are the authoritative statement of geometry -- they express
  -- what a count cannot imply -- so a consumer trusts them over wells_count.
  -- That makes a disagreement dangerous rather than untidy: correcting a row
  -- from 96 to 384 wells and not touching an 8x12 grid leaves a row that reads
  -- as 384 wells and draws 96, and the well references it produces LOOK valid
  -- while addressing different physical wells.
  --
  -- Permissive about absence, strict about contradiction: any of the three may
  -- be NULL (plenty of labware is characterised only by count, or not at all),
  -- but stating all three inconsistently is refused.
  CONSTRAINT labware_grid_matches_well_count CHECK (
    rows IS NULL OR columns IS NULL OR wells_count IS NULL
    OR rows * columns = wells_count
  )
);

CREATE INDEX IF NOT EXISTS idx_labware_types_category
  ON labware_types (category);
CREATE INDEX IF NOT EXISTS idx_labware_types_wells_count
  ON labware_types (wells_count);
CREATE INDEX IF NOT EXISTS idx_labware_types_external
  ON labware_types (external_labware_id) WHERE external_labware_id IS NOT NULL;

-- =============================================================================
-- Seed rows -- HEIGHTS DELIBERATELY LEFT NULL
-- =============================================================================
-- Common plate types, so a dropdown has something to show. Heights that no
-- standard fixes are NOT set, on purpose.
--
-- A height here is ACTED ON: a fit check decides where a plate may go by it, and a
-- wrong value jams or crushes a plate. In the database, a plausible number typed
-- from memory is indistinguishable from a measured one. NULL is visibly missing;
-- 14.0 is invisibly wrong. So no number is entered until somebody measures the
-- plate or reads its datasheet.
--
-- Fill in per deployment, e.g.:
--   UPDATE labware_types
--      SET height_mm = 14.35, width_mm = 85.48, length_mm = 127.76,
--          vendor = 'Corning', catalogue_number = '3596'
--    WHERE name = '96-well';
--
-- Until height_mm is populated the fit check has no opinion, and MUST NOT claim
-- a plate fits: unknown height is not "fits".

-- STANDARD (SLAS) HEIGHTS are a strict standard: 14.35 mm for both 96- and
-- 384-well. Those are safe to ship.
--
-- DEEP-WELL HEIGHTS ARE NOT A SINGLE VALUE. The supplied figures are ranges,
-- and wide ones -- 27.0-44.4 mm for 96, 22.0-44.0 mm for 384, described as
-- highly brand-dependent. A 17 mm spread is wider than a whole standard plate.
--
-- ###########################################################################
-- ## THE DEEP-WELL HEIGHTS BELOW ARE PROVISIONAL TEST VALUES.              ##
-- ## They are the ARITHMETIC MIDPOINT of the supplied range, not a          ##
-- ## measurement of any real plate, and they must be replaced before this   ##
-- ## drives real hardware.                                                  ##
-- ###########################################################################
--
-- The midpoint is chosen only because it makes the check exercisable. It is not
-- the safe reading: a real 44 mm plate routed on the strength of a 35.7 mm
-- assumption will jam. The genuinely safe reading is the range MAXIMUM -- if
-- the tallest variant fits, every variant fits -- but a 44 mm plate fits few
-- storage slots, so a check seeded with it would refuse almost everything.
--
-- Replace each with a row per vendor/catalogue number carrying a MEASURED
-- height. The range stays in notes so nobody mistakes a midpoint for a fact.
--
-- 48/24/12/6-WELL: no heights were supplied, normal or deep, so they stay NULL
-- rather than being guessed. Note also that "deep-well" is chiefly a 96/384
-- concept; whether your lab stocks deep-well 6/12/24/48 plates at all is worth
-- confirming before these rows are used, since an unused row in a dropdown is
-- an invitation to pick the wrong thing.

-- Footprint is the ANSI/SLAS standard for every row, including deep-well:
-- width_mm = 127.76 (long side), length_mm = 85.48 (short side). See the axis
-- note on the column definitions -- this ordering follows the external
-- catalogue, not intuition.

INSERT INTO labware_types (name, category, wells_count, rows, columns, height_mm, width_mm, length_mm, notes)
VALUES
  -- Standard, strict SLAS height
  ('384-well', 'plate', 384, 16, 24, 14.35, 127.76, 85.48,
   'Standard SLAS height 14.35 mm and ANSI/SLAS footprint. Both strict standards.'),
  ('96-well',  'plate',  96,  8, 12, 14.35, 127.76, 85.48,
   'Standard SLAS height 14.35 mm and ANSI/SLAS footprint. Both strict standards.'),

  -- Deep-well: PROVISIONAL height, real footprint
  ('384-well deep', 'plate', 384, 16, 24, 33.00, 127.76, 85.48,
   'Footprint is the real ANSI/SLAS standard. HEIGHT IS A PROVISIONAL TEST '
   'VALUE -- the midpoint of the supplied 22.0-44.0 mm range, which is highly '
   'brand-dependent. A real 44 mm plate routed on this assumption would jam. '
   'Replace with a per-vendor row and a measured height before this drives '
   'hardware.'),
  ('96-well deep',  'plate',  96,  8, 12, 35.70, 127.76, 85.48,
   'Footprint is the real ANSI/SLAS standard. HEIGHT IS A PROVISIONAL TEST '
   'VALUE -- the midpoint of the supplied 27.0-44.4 mm range. A real 44 mm '
   'plate routed on this assumption would jam. Replace with a per-vendor row '
   'and a measured height before this drives hardware.'),

  -- Footprint is standard and safe to set; no heights were supplied.
  ('48-well',      'plate', 48,  6,  8, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied -- set height_mm before enabling fit checks.'),
  ('48-well deep', 'plate', 48,  6,  8, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied. Confirm this variant is actually stocked before use.'),
  ('24-well',      'plate', 24,  4,  6, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied -- set height_mm before enabling fit checks.'),
  ('24-well deep', 'plate', 24,  4,  6, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied. Confirm this variant is actually stocked before use.'),
  ('12-well',      'plate', 12,  3,  4, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied -- set height_mm before enabling fit checks.'),
  ('12-well deep', 'plate', 12,  3,  4, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied. Confirm this variant is actually stocked before use.'),
  ('6-well',       'plate',  6,  2,  3, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied -- set height_mm before enabling fit checks.'),
  ('6-well deep',  'plate',  6,  2,  3, NULL, 127.76, 85.48, 'Footprint standard. Height not supplied. Confirm this variant is actually stocked before use.')
ON CONFLICT (name) DO NOTHING;

-- Backfill onto a database seeded before these values were added. Each guarded
-- on IS NULL so a lab's own measured value is never overwritten.
UPDATE labware_types
SET height_mm = 14.35
WHERE name IN ('96-well', '384-well') AND height_mm IS NULL;

UPDATE labware_types
SET width_mm = 127.76, length_mm = 85.48
WHERE category = 'plate' AND width_mm IS NULL AND length_mm IS NULL;

-- Grid, onto rows seeded before rows/columns were populated. These are the
-- ANSI/SLAS arrangements and follow from the well count, so the backfill is by
-- count rather than by name and picks up a lab's own rows too.
--
-- Why this matters beyond tidiness: a plate map drawn with the wrong geometry
-- produces well references that LOOK valid -- "C7" exists on almost any plate --
-- while addressing a different physical well than the operator clicked. A
-- consumer that has to infer the grid from the count alone cannot express a
-- geometry the count does not imply (a 72-well Terasaki is not an 8x12 scaled
-- down), so stating it here is what makes this table authoritative for it.
-- Guarded on IS NULL: a non-standard row someone entered by hand is left alone.
UPDATE labware_types AS lt
SET rows = g.rows, columns = g.columns
FROM (VALUES
  (  6, 2,  3),
  ( 12, 3,  4),
  ( 24, 4,  6),
  ( 48, 6,  8),
  ( 96, 8, 12),
  (384, 16, 24),
  (1536, 32, 48)
) AS g(wells_count, rows, columns)
WHERE lt.wells_count = g.wells_count
  AND lt.rows IS NULL AND lt.columns IS NULL;

-- The same constraint, onto a database whose table predates it. CREATE TABLE
-- IF NOT EXISTS skipped the definition above entirely for those, so without
-- this the guarantee would only ever reach fresh installs.
--
-- Deliberately does not abort. This file is re-run by operators against live
-- databases, and a hard failure here would take the whole script -- including
-- the backfill above -- down with it over a single bad row. A contradiction
-- that already exists is reported by name so it can be fixed, and the
-- constraint goes on at the next run once it is.
DO $$
DECLARE
  offending TEXT;
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'labware_grid_matches_well_count'
      AND conrelid = 'labware_types'::regclass
  ) THEN
    RETURN;
  END IF;

  SELECT string_agg(format('%s (wells_count=%s, %sx%s)', name, wells_count, rows, columns), '; ')
  INTO offending
  FROM labware_types
  WHERE rows IS NOT NULL AND columns IS NOT NULL AND wells_count IS NOT NULL
    AND rows * columns <> wells_count;

  IF offending IS NOT NULL THEN
    RAISE WARNING 'labware_grid_matches_well_count NOT added -- these rows contradict themselves: %', offending;
    RAISE WARNING 'Fix rows/columns or wells_count on each, then re-run this file.';
    RETURN;
  END IF;

  ALTER TABLE labware_types ADD CONSTRAINT labware_grid_matches_well_count CHECK (
    rows IS NULL OR columns IS NULL OR wells_count IS NULL
    OR rows * columns = wells_count
  );
END $$;

-- =============================================================================
-- Still not here, and why
-- =============================================================================
-- SLOT HEIGHT: a storage device's driver should read it off the device on
-- connect where the device reports it. A table would let it drift from the
-- machine.
--
-- CLEARANCE MARGIN: a deployment fact, so devices.configuration on the storage
-- device's row (e.g. "slot_clearance_mm": 2.0) -- same rule that puts a serial
-- port there.
--
-- So a fit check draws on three sources, each where it belongs:
--   labware height (this catalogue)
--   + slot height (the hardware)
--   + clearance (the deployment)

-- =============================================================================
-- Verification
-- =============================================================================

SELECT '=== labware types ===' AS section;
SELECT id, name, category, wells_count, height_mm, external_labware_id
FROM labware_types
ORDER BY wells_count DESC NULLS LAST;

SELECT '=== grid consistency constraint ===' AS section;
SELECT CASE WHEN EXISTS (
         SELECT 1 FROM pg_constraint
         WHERE conname = 'labware_grid_matches_well_count'
           AND conrelid = 'labware_types'::regclass)
       THEN 'present'
       ELSE 'NOT PRESENT -- see the warnings above for the rows blocking it'
       END AS labware_grid_constraint;

SELECT '=== rows still needing a height before fit checks can run ===' AS section;
SELECT count(*) AS missing_height
FROM labware_types
WHERE is_active AND height_mm IS NULL;

SELECT '=== storage_locations is deliberately UNCHANGED by this file ===' AS section;
SELECT count(*) AS labware_columns_added_to_storage_locations
FROM information_schema.columns
WHERE table_name = 'storage_locations'
  AND column_name LIKE 'labware%';
