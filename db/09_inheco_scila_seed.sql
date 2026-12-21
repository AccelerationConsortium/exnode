-- =============================================================================
-- Inheco Scila Incubator ExNode Seed Data
-- ExNodeFactory - Deployment-Specific Configuration
-- =============================================================================
--
-- This file registers the Inheco Scila incubator device in the ExNodeFactory DB.
-- IMPORTANT: This data is deployment-specific and must be customized
-- for each laboratory installation.
--
-- PC linkage: Scila is attached to the **same** ``network_pcs`` row as
-- ``03_centrifuge_seed.sql`` (computer_name ``lab-pc-1``) so ``GET /db/devices``
-- and the UI show it whenever discovery matches that PC. If your host row uses
-- another name, change ``lab-pc-1`` below, and make sure that PC's
-- ``device_ip_addresses`` row holds this machine's LAN IP.
--
-- Update before running:
--   1. Device serial number       (search: TODO: serial)
--   2. Location information       (search: TODO: location)
--   3. Scila IP address           (TODO: scila_ip in configuration JSONB)
--
-- Driver options (registered names — see incubator/drivers/__init__.py):
--   "PLR_inheco" — real Inheco Scila via pylabrobot TCP (requires SCILA_IP env
--                  var or "scila_ip" in configuration JSONB)
--   "mock"       — software simulation (no hardware required; for dev / CI)
--
-- Usage:
--   psql -h localhost -U exnode -d exnode -f db/09_inheco_scila_seed.sql
--
-- Or via docker:
--   docker exec -i exnode_db psql -U exnode -d exnode < db/09_inheco_scila_seed.sql
--
-- On first-time ``docker compose up``, this file runs automatically after
-- ``04_bootstrap_centrifuge_resources.sql``; drawer ``storage_locations`` are seeded by
-- ``10_bootstrap_inheco_resources.sql`` (lexicographic order under db/).
-- =============================================================================

BEGIN;

-- =============================================================================
-- 1. Device Type: Scila (maps to 'PLR_inheco' or 'mock' driver)
-- =============================================================================
-- The device type category is ``incubator`` (matches ExNode URL ``/incubator``).

INSERT INTO device_types (name, category, vendor, model_family, description)
SELECT
    'Scila',
    'incubator',
    'Inheco',
    'Scila Incubator',
    'Inheco Scila automated incubator with 4 independently controlled drawers. '
    'Communicates via TCP (pylabrobot SCILABackend). Supports temperature setpoint '
    'control, drawer open/close, and environmental sensor reads.'
WHERE NOT EXISTS (
    SELECT 1 FROM device_types WHERE name = 'Scila'
);

-- =============================================================================
-- 2. Device Instance: Scila
-- =============================================================================
-- configuration JSONB is read by the service layer at initialize() time.
-- "driver": which backend to load — "PLR_inheco" (real) or "mock" (simulation).
--   PLR_inheco is seeded because it is the real driver: its emergency stop sends the SiLA
--   Abort to the device. Use "mock" to run without hardware.
-- "scila_ip": Scila TCP address; overridden by SCILA_IP env var if set.
--
-- TODO: Update name, serial_number, location, driver, scila_ip.

INSERT INTO devices (
    name,
    device_type_id,
    serial_number,
    location,
    status,
    storage_locations_count,
    connection_interface,
    configuration,
    is_active
)
SELECT
    'scila',
    (SELECT id FROM device_types WHERE name = 'Scila'),
    'SN-SCILA-001',            -- TODO: from the device nameplate
    'TODO: lab location',                    -- TODO: Update to actual location
    'offline',  -- no driver session yet (DB_STATUS_DISCONNECTED)
    4,                         -- 4 drawers
    'TCP',
    '{
        "driver": "PLR_inheco",
        "scila_ip": "192.0.2.35",
        "client_ip": "192.0.2.42",
        "profile": "default",
        "default_timeout_s": 30.0
    }'::jsonb,
    TRUE
WHERE NOT EXISTS (
    SELECT 1 FROM devices WHERE name = 'scila'
);

-- Keep scila_ip in sync when the device row already exists (seed INSERT is skipped).
UPDATE devices
SET configuration = jsonb_set(
    configuration,
    '{scila_ip}',
    to_jsonb('192.0.2.35'::text)
)
WHERE name = 'scila';

-- =============================================================================
-- 3. PC-Device Connection (same PC as the centrifuge seed: ``lab-pc-1``)
-- =============================================================================
-- ``GET /db/devices`` resolves ``pc_id`` from ``device_ip_addresses`` for this
-- host, then returns devices with ``pc_device_connections`` to that ``pc_id``.
-- Scila must use that same ``pc_id`` or it will never appear in the UI.
--
-- Remove any existing rows for ``scila`` (e.g. wrong ``pc_id`` from an older seed),
-- then attach to ``lab-pc-1``.

DELETE FROM pc_device_connections
WHERE device_id = (SELECT id FROM devices WHERE name = 'scila');

INSERT INTO pc_device_connections (
    pc_id,
    device_id,
    connection_type,
    connection_status,
    connection_settings
)
SELECT
    (SELECT id FROM network_pcs WHERE computer_name = 'lab-pc-1' LIMIT 1),
    (SELECT id FROM devices WHERE name = 'scila'),
    'tcp',
    'active',
    '{"port": 4334}'::jsonb
WHERE EXISTS (SELECT 1 FROM network_pcs WHERE computer_name = 'lab-pc-1')
  AND EXISTS (SELECT 1 FROM devices WHERE name = 'scila');

COMMIT;

-- =============================================================================
-- Verification Queries
-- =============================================================================

SELECT '=== Device Types ===' AS section;
SELECT id, name, category, vendor FROM device_types WHERE name = 'Scila';

SELECT '=== Devices ===' AS section;
SELECT d.id, d.name, dt.name AS device_type, d.status, d.configuration
FROM devices d
JOIN device_types dt ON d.device_type_id = dt.id
WHERE d.name = 'scila';

SELECT '=== PC-Device Connections (scila) ===' AS section;
SELECT
    pc.computer_name,
    d.name AS device_name,
    conn.connection_type,
    conn.connection_status
FROM pc_device_connections conn
JOIN network_pcs pc ON conn.pc_id = pc.id
JOIN devices d ON conn.device_id = d.id
WHERE d.name = 'scila';

SELECT '=== Storage Locations ===' AS section;
SELECT location_number, location_name, status
FROM storage_locations
WHERE device_id = (SELECT id FROM devices WHERE name = 'scila')
ORDER BY location_number;
