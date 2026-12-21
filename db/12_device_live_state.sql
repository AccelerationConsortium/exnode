-- =============================================================================
-- Device Live State
-- =============================================================================
-- Coarse, fast-changing hardware state published by ExNodes so that the
-- platform coordinator and peer ExNodes can read each other's live pose
-- WITHOUT calling each other directly (architecture: ExNodes never call
-- ExNodes; the DB is the source of truth for shared state).
--
-- This is intentionally separate from devices.configuration (static config)
-- and devices.status (coarse execution lifecycle). It holds the live values a
-- peer needs before acting, for example whether an incubator drawer is open
-- before another device reaches into it:
--   incubator: {"open_drawer_id": <int|null>}
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS device_live_state (
  device_id   INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
  state       JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

COMMIT;
