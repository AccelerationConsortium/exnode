-- ExNodeFactory - Example Ontology Migration Layer
-- =============================================================================
-- EXAMPLE: Ontology layer for 01_example_schema.sql
--
-- This file demonstrates how to create semantic mappings from a physical schema
-- to ExNodeFactory concepts. It implements DBC-7 (Ontology / Semantic Mapping).
--
-- Depends on: 01_example_schema.sql (must be applied first)
--
-- For your own database:
--   1. Copy this file
--   2. Modify view definitions to reference your table/column names
--   3. Apply after your physical schema
--
-- Per DB_ADAPTER_RULES.md:
--   "Physical schemas SHOULD be treated as immutable infrastructure.
--    Semantic meaning SHOULD be introduced via ontology views or adapters."
--
-- =============================================================================

-- =============================================================================
-- ONTOLOGY CONFIGURATION TABLE
-- Allows runtime customization of terminology without code changes
-- =============================================================================

CREATE TABLE IF NOT EXISTS ontology_config (
    id SERIAL PRIMARY KEY,
    concept VARCHAR(100) NOT NULL UNIQUE,  -- ExNodeFactory concept name
    user_term VARCHAR(100) NOT NULL,       -- User's preferred terminology
    description TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Default terminology mapping (customize per deployment)
INSERT INTO ontology_config (concept, user_term, description) VALUES
    ('execution_node', 'execution_node', 'Minimal autonomous control unit'),
    ('device', 'device', 'Physical laboratory instrument'),
    ('resource', 'plate', 'Trackable laboratory resource'),
    ('storage_location', 'slot', 'Physical storage position'),
    ('unit_operation', 'task', 'Atomic execution unit'),
    ('host', 'pc', 'Compute node running execution nodes')
ON CONFLICT (concept) DO NOTHING;

-- =============================================================================
-- DBC-1: DEVICE REGISTRY VIEWS
-- Maps: devices, device_types → ExNodeFactory device concepts
-- =============================================================================

-- Canonical device view for DBAdapter.get_devices_for_node()
CREATE OR REPLACE VIEW exnode_devices AS
SELECT 
    d.id AS device_id,
    d.name AS device_name,
    dt.name AS device_type,
    dt.category AS device_category,
    d.serial_number,
    d.location,
    d.api_port,
    d.status,
    d.is_active,
    d.configuration,  -- JSONB for runtime config (DBC-6)
    d.connection_interface,
    d.connection_port
FROM devices d
JOIN device_types dt ON d.device_type_id = dt.id
WHERE d.is_active = TRUE;

-- Device connection metadata for adapter initialization
CREATE OR REPLACE VIEW exnode_device_connections AS
SELECT 
    d.id AS device_id,
    d.name AS device_name,
    dip.ip_address,
    dip.hostname,
    d.api_port,
    d.connection_interface,
    d.connection_port,
    d.configuration
FROM devices d
LEFT JOIN device_ip_addresses dip ON dip.device_id = d.id 
    AND dip.device_type = 'device' 
    AND dip.is_primary = TRUE
WHERE d.is_active = TRUE;

-- =============================================================================
-- DBC-2: EXECUTION NODE DERIVATION VIEWS
-- Maps: network_pcs, pc_device_connections → Execution Node Instances
-- =============================================================================

-- Execution Node Instances derived from host-device groupings
-- Used by DBAdapter.get_node_instances(host_id)
CREATE OR REPLACE VIEW exnode_instances AS
SELECT 
    np.id AS host_id,
    np.computer_name AS host_name,
    np.server_name,
    -- Node instance ID derived from host + device group
    md5(np.computer_name || '_' || string_agg(d.name, ',' ORDER BY d.name)) AS node_instance_id,
    -- Node type inferred from device categories
    CASE
        WHEN bool_or(dt.category = 'centrifuge') THEN 'centrifuge_node'
        WHEN bool_or(dt.category = 'imaging') THEN 'imaging_node'
        WHEN bool_or(dt.category = 'incubator') THEN 'incubation_node'
        ELSE 'generic_node'
    END AS node_type,
    array_agg(d.id ORDER BY d.name) AS device_ids,
    array_agg(d.name ORDER BY d.name) AS device_names,
    COUNT(d.id) AS device_count,
    np.is_active AS is_enabled
FROM network_pcs np
JOIN pc_device_connections pdc ON pdc.pc_id = np.id
JOIN devices d ON d.id = pdc.device_id
JOIN device_types dt ON dt.id = d.device_type_id
WHERE pdc.connection_status = 'active'
GROUP BY np.id, np.computer_name, np.server_name, np.is_active;

-- Devices per Execution Node Instance
-- Used by DBAdapter.get_devices_for_node(node_instance_id)
-- Join exnode_instances so node_instance_id matches the grouped hash (no window+agg mix; PG rejects that).
CREATE OR REPLACE VIEW exnode_instance_devices AS
SELECT
    ei.node_instance_id,
    d.id AS device_id,
    d.name AS device_name,
    dt.name AS device_type,
    dt.category AS device_role,
    d.configuration,
    pdc.connection_type,
    pdc.connection_settings
FROM exnode_instances ei
JOIN pc_device_connections pdc
    ON pdc.pc_id = ei.host_id
    AND pdc.connection_status = 'active'
JOIN devices d ON d.id = pdc.device_id
JOIN device_types dt ON dt.id = d.device_type_id;

-- Node instance configuration for DBAdapter.get_node_instance_config()
CREATE OR REPLACE VIEW exnode_instance_config AS
SELECT 
    ei.node_instance_id,
    ei.node_type,
    ei.host_name,
    ei.device_count,
    ei.is_enabled,
    jsonb_build_object(
        'host_id', ei.host_id,
        'host_name', ei.host_name,
        'node_type', ei.node_type,
        'device_ids', ei.device_ids,
        'device_names', ei.device_names
    ) AS config
FROM exnode_instances ei;

-- =============================================================================
-- DBC-3: EXECUTION HISTORY VIEWS
-- Maps: tasks → Unit Operations, Execution Events
-- =============================================================================

-- Execution events for DBAdapter.record_execution_event()
CREATE OR REPLACE VIEW exnode_execution_history AS
SELECT 
    t.id AS event_id,
    t.name AS operation_name,
    t.type AS operation_type,
    t.status AS execution_status,
    t.source AS trigger_source,
    t.external_run_id AS orchestrator_run_id,
    t.device_id,
    d.name AS device_name,
    t.parameters AS input_params,
    t.result AS output_result,
    t.error_message,
    t.started_at,
    t.completed_at,
    t.duration_ms,
    t.created_by,
    t.created_at
FROM tasks t
LEFT JOIN devices d ON d.id = t.device_id
ORDER BY t.created_at DESC;

-- Active/running operations
CREATE OR REPLACE VIEW exnode_active_operations AS
SELECT * FROM exnode_execution_history
WHERE execution_status IN ('pending', 'running');

-- Failed operations for alerting
CREATE OR REPLACE VIEW exnode_failed_operations AS
SELECT * FROM exnode_execution_history
WHERE execution_status = 'failed'
ORDER BY created_at DESC;

-- =============================================================================
-- DBC-4: RESOURCE AND STORAGE VIEWS
-- Maps: storage_locations → Resources
-- =============================================================================

-- Resources for DBAdapter.get_resources_for_node()
CREATE OR REPLACE VIEW exnode_resources AS
SELECT 
    sl.id AS resource_location_id,
    sl.device_id,
    d.name AS device_name,
    sl.location_number,
    sl.location_name,
    sl.capacity,
    sl.status AS location_status,
    sl.plate_id AS resource_id,  -- External reference
    sl.plate_barcode,
    CASE
        WHEN sl.plate_id IS NOT NULL THEN 'occupied'
        ELSE 'empty'
    END AS occupancy_status
FROM storage_locations sl
JOIN devices d ON d.id = sl.device_id;

-- Resources by Execution Node Instance
CREATE OR REPLACE VIEW exnode_instance_resources AS
SELECT 
    ei.node_instance_id,
    er.resource_location_id,
    er.device_id,
    er.device_name,
    er.location_number,
    er.location_name,
    er.location_status,
    er.resource_id,
    er.occupancy_status
FROM exnode_instances ei
JOIN exnode_resources er ON er.device_id = ANY(ei.device_ids);

-- =============================================================================
-- DBC-5: SENSOR OBSERVABILITY VIEWS
-- Maps: devices (sensor category) → Sensor metadata
-- =============================================================================

-- Sensors for DBAdapter.get_sensors_for_node()
CREATE OR REPLACE VIEW exnode_sensors AS
SELECT 
    d.id AS sensor_id,
    d.name AS sensor_name,
    dt.name AS sensor_type,
    d.configuration AS sensor_config,
    d.api_port,
    dip.ip_address,
    d.is_active
FROM devices d
JOIN device_types dt ON dt.id = d.device_type_id
LEFT JOIN device_ip_addresses dip ON dip.device_id = d.id 
    AND dip.device_type = 'device' 
    AND dip.is_primary = TRUE
WHERE dt.category = 'sensor';

-- Sensors by Execution Node Instance
CREATE OR REPLACE VIEW exnode_instance_sensors AS
SELECT 
    ei.node_instance_id,
    es.sensor_id,
    es.sensor_name,
    es.sensor_type,
    es.sensor_config,
    es.is_active
FROM exnode_instances ei
JOIN exnode_sensors es ON es.sensor_id = ANY(ei.device_ids);

-- =============================================================================
-- LOGGING VIEWS
-- Maps: device_logs → Execution traceability
-- =============================================================================

-- Logs with full context
CREATE OR REPLACE VIEW exnode_logs AS
SELECT 
    dl.id AS log_id,
    dl.level,
    dl.message,
    dl.source,
    dl.timestamp,
    dl.device_id,
    d.name AS device_name,
    dl.task_id,
    t.name AS task_name,
    t.type AS task_type,
    dl.network_pc_id,
    np.computer_name AS host_name
FROM device_logs dl
LEFT JOIN devices d ON d.id = dl.device_id
LEFT JOIN tasks t ON t.id = dl.task_id
LEFT JOIN network_pcs np ON np.id = dl.network_pc_id
ORDER BY dl.timestamp DESC;

-- Error logs for monitoring
CREATE OR REPLACE VIEW exnode_error_logs AS
SELECT * FROM exnode_logs
WHERE level IN ('ERROR', 'CRITICAL')
ORDER BY timestamp DESC;

-- =============================================================================
-- HELPER FUNCTIONS FOR DBADAPTER
-- =============================================================================

-- Function to get node instances for a specific host
CREATE OR REPLACE FUNCTION get_exnode_instances_for_host(host_name_param VARCHAR)
RETURNS TABLE (
    node_instance_id TEXT,
    node_type TEXT,
    device_ids INTEGER[],
    is_enabled BOOLEAN
) AS $$
BEGIN
    RETURN QUERY
    SELECT 
        ei.node_instance_id::TEXT,
        ei.node_type::TEXT,
        ei.device_ids,
        ei.is_enabled
    FROM exnode_instances ei
    WHERE ei.host_name = host_name_param
    AND ei.is_enabled = TRUE;
END;
$$ LANGUAGE plpgsql;

-- Function to record execution event (DBC-3)
CREATE OR REPLACE FUNCTION record_exnode_event(
    p_name VARCHAR,
    p_type VARCHAR,
    p_source VARCHAR,
    p_device_id INTEGER DEFAULT NULL,
    p_parameters JSONB DEFAULT NULL,
    p_created_by VARCHAR DEFAULT NULL
)
RETURNS INTEGER AS $$
DECLARE
    new_id INTEGER;
BEGIN
    INSERT INTO tasks (name, type, source, device_id, parameters, created_by, status)
    VALUES (p_name, p_type, p_source, p_device_id, p_parameters, p_created_by, 'pending')
    RETURNING id INTO new_id;
    
    RETURN new_id;
END;
$$ LANGUAGE plpgsql;

-- Function to update task status
CREATE OR REPLACE FUNCTION update_exnode_event_status(
    p_task_id INTEGER,
    p_status VARCHAR,
    p_result JSONB DEFAULT NULL,
    p_error_message TEXT DEFAULT NULL
)
RETURNS BOOLEAN AS $$
BEGIN
    UPDATE tasks 
    SET 
        status = p_status,
        result = COALESCE(p_result, result),
        error_message = COALESCE(p_error_message, error_message),
        started_at = CASE WHEN p_status = 'running' AND started_at IS NULL THEN CURRENT_TIMESTAMP ELSE started_at END,
        completed_at = CASE WHEN p_status IN ('completed', 'failed', 'cancelled') THEN CURRENT_TIMESTAMP ELSE completed_at END,
        duration_ms = CASE WHEN p_status IN ('completed', 'failed', 'cancelled') AND started_at IS NOT NULL 
                      THEN EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - started_at)) * 1000 
                      ELSE duration_ms END
    WHERE id = p_task_id;
    
    RETURN FOUND;
END;
$$ LANGUAGE plpgsql;

-- =============================================================================
-- COMMENTS
-- =============================================================================

COMMENT ON TABLE ontology_config IS 'Runtime terminology configuration for lab-specific vocabulary';
COMMENT ON VIEW exnode_instances IS 'Execution Node Instances derived from host-device groupings (DBC-2)';
COMMENT ON VIEW exnode_instance_devices IS 'Devices belonging to each Execution Node Instance';
COMMENT ON VIEW exnode_execution_history IS 'Execution history mapped to ExNodeFactory concepts (DBC-3)';
COMMENT ON VIEW exnode_resources IS 'Resource/storage locations mapped to ExNodeFactory concepts (DBC-4)';
COMMENT ON VIEW exnode_sensors IS 'Sensor devices mapped to ExNodeFactory concepts (DBC-5)';
COMMENT ON FUNCTION get_exnode_instances_for_host IS 'Returns enabled node instances for a given host - used by DBAdapter.get_node_instances()';
COMMENT ON FUNCTION record_exnode_event IS 'Records execution event - used by DBAdapter.record_execution_event()';
