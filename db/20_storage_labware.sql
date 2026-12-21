-- =============================================================================
-- Labware recorded against the slot it occupies
-- =============================================================================
-- db/19_labware_types.sql gives heights a name; the fit check on a store reads
-- them. But a labware type supplied per-move and then forgotten leaves a later
-- move of the same plate nothing to check against, so it can send a plate into
-- a slot that cannot take it.
--
-- Recording the type on the slot makes the check a lookup instead of a
-- parameter: a move knows what it is carrying because the store said so.
--
-- Both columns are nullable / default false, so every existing row keeps
-- working. A slot with no recorded type is UNKNOWN, never "fits" -- the same
-- stance the height lookup already takes.
--
-- USAGE:
--   psql -h localhost -U exnode -d exnode -f db/20_storage_labware.sql
-- =============================================================================

BEGIN;

ALTER TABLE storage_locations
  ADD COLUMN IF NOT EXISTS labware_type VARCHAR(120);

ALTER TABLE storage_locations
  ADD COLUMN IF NOT EXISTS stored_with_lid BOOLEAN NOT NULL DEFAULT FALSE;

COMMENT ON COLUMN storage_locations.labware_type IS
  'Name of the labware_types row for the labware in this slot; NULL = unknown, never "fits"';
COMMENT ON COLUMN storage_locations.stored_with_lid IS
  'Whether the labware in this slot was stored with its lid on (adds lid_height_mm to the fit)';

COMMIT;

-- Verification
SELECT column_name, data_type, column_default, is_nullable
FROM information_schema.columns
WHERE table_name = 'storage_locations'
  AND column_name IN ('labware_type', 'stored_with_lid')
ORDER BY column_name;
