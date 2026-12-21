/**
 * Which incubator device the Controls page is pointed at.
 *
 * Lifted out of the connect panel because two things now need the SAME answer:
 * the panel (what to connect) and `useIncubatorCapabilities` (what to draw before
 * anything is connected). Two copies of this defaulting would let the page draw
 * one machine's controls while the panel connected another.
 */

import { useEffect, useMemo, useState } from 'react';
import type { DbDeviceRow } from '@/lib/api';
import { useDbDiscovery, useDevices } from '@/hooks/useAgentStatus';
import { filterDevicesForExnode } from '@/lib/exnodeDeviceCategories';

export interface IncubatorDeviceSelection {
  /** Incubator devices linked to this PC. */
  devices: DbDeviceRow[];
  selectedDeviceId: number | undefined;
  setSelectedDeviceId: (id: number) => void;
  selectedDevice: DbDeviceRow | undefined;
}

export function useIncubatorDeviceSelection(): IncubatorDeviceSelection {
  const { data: devicesData } = useDevices();
  const { data: discoveryData } = useDbDiscovery();

  const devices = useMemo(
    () => filterDevicesForExnode(devicesData?.devices ?? [], 'incubator'),
    [devicesData?.devices],
  );
  const discoveredDeviceId = discoveryData?.device_id ?? null;

  const [selectedDeviceId, setSelectedDeviceId] = useState<number | undefined>();
  useEffect(() => {
    if (devices.length === 0) { setSelectedDeviceId(undefined); return; }
    setSelectedDeviceId(prev => {
      // The device this PC discovered wins, then whatever the operator picked,
      // then the first one — a selection must never point at a device that has
      // since disappeared from the list.
      if (discoveredDeviceId != null && devices.some(d => d.id === discoveredDeviceId))
        return discoveredDeviceId;
      if (prev != null && devices.some(d => d.id === prev)) return prev;
      return devices[0].id;
    });
  }, [devices, discoveredDeviceId]);

  return {
    devices,
    selectedDeviceId,
    setSelectedDeviceId,
    selectedDevice: devices.find(d => d.id === selectedDeviceId),
  };
}
