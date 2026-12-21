-- =============================================================================
-- Bootstrap Inheco Scila incubator drawer resources (storage_locations)
-- =============================================================================
-- Run after ``09_inheco_scila_seed.sql`` so Scila ``devices`` rows exist.
-- Matches ``IncubatorResourceManager`` / incubator constants (drawer_1 .. drawer_4).
--
-- Idempotent: ON CONFLICT (device_id, location_number) DO NOTHING — never
-- touches an existing row (matches db/04 and the resource-manager seed).
--
-- Usage:
--   docker exec -i exnode_db psql -U exnode -d exnode < db/10_bootstrap_inheco_resources.sql
--
-- On first-time ``docker compose up``, this runs automatically after
-- ``09_inheco_scila_seed.sql`` (lexicographic order under db/).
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
    (1, 'drawer_1'),
    (2, 'drawer_2'),
    (3, 'drawer_3'),
    (4, 'drawer_4')
) AS v(loc_num, loc_name)
WHERE dt.name = 'Scila'
  AND COALESCE(d.is_active, TRUE)
ON CONFLICT (device_id, location_number) DO NOTHING;
