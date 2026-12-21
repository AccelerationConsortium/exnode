-- =============================================================================
-- Bootstrap centrifuge storage locations (resources)
-- =============================================================================
-- Matches CentrifugeResourceManager._DEFAULT_RESOURCES and 03_centrifuge_seed.sql §6:
--   location 0 = Transfer-Station, 1 = plate_1, 2 = plate_2
--
-- Idempotent: ON CONFLICT DO NOTHING per (device_id, location_number).
--
-- Usage:
--   docker exec -i exnode_db psql -U exnode -d exnode < db/04_bootstrap_centrifuge_resources.sql
-- =============================================================================

INSERT INTO storage_locations (device_id, location_number, location_name, status)
SELECT
    d.id,
    v.loc_num,
    v.loc_name,
    'available'
FROM devices d
JOIN device_types dt ON d.device_type_id = dt.id
CROSS JOIN (VALUES
    (0, 'Transfer-Station'),
    (1, 'plate_1'),
    (2, 'plate_2')
) AS v(loc_num, loc_name)
WHERE dt.name = 'MyCentrifuge'
  AND COALESCE(d.is_active, TRUE)
ON CONFLICT (device_id, location_number) DO NOTHING;

-- Keep device metadata in sync with row count (optional)
UPDATE devices d
SET storage_locations_count = sub.cnt
FROM (
    SELECT device_id, COUNT(*)::int AS cnt
    FROM storage_locations
    GROUP BY device_id
) sub
WHERE d.id = sub.device_id
  AND d.id IN (
      SELECT d2.id FROM devices d2
      JOIN device_types dt2 ON d2.device_type_id = dt2.id
      WHERE dt2.name = 'MyCentrifuge'
  );
