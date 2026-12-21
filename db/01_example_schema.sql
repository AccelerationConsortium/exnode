-- ExNodeFactory - Example Minimal Schema
-- Version: 2.0
-- =============================================================================
-- EXAMPLE: Minimal physical schema for ExNodeFactory deployments.
--
-- This schema is UNIVERSAL - it works for any laboratory configuration.
-- Seed data (devices, IPs, connections) is DEPLOYMENT-SPECIFIC and not included.
--
-- Usage:
--   1. Apply this schema:           \i 01_example_schema.sql
--   2. Apply ontology layer:        \i 02_example_ontology.sql
--   3. Create YOUR OWN seed file for your laboratory devices
--
-- Database Capabilities (per DB_ADAPTER_RULES.md):
--   DBC-1: Device Registry (devices, device_types)
--   DBC-2: Device Grouping / Execution Node Derivation (pc_device_connections)
--   DBC-3: Execution History (tasks)
--   DBC-4: Resource and Storage (storage_locations)
--   DBC-5: Sensor Observability (device configuration, external references)
--   DBC-6: Runtime Configuration Mutability (JSONB configuration fields)
--   DBC-7: Ontology / Semantic Mapping (via 02_example_ontology.sql)
--
-- See docs/DB_AND_PERSISTENCE.md for seeding guidelines.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Core device tables (DBC-1: Device Registry)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS device_types (
  id               SERIAL PRIMARY KEY,
  name             VARCHAR(100) NOT NULL UNIQUE,
  category         VARCHAR(50) NOT NULL,  -- 'centrifuge', 'incubator', 'imaging', 'sensor', 'storage', 'peripheral', 'network'
  description      TEXT,
  vendor           VARCHAR(255),
  model_family     VARCHAR(255),
  catalogue_number VARCHAR(100),
  website_url      TEXT,
  support_email    VARCHAR(255),
  support_phone    VARCHAR(100),
  warranty_months  INTEGER,
  number_of_axis   INTEGER,
  created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS devices (
  id                      SERIAL PRIMARY KEY,
  name                    VARCHAR(255) NOT NULL UNIQUE,
  device_type_id          INTEGER REFERENCES device_types(id) ON DELETE RESTRICT,
  serial_number           VARCHAR(255),
  location                VARCHAR(255),
  api_port                INTEGER,
  status                  VARCHAR(50) DEFAULT 'ready'
                            CONSTRAINT valid_device_status CHECK (
                              status IN ('ready', 'idle', 'operational', 'disconnected', 'error', 'maintenance', 'offline')
                            ),
  storage_locations_count INTEGER DEFAULT 0,
  warranty_start_date     DATE,
  connection_interface    VARCHAR(50),  -- 'USB', 'Ethernet', 'Serial', 'GPIO', 'WiFi', 'Bluetooth'
  connection_port         VARCHAR(100),
  configuration           JSONB,  -- Device-specific configuration (DBC-6)
  is_active               BOOLEAN DEFAULT TRUE,
  created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- -----------------------------------------------------------------------------
-- Network configuration tables (DBC-2: Device Grouping)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS network_pcs (
  id            SERIAL PRIMARY KEY,
  computer_name VARCHAR(255) UNIQUE,
  server_name   VARCHAR(255),
  location      VARCHAR(255),
  os_type       VARCHAR(100),
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS device_ip_addresses (
  id           SERIAL PRIMARY KEY,
  device_type  VARCHAR(20),  -- 'device', 'pc', 'network_device' or NULL
  device_id    INTEGER,
  ip_address   INET NOT NULL,
  mac_address  MACADDR,
  hostname     VARCHAR(255),
  network_type VARCHAR(20) NOT NULL,  -- 'local', 'lan', 'tailscale', 'thunderbolt'
  is_primary   BOOLEAN DEFAULT FALSE,
  dhcp_lease_id INTEGER,
  ip_source    VARCHAR(20) DEFAULT 'manual',  -- 'static', 'dhcp', 'manual'
  created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(device_type, device_id, ip_address)
);

CREATE TABLE IF NOT EXISTS pc_device_connections (
  id                  SERIAL PRIMARY KEY,
  pc_id               INTEGER REFERENCES network_pcs(id) ON DELETE CASCADE,
  device_id           INTEGER REFERENCES devices(id) ON DELETE CASCADE,
  connection_type     VARCHAR(100) NOT NULL,
  connection_status   VARCHAR(50) DEFAULT 'active',
  connection_settings JSONB,
  created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT chk_device_id_required CHECK (device_id IS NOT NULL)
);

-- -----------------------------------------------------------------------------
-- Storage (DBC-4: Resource and Storage)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS storage_locations (
  id              SERIAL PRIMARY KEY,
  device_id       INTEGER REFERENCES devices(id) ON DELETE CASCADE,
  location_number INTEGER NOT NULL,
  location_name   VARCHAR(255),
  capacity        INTEGER DEFAULT 1,
  status          VARCHAR(50) DEFAULT 'available',
  plate_id        INTEGER,  -- External reference to plate/sample
  plate_barcode   VARCHAR(255),  -- Barcode identifier for the plate
  reserved_plate_id INTEGER,  -- Plate this location is reserved for (e.g. incubator drawer dedication); NULL = not reserved
  created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(device_id, location_number)
);

-- -----------------------------------------------------------------------------
-- Tasks table (DBC-3: Execution History) - Workflow-engine agnostic
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tasks (
  id                    SERIAL PRIMARY KEY,
  name                  VARCHAR(255) NOT NULL,
  type                  VARCHAR(50) NOT NULL,  --  'manual_command', 'movement', 'transfer'
  status                VARCHAR(50) NOT NULL DEFAULT 'pending',  -- 'pending', 'running', 'completed', 'failed', 'cancelled'
  source                VARCHAR(50) NOT NULL,  -- 'manual', 'api', 'scheduled', 'external_orchestrator'
  external_run_id       VARCHAR(255),  -- Reference to external orchestrator (e.g. Prefect flow_run_id)
  external_deployment_id VARCHAR(255),
  started_at            TIMESTAMP,
  completed_at          TIMESTAMP,
  duration_ms           INTEGER,
  parameters            JSONB,
  result                JSONB,
  error_message         TEXT,
  device_id             INTEGER REFERENCES devices(id) ON DELETE SET NULL,
  created_by            VARCHAR(255),
  created_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT valid_task_type CHECK (type IN ('manual_command', 'movement', 'transfer')),
  CONSTRAINT valid_task_status CHECK (status IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
  CONSTRAINT valid_task_source CHECK (source IN ('manual', 'api', 'scheduled', 'external_orchestrator'))
);

-- -----------------------------------------------------------------------------
-- Device logs with task linkage
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS device_logs (
  id            SERIAL PRIMARY KEY,
  device_id     INTEGER REFERENCES devices(id) ON DELETE CASCADE,
  network_pc_id INTEGER REFERENCES network_pcs(id) ON DELETE SET NULL,
  task_id       INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
  level         VARCHAR(20) NOT NULL,  -- 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'
  message       TEXT NOT NULL,
  source        VARCHAR(255),
  timestamp     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- =============================================================================
-- INDEXES
-- =============================================================================

-- Device indexes
CREATE INDEX IF NOT EXISTS idx_devices_type_id ON devices(device_type_id);
CREATE INDEX IF NOT EXISTS idx_devices_status ON devices(status);
CREATE INDEX IF NOT EXISTS idx_devices_is_active ON devices(is_active);

-- Network indexes
CREATE INDEX IF NOT EXISTS idx_device_ip_addresses_device_type_id ON device_ip_addresses(device_type, device_id);
CREATE INDEX IF NOT EXISTS idx_device_ip_addresses_ip_address ON device_ip_addresses(ip_address);
CREATE INDEX IF NOT EXISTS idx_pc_device_connections_pc_id ON pc_device_connections(pc_id);
CREATE INDEX IF NOT EXISTS idx_pc_device_connections_device_id ON pc_device_connections(device_id);

-- =============================================================================
-- TRIGGERS
-- =============================================================================

-- Function to update updated_at timestamp
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Apply triggers (re-runnable on live DB: drop if present then create)
DROP TRIGGER IF EXISTS update_devices_updated_at ON devices;
CREATE TRIGGER update_devices_updated_at
    BEFORE UPDATE ON devices
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS update_tasks_updated_at ON tasks;
CREATE TRIGGER update_tasks_updated_at
    BEFORE UPDATE ON tasks
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS update_device_ip_addresses_updated_at ON device_ip_addresses;
CREATE TRIGGER update_device_ip_addresses_updated_at
    BEFORE UPDATE ON device_ip_addresses
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- =============================================================================
-- VIEWS (DBC-7: Ontology / Semantic Mapping)
-- =============================================================================

-- Device overview with type information
CREATE OR REPLACE VIEW device_overview AS
SELECT 
    d.id,
    d.name AS device_name,
    dt.name AS device_type,
    dt.category,
    dt.vendor,
    d.location,
    d.api_port,
    d.status,
    d.is_active,
    d.storage_locations_count,
    dt.number_of_axis
FROM devices d
JOIN device_types dt ON d.device_type_id = dt.id;

-- PC to device connections overview
CREATE OR REPLACE VIEW pc_device_overview AS
SELECT 
    np.computer_name,
    np.server_name,
    d.name AS device_name,
    dt.name AS device_type,
    pdc.connection_type,
    pdc.connection_status
FROM pc_device_connections pdc
JOIN network_pcs np ON pdc.pc_id = np.id
JOIN devices d ON pdc.device_id = d.id
JOIN device_types dt ON d.device_type_id = dt.id;

-- =============================================================================
-- COMMENTS
-- =============================================================================

COMMENT ON TABLE device_types IS 'Device type definitions with vendor metadata (DBC-1)';
COMMENT ON TABLE devices IS 'Physical device registry with configuration (DBC-1, DBC-6)';
COMMENT ON TABLE network_pcs IS 'Host/PC registry for device grouping (DBC-2)';
COMMENT ON TABLE pc_device_connections IS 'Device-to-PC connections for Execution Node derivation (DBC-2)';
COMMENT ON TABLE tasks IS 'Workflow-agnostic execution history (DBC-3). Supports external orchestrators via external_run_id.';
COMMENT ON TABLE storage_locations IS 'Resource storage locations (DBC-4)';
COMMENT ON TABLE device_logs IS 'Device logs with task and PC linkage for traceability';
COMMENT ON TABLE device_ip_addresses IS 'Network configuration for all device types (DBC-6)';
