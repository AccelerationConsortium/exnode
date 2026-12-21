/**
 * ExNodeFactory React Query Hooks
 * 
 * Hooks for fetching data from the ExNodeFactory API.
 */

import { useQueries, useQuery } from '@tanstack/react-query';
import { api, type DbDevicesResponse, type DbDiscoveryResponse, type DbStatusResponse } from '@/lib/api';
import {
  deviceListingQueryParams,
  type DeviceListingFilterValue,
} from '@/hooks/useDeviceListingFilter';
import { SUPPORTED_EXNODES } from '@/lib/exnodeTypes';

// Every ExNode Type with a driver session. The listing pages scope Resources,
// Tasks and Logs to whatever is connected by polling each one's /ready -- so an
// ExNode missing here is never seen as connected, and "auto" silently widens to
// EVERY device instead of narrowing to this one.
//
// Shared with Controls and usePrimaryExnode rather than kept as a fourth copy:
// the same list existed three times and adding an ExNode Type updated two.
const DRIVER_EXNODE_TYPES = SUPPORTED_EXNODES;
export type DriverExnodeType = (typeof DRIVER_EXNODE_TYPES)[number];

// =============================================================================
// Health & Status Hooks
// =============================================================================

export function useAgentReady() {
  return useQuery({
    queryKey: ['agent', 'ready'],
    queryFn: api.ready,
    refetchInterval: 5000,
    retry: false,
  });
}

export function useAgentStatus() {
  return useQuery({
    queryKey: ['agent', 'status'],
    queryFn: api.status,
    refetchInterval: 3000,
    retry: false,
  });
}

export function useAgentInfo() {
  return useQuery({
    queryKey: ['agent', 'info'],
    queryFn: api.info,
    staleTime: 60000,
    retry: false,
  });
}

// =============================================================================
// Database Status Hook
// =============================================================================

export function useDbStatus() {
  return useQuery<DbStatusResponse, Error>({
    queryKey: ['db', 'status'],
    queryFn: api.dbStatus,
    refetchInterval: 10000,
    retry: false,
  });
}

export function useDbDiscovery() {
  return useQuery<DbDiscoveryResponse, Error>({
    queryKey: ['db', 'discovery'],
    queryFn: api.dbDiscovery,
    staleTime: 30000,
    retry: false,
  });
}

// =============================================================================
// Device Hooks
// =============================================================================

export function useDevices() {
  return useQuery<DbDevicesResponse, Error>({
    queryKey: ['db', 'devices'],
    queryFn: api.dbDevices,
    staleTime: 30000,
    retry: false,
  });
}

// =============================================================================
// Execution Node Hooks
// =============================================================================

export function useNodes() {
  return useQuery({
    queryKey: ['db', 'nodes'],
    queryFn: api.dbNodes,
    refetchInterval: 5000,
    retry: false,
  });
}

// =============================================================================
// Resource Hooks
// =============================================================================

export function useConnectedExnodeSessions() {
  const queries = useQueries({
    queries: DRIVER_EXNODE_TYPES.map((exnode) => ({
      queryKey: [exnode, 'ready'],
      queryFn: () => api.exnodeReady(exnode),
      refetchInterval: 5000,
      retry: false,
    })),
  });
  const connected = DRIVER_EXNODE_TYPES.flatMap((exnode, i) => {
    const ready = queries[i]?.data;
    if (!ready?.driver_initialized) return [];
    const sessionDeviceId = (ready as { session_device_id?: number }).session_device_id;
    return [{
      exnode,
      deviceId: sessionDeviceId ?? null,
      driverType: ready.driver_type,
    }];
  });
  return { connected, queries };
}

function connectedSessionsListingKey(
  connected: { exnode: string; deviceId: number | null }[],
): string {
  return connected.map((s) => `${s.exnode}:${s.deviceId ?? ''}`).join('|') || 'none';
}

export function useResources(deviceFilter: DeviceListingFilterValue = 'auto') {
  const { connected } = useConnectedExnodeSessions();
  const listingKey = connectedSessionsListingKey(connected);
  const scopeParams = deviceListingQueryParams(deviceFilter);
  return useQuery({
    queryKey: ['db', 'resources', deviceFilter, listingKey, scopeParams],
    queryFn: () => api.dbResources(scopeParams),
    refetchInterval: 5000,
    retry: false,
  });
}

// =============================================================================
// Log Hooks
// =============================================================================

export function useDbLogs(
  params?: {
    limit?: number;
    offset?: number;
    level?: string;
    source?: string;
    device_id?: number;
    task_id?: number;
  },
  deviceFilter: DeviceListingFilterValue = 'auto',
) {
  const { connected } = useConnectedExnodeSessions();
  const listingKey = connectedSessionsListingKey(connected);
  const scopeParams = deviceListingQueryParams(deviceFilter);
  return useQuery({
    queryKey: ['db', 'logs', deviceFilter, listingKey, scopeParams, params],
    queryFn: () => api.dbLogs({ ...params, ...scopeParams }),
    refetchInterval: 10000,
    retry: false,
  });
}

// =============================================================================
// Task Hooks
// =============================================================================

export function useDbTasks(
  params?: {
    limit?: number;
    offset?: number;
    status?: string;
    task_type?: string;
    source?: string;
    device_id?: number;
  },
  deviceFilter: DeviceListingFilterValue = 'auto',
) {
  const { connected } = useConnectedExnodeSessions();
  const listingKey = connectedSessionsListingKey(connected);
  const scopeParams = deviceListingQueryParams(deviceFilter);
  return useQuery({
    queryKey: ['db', 'tasks', deviceFilter, listingKey, scopeParams, params],
    queryFn: () => api.dbTasks({ ...params, ...scopeParams }),
    refetchInterval: 10000,
    retry: false,
  });
}

export function useDbTask(taskId: number | undefined) {
  return useQuery({
    queryKey: ['db', 'task', taskId],
    queryFn: () => {
      if (taskId == null || Number.isNaN(taskId)) {
        return Promise.reject(new Error('useDbTask: taskId is required'));
      }
      return api.dbTask(taskId);
    },
    enabled: taskId != null && !Number.isNaN(taskId),
    refetchInterval: 10000,
    retry: false,
  });
}

// =============================================================================
// Legacy Aliases (for backward compatibility)
// =============================================================================

export const useAgentProfiles = () => useQuery({
  queryKey: ['agent', 'profiles'],
  queryFn: async () => ({ profiles: [] }),
  staleTime: Infinity,
});
