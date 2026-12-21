/**
 * Device scope for Resources / Tasks / Logs list queries.
 *
 * - auto: API returns all rows when no driver is connected; connected session device(s) when connected
 * - all: every device in the database
 * - <device id>: single device (scope=all + device_id)
 */

import { useMemo, useState } from 'react';
import { useConnectedExnodeSessions, useDevices } from '@/hooks/useAgentStatus';

export type DeviceListingFilterValue = 'auto' | 'all' | string;

export function deviceListingQueryParams(
  filter: DeviceListingFilterValue,
): { scope: string; device_id?: number } {
  if (filter === 'all') {
    return { scope: 'all' };
  }
  if (filter === 'auto') {
    return { scope: 'auto' };
  }
  const id = Number.parseInt(filter, 10);
  if (!Number.isNaN(id)) {
    return { scope: 'all', device_id: id };
  }
  return { scope: 'auto' };
}

export function useDeviceListingFilter() {
  const [filter, setFilter] = useState<DeviceListingFilterValue>('auto');
  const { connected } = useConnectedExnodeSessions();
  const { data: devicesData } = useDevices();

  const devices = devicesData?.devices ?? [];

  const scopeParams = useMemo(() => deviceListingQueryParams(filter), [filter]);

  const scopeDescription = useMemo(() => {
    if (filter === 'all') {
      return 'Showing tasks and logs for all devices.';
    }
    if (filter === 'auto') {
      if (connected.length === 0) {
        return 'Showing all devices (no ExNode connected on Controls).';
      }
      const parts = connected.map((s) => {
        const name = devices.find((d) => d.id === s.deviceId)?.name;
        const label = name ?? (s.deviceId != null ? `device #${s.deviceId}` : s.exnode);
        return `${s.exnode.replace(/_/g, ' ')} (${label})`;
      });
      return `Filtered to connected session: ${parts.join(', ')}.`;
    }
    const dev = devices.find((d) => d.id === Number.parseInt(filter, 10));
    return dev
      ? `Filtered to device: ${dev.name} (#${dev.id}).`
      : `Filtered to device #${filter}.`;
  }, [filter, connected, devices]);

  return {
    filter,
    setFilter,
    scopeParams,
    scopeDescription,
    connected,
    devices,
  };
}
