/**
 * ExNodeFactory API client
 * All requests use the /api prefix (proxied to backend in dev and production).
 */

const BASE = (import.meta.env.VITE_API_URL ?? '/api').replace(/\/$/, '');

function buildRequestUrl(path: string): string {
  if (path.startsWith('http')) {
    return path;
  }
  const pathSep = path.startsWith('/') ? '' : '/';
  return `${BASE}${pathSep}${path}`;
}

/** Safe query string: skips undefined/null/empty string (avoids bad params from URLSearchParams + object). */
function buildQueryString(params?: Record<string, string | number | undefined | null>): string {
  if (!params) return '';
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    sp.set(key, String(value));
  }
  const q = sp.toString();
  return q ? `?${q}` : '';
}

/** FastAPI / Pydantic often return `detail` or `message` (string or validation array). */
function messageFromJsonErrorBody(text: string): string {
  const j = JSON.parse(text) as { detail?: unknown; message?: unknown };
  const raw: unknown = j.detail ?? j.message ?? text;
  if (Array.isArray(raw)) {
    return raw.map((m: { msg?: string }) => m.msg ?? JSON.stringify(m)).join('; ');
  }
  if (typeof raw === 'string') {
    return raw;
  }
  if (raw !== null && typeof raw === 'object') {
    return JSON.stringify(raw);
  }
  if (typeof raw === 'number' || typeof raw === 'boolean') {
    return String(raw);
  }
  if (typeof raw === 'bigint') {
    return raw.toString();
  }
  if (typeof raw === 'symbol') {
    return raw.toString();
  }
  // Remaining: undefined, function, or unexpected — fall back to response body
  return text;
}

/** Non-JSON body (e.g. HTML from nginx) — short, user-facing text from status when relevant. */
function messageFromNonJsonErrorBody(text: string, res: Response): string {
  const looksLikeHtml = text.trim().startsWith('<');
  if (!looksLikeHtml && res.status !== 502 && res.status !== 503) {
    return text;
  }
  if (res.status === 502) {
    return 'API unreachable (502 Bad Gateway). Ensure the ExNode API is running on the host (port 8881).';
  }
  if (res.status === 503) {
    return 'Service temporarily unavailable (503).';
  }
  return `${res.status} ${res.statusText || 'Error'}`;
}

function resolveFailedResponseMessage(text: string, res: Response): string {
  try {
    return messageFromJsonErrorBody(text);
  } catch {
    return messageFromNonJsonErrorBody(text, res);
  }
}

async function fetchApi<T>(path: string, options?: RequestInit): Promise<T> {
  const url = buildRequestUrl(path);
  const res = await fetch(url, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...options?.headers },
  });
  if (!res.ok) {
    const text = await res.text();
    const message = resolveFailedResponseMessage(text, res);
    throw new Error(message || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

/** GET /db/status — matches execution_node DatabaseManager.status() */
export interface DbStatusResponse {
  enabled: boolean;
  connected: boolean;
  database?: string;
  error?: string;
  database_url_set?: boolean;
}

/** GET /db/discovery — matches DatabaseManager.get_discovery() + API hostname */
export interface DbDiscoveryResponse {
  device_id?: number | null;
  pc_id?: number | null;
  matched_ip?: string | null;
  local_ips?: string[];
  hostname?: string;
}

/** One row from GET /db/devices — matches `api.py` `db_devices()` device dict. */
export interface DbDeviceRow {
  id: number;
  name: string;
  device_type: string;
  category?: string | null;
  status?: string | null;
  is_active?: boolean;
  location?: string | null;
  configuration?: Record<string, unknown> | null;
  connection_type?: string | null;
  connection_status?: string | null;
  driver?: string | null;
}

export interface DbDevicesResponse {
  devices: DbDeviceRow[];
  device_types?: Array<Record<string, unknown>>;
  total?: number;
  pc_id?: number | null;
  matched_ip?: string | null;
  local_ips?: string[];
  error?: string;
}

/** GET /db/logs — rows from `device_logs` (see execution_node api.py db_logs). */
export interface DbLogRow {
  id: number;
  device_id?: number | null;
  level: string;
  message: string;
  source?: string | null;
  timestamp: string;
  task_id?: number | null;
}

/**
 * GET /status — overall node status, reporting whichever ExNode Type holds a
 * driver on this node (see api.py `_live_exnode_service`).
 *
 * Previously typed with an `[k: string]: unknown` index signature, which made
 * every field `unknown` at the use site and let the UI read fields the endpoint
 * has never returned.
 */
/** GET /info — host/runtime facts reported by api.py. */
export interface NodeInfoResponse {
  python_version?: string;
  python_bits?: number;
  platform?: string;
  hostname?: string;
  [k: string]: unknown;
}

export interface NodeStatusResponse {
  init_state?: number;
  init_state_text?: string;
  exnode_type?: string | null;
  driver_type?: string | null;
  service_ready?: boolean;
  current_operation?: string | null;
  last_error?: string | null;
  last_message?: string[];
}

/**
 * One row from GET /db/nodes — a device linked to this PC, presented as an
 * ExNode instance. Mirrors the dict built in api.py db_nodes().
 *
 * `nodes` used to be typed `unknown[]`, which made every field access on it a
 * type error that nothing surfaced, because the frontend type-check job was
 * running `tsc --noEmit` against a solution-style tsconfig and checking no files.
 */
export interface DbNodeRow {
  id: number;
  name: string;
  /** device_types.name */
  type: string;
  category: string;
  /** Execution state, mapped from devices.status by the API. */
  state: string;
  status: string;
}

export interface DbNodesResponse {
  nodes?: DbNodeRow[];
  total?: number;
  error?: string;
}

export interface DbLogsResponse {
  logs: DbLogRow[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  scope?: string;
  error?: string;
}

/** GET /db/tasks/{id} — single task row */
export interface DbTaskRow {
  id: number;
  name: string;
  type: string;
  status: string;
  source: string;
  device_id: number | null;
  created_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  error_message?: string | null;
  /** Where the operation's output went, for those that record it (plate
   *  reads: image folders, values CSV, experiment, export). */
  result?: Record<string, unknown> | null;
}

/**
 * `GET /{exnodeType}/status` — the status shape EVERY ExNode Type returns.
 *
 * Not centrifuge-specific despite its former name: every ExNode Type page reads
 * it, and the generic `exnodeStatus()` helper types the whole family with it.
 * The `exnode_type` field is the giveaway: a per-device shape would not need one.
 */
export interface ExNodeStatusResponse {
  exnode_type: string;
  state: string;
  state_text: string;
  /** Unit Operation names the connected driver supports; used to gate the UI dropdown. */
  supported_operations?: string[] | null;
  last_error?: string | null;
  last_messages?: string[];
}

/**
 * The reply shape for a command POST on ANY ExNode Type.
 *
 * Also not centrifuge-specific: every ExNode Type answers with it, as do the
 * generic `/{exnodeType}/stop` and `release_e_stop`. The centrifuge was simply
 * the first ExNode written.
 *
 * `message` is REQUIRED here, and a few endpoints genuinely do not send one --
 * `/resources/force_set` and `/resources/reset` answer with their new state
 * instead of prose. Those are typed loosely on purpose; a panel helper that
 * only needs "did it work" should constrain on its own minimal type rather
 * than widening this one, which would cost every other caller a guaranteed message.
 */
export interface ExNodeCommandResponse {
  success: boolean;
  message: string;
  operation?: string;
  duration_ms?: number | null;
  simulator?: boolean;
  simulator_status?: string;
  /** The driver that actually connected, which an auto connect only learns
   *  from the response. `fallback` is true when a mock stood in for a
   *  requested real driver — the one case where a connect succeeds and the
   *  hardware is not there. Both come from CommandResponse in
   *  adapters/rest/base.py; without them declared here, reading either is a
   *  type error and the connect toast cannot name what it reached. */
  driver?: string | null;
  fallback?: boolean | null;
}

// -----------------------------------------------------------------------------
// Core (agent) endpoints
// -----------------------------------------------------------------------------

export const api = {
  ready: () => fetchApi<{ ready: boolean; db_connected?: boolean }>('/ready'),
  status: () => fetchApi<NodeStatusResponse>('/status'),
  info: () => fetchApi<NodeInfoResponse>('/info'),

  // Database
  dbStatus: () => fetchApi<DbStatusResponse>('/db/status'),
  dbDiscovery: () => fetchApi<DbDiscoveryResponse>('/db/discovery'),
  dbDevices: () => fetchApi<DbDevicesResponse>('/db/devices'),
  dbNodes: () => fetchApi<DbNodesResponse>('/db/nodes'),
  dbResources: (params?: { scope?: string; device_id?: number }) =>
    fetchApi<{
      locations: Array<{
        id: number;
        device_id: number;
        device_name: string;
        device_category?: string | null;
        location_number: number;
        location_name?: string | null;
        capacity: number;
        status: string;
        plate_id?: number | null;
        plate_barcode?: string | null;
        reserved_plate_id?: number | null;
        /** Plate type in the DEVICE's vocabulary, as that device recorded it. Null when
         *  db/20_storage_labware.sql has not been applied, or nothing recorded it. */
        labware_type?: string | null;
        stored_with_lid?: boolean;
      }>;
      devices_with_storage: number;
      total: number;
      scope?: string | null;
      device_ids?: number[] | null;
      error?: string;
    }>(`/db/resources${buildQueryString(params)}`),
  dbLogs: (params?: {
    limit?: number;
    offset?: number;
    level?: string;
    source?: string;
    device_id?: number;
    task_id?: number;
    scope?: string;
  }) => fetchApi<DbLogsResponse>(`/db/logs${buildQueryString(params)}`),
  dbTasks: (params?: {
    limit?: number;
    offset?: number;
    status?: string;
    task_type?: string;
    source?: string;
    device_id?: number;
    scope?: string;
  }) =>
    fetchApi<{ tasks: unknown[]; total: number; limit: number; offset: number; has_more: boolean; [k: string]: unknown }>(
      `/db/tasks${buildQueryString(params)}`,
    ),
  dbTask: (taskId: number) => fetchApi<{ task: DbTaskRow }>(`/db/tasks/${taskId}`),
  dbUpdateTaskStatus: (taskId: number, body: { status: string; error_message?: string }) =>
    fetchApi<{ success: boolean; task_id: number; status: string }>(`/db/tasks/${taskId}/status`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  dbBootstrap: (params: { pc_name?: string; device_name?: string; device_type_name?: string; device_type_category?: string; set_primary?: boolean; ip_address?: string; profile?: string }) =>
    fetchApi<{ success: boolean; message: string; [k: string]: unknown }>('/db/bootstrap', {
      method: 'POST',
      body: JSON.stringify(params),
    }),

  // Generic per-exnode ready status (includes driver_type, available_drivers, driver_initialized)
  exnodeReady: (exnodeType: string) =>
    fetchApi<{ driver_type?: string; available_drivers?: string[]; driver_initialized?: boolean; [k: string]: unknown }>(`/${exnodeType}/ready`),

  // Drivers valid for one device. `ready.available_drivers` is every driver the
  // ExNode Type registers, which is wrong to offer as choices when one type
  // serves different machines (a hardware driver and its mock, or two models
  // on different transports). Pass device_id to scope it to that hardware.
  exnodeDrivers: (exnodeType: string, deviceId?: number) =>
    fetchApi<string[]>(
      `/${exnodeType}/drivers${deviceId != null ? `?device_id=${deviceId}` : ''}`,
    ),

  // Generic per-exnode P0 controls. Every ExNode Type mounts its router at
  // /{name}/, and stop / release_e_stop / status are identical across them --
  // same method, same body, same response. Naming each type in its own wrapper
  // would mean a new ExNode Type could not be stopped from the header until
  // someone added one, so these take the type reported by GET /status instead.
  exnodeStatus: (exnodeType: string) =>
    fetchApi<ExNodeStatusResponse>(`/${exnodeType}/status`),
  exnodeStop: (exnodeType: string, body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>(`/${exnodeType}/stop`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  exnodeReleaseEStop: (exnodeType: string, body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>(`/${exnodeType}/release_e_stop`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Centrifuge ExNode (device driver)
  centrifugeReady: () =>
    fetchApi<{ driver_type?: string; available_drivers?: string[]; driver_initialized?: boolean; [k: string]: unknown }>('/centrifuge/ready'),
  centrifugeStatus: () => fetchApi<ExNodeStatusResponse>('/centrifuge/status'),

  connect: (body: { device_id?: number; driver?: string; profile?: string; timeout_s?: number; simulator?: boolean }) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/connect', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  disconnect: (body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/disconnect', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  home: (body: { simulator?: boolean; timeout_s?: number } = {}) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/home', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  stop: (body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/stop', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  switchDriver: (body: { driver: string; profile?: string; timeout_s?: number }) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/switch_driver', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  centrifugeSpin: (body: {
    velocity_percent: number;
    time_seconds: number;
    accel_percent?: number;
    decel_percent?: number;
    timeout_s?: number;
    simulator?: boolean;
  }) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/spin', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Full spin cycle (load plate 1, spin, then unload), the compound operation a
  // plate-loading centrifuge performs. Distinct from centrifugeSpin (a reserved standalone rotor spin).
  centrifugeSpinCycle: (body: {
    velocity_percent: number;
    time_seconds: number;
    accel_percent?: number;
    decel_percent?: number;
    timeout_s?: number;
    simulator?: boolean;
  }) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/spin_cycle', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  centrifugeDoorOpen: (body: { bucket_number?: number; timeout_s?: number; simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/door_open', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  centrifugeDoorClose: (body: { timeout_s?: number; simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/door_close', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  centrifugeLoadPlate: (body: {
    bucket_number?: number;
    gripper_offset?: number;
    plate_height?: number;
    speed?: number;
    options?: number;
    timeout_s?: number;
    simulator?: boolean;
  }) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/load_plate', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  centrifugeUnloadPlate: (body: {
    bucket_number?: number;
    gripper_offset?: number;
    plate_height?: number;
    speed?: number;
    options?: number;
    timeout_s?: number;
    simulator?: boolean;
  }) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/unload_plate', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  centrifugePark: (body: { timeout_s?: number; simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/park', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  centrifugeReleaseEStop: (body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/centrifuge/release_e_stop', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  centrifugeForceSetResource: (body: { resource_name: string; is_occupied: boolean; occupied_by?: number | null }) =>
    fetchApi<{ success: boolean; message: string }>('/centrifuge/resources/force_set', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Generic resource force_set: routes to /{exnodeType}/resources/force_set. */
  forceSetResource: (exnodeType: string, body: { resource_name: string; is_occupied: boolean; occupied_by?: number | null; plate_barcode?: string | null }) =>
    fetchApi<{ success: boolean; message: string }>(`/${exnodeType}/resources/force_set`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Incubator ExNode. One type, possibly several incubator models.
  incubatorStatus: () => fetchApi<ExNodeStatusResponse>('/incubator/status'),

  // What a DEVICE's machine can do, before anything is connected. /status can
  // only speak for a live driver, so without this the page has nothing to build
  // itself from until Connect.
  // `supported_operations` is null for a device this ExNode cannot identify:
  // unknown, not "none", so callers must keep offering the full set then.
  incubatorCapabilities: (deviceId?: number) =>
    fetchApi<{ device_id: number | null; supported_operations: string[] | null }>(
      `/incubator/capabilities${deviceId != null ? `?device_id=${deviceId}` : ''}`,
    ),
  incubatorConnect: (body: { driver?: string; profile?: string; timeout_s?: number; device_id?: number; simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/incubator/connect', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorDisconnect: (body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/incubator/disconnect', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorStop: (body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/incubator/stop', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorSetTemperature: (body: { celsius: number; timeout_s?: number; simulator?: boolean }) =>
    fetchApi<ExNodeCommandResponse>('/incubator/set_temperature', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorOpenDrawer: (body: { drawer_id: number; timeout_s?: number; reserved?: boolean; plate_id?: number | null; simulator?: boolean }) =>
    fetchApi<ExNodeCommandResponse>('/incubator/open_drawer', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorCloseDrawer: (body: { drawer_id: number; timeout_s?: number; plate_id?: number | null; simulator?: boolean }) =>
    fetchApi<ExNodeCommandResponse>('/incubator/close_drawer', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorReadEnvironment: (body: { timeout_s?: number; simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/incubator/read_environment', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorReleaseEStop: (body: { simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/incubator/release_e_stop', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorStopTemperatureControl: (body: { timeout_s?: number; simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/incubator/stop_temperature_control', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  /** Scila Maintenance: opens every drawer, then powers the device off. */
  incubatorMaintenance: (body: { timeout_s?: number; simulator?: boolean } = {}) =>
    fetchApi<ExNodeCommandResponse>('/incubator/maintenance', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  incubatorAccessState: () => fetchApi<Record<string, unknown>>('/incubator/access_state'),

  /** Plates from whichever catalogue this node reads.
   *
   * `query` searches name, barcode and labware name; a bare number is treated
   * as an id, so typing 7 finds plate 7 rather than every plate with a 7 in its
   * name. Results are capped: search rather than page, as a dashboard's plate
   * picker does.
   */
  plates: (includeInactive = false, query = '', limit?: number) =>
    fetchApi<{
      plates: Array<{
        id: number;
        name: string;
        barcode?: string | null;
        labware_id?: number | null;
        labware_name?: string | null;
        wells_count?: number | null;
        /** From labware_types. db/19 states these for every seeded plate and
         *  backfills older databases, but a hand-added row can still omit them,
         *  so a caller must be able to fall back to the count. */
        labware_rows?: number | null;
        labware_columns?: number | null;
        notes?: string | null;
        is_active?: boolean;
      }>;
      total: number;
      error?: string;
    }>(
      // Built rather than interpolated: a plate name or barcode can contain
      // characters that change what a query string means.
      '/db/plates?' +
        new URLSearchParams({
          include_inactive: String(includeInactive),
          ...(query ? { query } : {}),
          ...(limit != null ? { limit: String(limit) } : {}),
        }).toString(),
    ),
};
