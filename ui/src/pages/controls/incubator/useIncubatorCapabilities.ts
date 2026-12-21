/**
 * Which incubator operations the SELECTED machine actually has.
 *
 * One ExNode Type can serve several incubators, so its UNIT_OPERATIONS is a
 * union no single device need satisfy: one model has drawers and can switch
 * climate control off, another may have neither. The page is built from the
 * surviving set rather than from the driver's name, so a new incubator model
 * needs no change here.
 *
 * Two sources, in this order:
 *
 *   1. `/incubator/status` — the CONNECTED driver's own answer. Authoritative.
 *   2. `/incubator/capabilities?device_id=` — what the selected device's machine
 *      has, read from the device row with no hardware I/O. This is what makes the
 *      page correct BEFORE Connect, rather than offering a drawerless machine
 *      drawer controls until the first status poll after connecting.
 *
 * Both can be silent (nothing connected, device type not in the map), and then
 * the page shows everything — see `supports` below.
 */

import { useQuery } from '@tanstack/react-query';
import { api } from '@/lib/api';

export interface IncubatorCapabilities {
  /** True when the connected driver — or the selected device — has this operation. */
  supports: (operation: string) => boolean;
  /** False when neither source could say — nothing has told us yet. */
  known: boolean;
}

/**
 * @param deviceId The device the page is pointed at, from
 *   `useIncubatorDeviceSelection`. Required rather than optional: a caller that
 *   omitted it got the pre-connect "show everything" fallback silently, which is
 *   the bug this exists to fix. Pass `undefined` only when no device is linked.
 */
export function useIncubatorCapabilities(deviceId: number | undefined): IncubatorCapabilities {
  const { data } = useQuery({
    queryKey: ['incubator', 'status'],
    queryFn: () => api.incubatorStatus(),
    refetchInterval: 4000,
  });

  // Not polled: a device row's anatomy does not change while the page is open.
  // Refetched when the selection changes, and with the rest of the ['incubator']
  // keys whenever a connect/disconnect invalidates them.
  const { data: preview } = useQuery({
    queryKey: ['incubator', 'capabilities', deviceId ?? null],
    queryFn: () => api.incubatorCapabilities(deviceId),
    enabled: deviceId != null,
  });

  const connected = (data as { supported_operations?: string[] | null } | undefined)
    ?.supported_operations;
  // The connected driver outranks the device preview: it is the machine actually
  // on the other end of the wire, and if the two ever disagree the device row is
  // the one that is wrong.
  const supported = Array.isArray(connected) ? connected : preview?.supported_operations;
  const known = Array.isArray(supported);

  return {
    // With neither source answering, showing everything is the better of the two
    // wrong answers: the operator can see what the page offers and pick a device,
    // where hiding everything would present an empty page with no hint that
    // connecting would populate it.
    supports: (operation: string) => !known || (supported as string[]).includes(operation),
    known,
  };
}
