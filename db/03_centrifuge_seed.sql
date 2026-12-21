-- =============================================================================
-- Example centrifuge ExNode Seed Data
-- ExNodeFactory - Deployment-Specific Configuration
-- =============================================================================
--
-- This file registers one example centrifuge, driven by the mock driver, so a
-- fresh install has a device to discover and connect. Copy it as the starting
-- point for your own device's seed.
-- IMPORTANT: This data is deployment-specific and must be customized
-- for each laboratory installation.
--
-- Update the following before running:
--   1. Network PC computer name
--   2. PC IP address (REQUIRED for auto-discovery)
--   3. Device serial number
--   4. Location information
--   5. Driver name (once you register a real driver) and profile
--
-- Usage:
--   psql -h localhost -U exnode -d exnode -f db/03_centrifuge_seed.sql
--
-- Or via docker:
--   docker exec -i exnode_db psql -U exnode -d exnode < db/03_centrifuge_seed.sql
-- =============================================================================

-- Begin transaction for atomic insert
BEGIN;

-- =============================================================================
-- 1. Device Type
-- =============================================================================
-- The device type describes the model. It does not choose the driver: that is
-- devices.configuration.driver (section 4).

INSERT INTO device_types (name, category, vendor, model_family, description)
SELECT 
    'MyCentrifuge',             -- TODO: your model's name
    'centrifuge',               -- Category (matches the centrifuge ExNode Type)
    'Example Vendor',           -- TODO: vendor
    'Example Plate Centrifuge', -- TODO: model family
    'Microplate centrifuge with an integrated plate loader. 2 bucket positions, '
    'variable speed (0-100%), and configurable acceleration/deceleration.'
WHERE NOT EXISTS (
    SELECT 1 FROM device_types WHERE name = 'MyCentrifuge'
);

-- =============================================================================
-- 2. Network PC: the host running the ExNode API
-- =============================================================================
-- TODO: Update computer_name and os_type for your deployment

INSERT INTO network_pcs (computer_name, location, os_type, is_active)
SELECT
    'lab-pc-1',                      -- TODO: Update to actual computer name
    'TODO: lab location',             -- TODO: Update to actual location
    'Linux',
    TRUE
WHERE NOT EXISTS (
    SELECT 1 FROM network_pcs WHERE computer_name = 'lab-pc-1'
);

-- =============================================================================
-- 3. PC IP Address (REQUIRED for auto-discovery)
-- =============================================================================
-- The API discovers which PC it's running on by matching local IP addresses
-- against this table. Without this entry, device discovery will fail.
--
-- TODO: Update ip_address to the actual LAN IP of the host running the API
-- (must match one of the addresses returned by discovery or /db/devices and /db/nodes stay empty)

INSERT INTO device_ip_addresses (device_type, device_id, ip_address, network_type, is_primary)
SELECT
    'pc',                        -- Marks this as a PC entry
    (SELECT id FROM network_pcs WHERE computer_name = 'lab-pc-1'),
    -- RFC 5737 TEST-NET-1 placeholder: reserved for documentation and never
    -- assigned, so an unedited seed cannot silently match a different machine
    -- and resolve the wrong device_id (discovery fails quietly when it does).
    '192.0.2.100'::inet,         -- TODO: this host's LAN IP
    'lan',
    TRUE
WHERE NOT EXISTS (
    SELECT 1 FROM device_ip_addresses 
    WHERE device_type = 'pc' 
    AND device_id = (SELECT id FROM network_pcs WHERE computer_name = 'lab-pc-1')
);

-- =============================================================================
-- 4. Device Instance
-- =============================================================================
-- This defines a specific centrifuge.
-- The configuration JSONB can contain driver-specific settings.
--
--   "driver" : which registered driver drives this device. 'mock' (simulation)
--              is the only one this repo ships; register your own and name it
--              here. REQUIRED.
--              The device row is the only place the driver is named; there is no
--              longer any device_type -> driver table to fall back on, so a row
--              that omits this resolves to 'mock'. That is not a harmless default:
--              a mock accepts every command and touches no hardware, so the node
--              connects, reports READY and completes operations while the
--              centrifuge never spins. Must match a register_driver() name.
--
-- TODO: Update name, serial_number, location, and configuration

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
    'centrifuge-1',              -- Device identifier
    (SELECT id FROM device_types WHERE name = 'MyCentrifuge'),
    'SN-CENTRIFUGE-001',         -- TODO: Update to actual serial number
    'TODO: lab location',                      -- TODO: Update to actual location
    'offline',               -- no driver session yet (DB_STATUS_DISCONNECTED)
    3,                           -- Transfer-Station + plate_1 + plate_2
    'Ethernet',                  -- TODO: how the host reaches the device
    '{
        "driver": "mock",
        "profile": "default",
        "default_timeout_s": 30.0,
        "default_velocity_percent": 50,
        "default_gripper_offset": 8.0,
        "default_plate_height": 15.0
    }'::jsonb,
    TRUE
WHERE NOT EXISTS (
    SELECT 1 FROM devices WHERE name = 'centrifuge-1'
);

-- =============================================================================
-- 5. PC-Device Connection
-- =============================================================================
-- Links the PC to the device. The connection_status must be 'active'
-- for the device to appear in /db/devices results.
--
-- connection_settings JSONB can contain connection-specific config.

INSERT INTO pc_device_connections (
    pc_id, 
    device_id, 
    connection_type, 
    connection_status,
    connection_settings
)
SELECT
    (SELECT id FROM network_pcs WHERE computer_name = 'lab-pc-1'),
    (SELECT id FROM devices WHERE name = 'centrifuge-1'),
    'Ethernet',                  -- TODO: connection type
    'active',                    -- Must be 'active' for discovery
    '{
        "profile": "default"
    }'::jsonb
WHERE NOT EXISTS (
    SELECT 1 FROM pc_device_connections 
    WHERE pc_id = (SELECT id FROM network_pcs WHERE computer_name = 'lab-pc-1')
    AND device_id = (SELECT id FROM devices WHERE name = 'centrifuge-1')
);

-- =============================================================================
-- 6. Storage Locations (transfer station + 2 bucket positions)
-- =============================================================================
-- The resource manager uses these rows to track plate occupancy.
-- All start as 'available' — status is updated at runtime by the service.

INSERT INTO storage_locations (device_id, location_number, location_name, status)
SELECT
    (SELECT id FROM devices WHERE name = 'centrifuge-1'),
    0,
    'Transfer-Station',
    'available'
WHERE NOT EXISTS (
    SELECT 1 FROM storage_locations
    WHERE device_id = (SELECT id FROM devices WHERE name = 'centrifuge-1')
    AND location_number = 0
);

INSERT INTO storage_locations (device_id, location_number, location_name, status)
SELECT
    (SELECT id FROM devices WHERE name = 'centrifuge-1'),
    1,
    'plate_1',
    'available'
WHERE NOT EXISTS (
    SELECT 1 FROM storage_locations
    WHERE device_id = (SELECT id FROM devices WHERE name = 'centrifuge-1')
    AND location_number = 1
);

INSERT INTO storage_locations (device_id, location_number, location_name, status)
SELECT
    (SELECT id FROM devices WHERE name = 'centrifuge-1'),
    2,
    'plate_2',
    'available'
WHERE NOT EXISTS (
    SELECT 1 FROM storage_locations
    WHERE device_id = (SELECT id FROM devices WHERE name = 'centrifuge-1')
    AND location_number = 2
);

-- Commit transaction
COMMIT;

-- =============================================================================
-- Verification Queries
-- =============================================================================
-- Run these to verify the seed data was inserted correctly.

SELECT '=== Device Types ===' AS section;
SELECT id, name, category, vendor FROM device_types WHERE name = 'MyCentrifuge';

SELECT '=== Network PCs ===' AS section;
SELECT id, computer_name, location, is_active FROM network_pcs WHERE computer_name = 'lab-pc-1';

SELECT '=== PC IP Addresses ===' AS section;
SELECT device_type, device_id, ip_address, is_primary 
FROM device_ip_addresses 
WHERE device_type = 'pc';

SELECT '=== Devices ===' AS section;
SELECT d.id, d.name, dt.name as device_type, d.status, d.configuration
FROM devices d
JOIN device_types dt ON d.device_type_id = dt.id
WHERE d.name = 'centrifuge-1';

SELECT '=== PC-Device Connections ===' AS section;
SELECT
    pc.computer_name,
    d.name as device_name,
    conn.connection_type,
    conn.connection_status
FROM pc_device_connections conn
JOIN network_pcs pc ON conn.pc_id = pc.id
JOIN devices d ON conn.device_id = d.id
WHERE d.name = 'centrifuge-1';

SELECT '=== Storage Locations ===' AS section;
SELECT location_number, location_name, status, plate_id, plate_barcode
FROM storage_locations
WHERE device_id = (SELECT id FROM devices WHERE name = 'centrifuge-1')
ORDER BY location_number;
