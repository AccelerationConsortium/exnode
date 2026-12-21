/**
 * Resolve which ExNode matches this PC's discovered device (same logic as Controls).
 * Used when global GET /status only reflects centrifuge and would show "not_initialized".
 */

import { useMemo } from 'react';
import { useAgentStatus, useDbDiscovery, useDevices } from '@/hooks/useAgentStatus';
import { SUPPORTED_EXNODES, dbCategoryToExnodeName } from '@/lib/exnodeTypes';


export function usePrimaryExnodeName(): string {
  const { data: statusData } = useAgentStatus();
  const { data: discovery } = useDbDiscovery();
  const { data: devicesData } = useDevices();

  return useMemo(() => {
    const fromStatus = statusData?.exnode_type;
    if (typeof fromStatus === 'string' && SUPPORTED_EXNODES.includes(fromStatus as (typeof SUPPORTED_EXNODES)[number])) {
      return fromStatus;
    }
    const pcDevices = devicesData?.devices ?? [];
    const discoveredDeviceId = discovery?.device_id ?? null;
    let primary = pcDevices[0];
    if (discoveredDeviceId != null) {
      const match = pcDevices.find((d) => d.id === discoveredDeviceId);
      if (match) primary = match;
    }
    if (!primary) return '';
    const mapped = dbCategoryToExnodeName(primary.category);
    return mapped && SUPPORTED_EXNODES.includes(mapped as (typeof SUPPORTED_EXNODES)[number]) ? mapped : '';
  }, [statusData?.exnode_type, devicesData?.devices, discovery?.device_id]);
}
