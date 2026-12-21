/**
 * Incubator custom controls page.
 * Registered via exnode-registry/incubator.ts as ControlsPage.
 *
 * The connect panel on top, the temperature and drawer controls below. The
 * controls are gated on what the selected machine advertises in
 * `supported_operations` (see `useIncubatorCapabilities`), not on its name, so
 * an incubator model without drawers simply gets no drawer panel. That holds
 * before anything is connected too: the capabilities come from the selected
 * device row until a driver is live.
 */

import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Thermometer, Play, Square, AlertTriangle, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { useToast } from '@/hooks/use-toast';
import { useSimulatorMode } from '@/contexts/SimulatorModeContext';
import { api } from '@/lib/api';
import { StatusIndicator } from '@/components/StatusIndicator';
import { IncubatorPanel } from './incubator/IncubatorPanel';
import {
  useIncubatorDeviceSelection,
  type IncubatorDeviceSelection,
} from './incubator/useIncubatorDeviceSelection';

function asRecord(v: unknown): Record<string, unknown> {
  return (v as Record<string, unknown>) ?? {};
}

type Indicator = 'ready' | 'busy' | 'error' | 'offline';
type BadgeVariant = 'default' | 'secondary' | 'outline' | 'destructive';

/** Status dot state — extracted to avoid nested ternaries (SonarQube S3358). */
function statusIndicator(online: boolean, faulted: boolean, running: boolean): Indicator {
  if (!online) return 'offline';
  if (faulted) return 'error';
  if (running) return 'busy';
  return 'ready';
}

function connectBadgeVariant(faulted: boolean, driver: string | undefined, online: boolean): BadgeVariant {
  if (faulted) return 'destructive';
  if (driver === 'mock') return 'secondary';
  return online ? 'default' : 'outline';
}

function connectBadgeLabel(
  online: boolean,
  faulted: boolean,
  driver: string | undefined,
  state: string,
  stateUpper: string,
): string {
  if (!online) return state;
  if (faulted) return `${driver ?? 'driver'} · ${stateUpper}`;
  return driver ?? state;
}

/** Device selection is owned by the page, not by this panel -- see
    `useIncubatorDeviceSelection`: the drawer panel is drawn from the same choice. */
function IncubatorConnectPanel({ selection }: { selection: IncubatorDeviceSelection }) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [simulatorMode, setSimulatorMode] = useSimulatorMode();

  const {
    devices: compatibleDevices,
    selectedDeviceId,
    setSelectedDeviceId,
    selectedDevice,
  } = selection;

  const { data: readyData } = useQuery({
    queryKey: ['incubator', 'ready'],
    queryFn: () => api.exnodeReady('incubator'),
    refetchInterval: 4000,
  });
  const { data: statusRaw } = useQuery({
    queryKey: ['incubator', 'status'],
    queryFn: () => api.incubatorStatus(),
    refetchInterval: 4000,
  });
  const status = asRecord(statusRaw);
  const ready = asRecord(readyData);

  const currentDriver = ready.driver_type as string | undefined;

  // Scoped to the SELECTED device, not the whole registry: one ExNode Type can
  // serve several incubator models, and offering one machine's drivers for
  // another lets an operator connect hardware that is not there.
  // Falls back to the unscoped session list only while the scoped fetch is in
  // flight, so the dropdown is never briefly empty.
  const { data: scopedDrivers } = useQuery({
    queryKey: ['incubator', 'drivers', selectedDeviceId ?? null],
    queryFn: () => api.exnodeDrivers('incubator', selectedDeviceId),
    enabled: selectedDeviceId != null,
  });
  const availableDrivers =
    scopedDrivers ?? (ready.available_drivers as string[] | undefined) ?? [];
  const sessionActive = Boolean(ready.ready);
  const state = (status.state as string | null) ?? 'disconnected';
  const stateUpper = state.toUpperCase();
  const isFault = stateUpper === 'ERROR' || stateUpper === 'E_STOP';
  const indicator = statusIndicator(sessionActive, isFault, stateUpper === 'RUNNING');
  const badgeVariant = connectBadgeVariant(isFault, currentDriver, sessionActive);
  const badgeLabel = connectBadgeLabel(sessionActive, isFault, currentDriver, state, stateUpper);

  const [selectedDriver, setSelectedDriver] = useState<string>('auto');

  // Switching device must not leave a driver selected that the new device cannot
  // use -- the dropdown would show a stale choice that Connect then refuses.
  // Only reset once the scoped list has arrived, so the in-flight fallback list
  // cannot clear a valid selection.
  useEffect(() => {
    if (!scopedDrivers) return;
    setSelectedDriver(prev => (prev === 'auto' || scopedDrivers.includes(prev) ? prev : 'auto'));
  }, [scopedDrivers]);

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['incubator'] });

  const connectMutation = useMutation({
    mutationFn: () => api.incubatorConnect({
      device_id: selectedDeviceId,
      driver: selectedDriver && selectedDriver !== 'auto' ? selectedDriver : undefined,
      simulator: simulatorMode,
    }),
    onSuccess: res => {
      if (res.success === false) {
        toast({ title: 'Connect failed', description: res.message, variant: 'destructive' });
      } else {
        toast({ title: `Connected (${selectedDriver === 'auto' ? 'auto' : selectedDriver})` });
      }
      invalidate();
    },
    onError: (e: Error) => toast({ title: 'Connect failed', description: e.message, variant: 'destructive' }),
  });
  const disconnectMutation = useMutation({
    mutationFn: () => api.incubatorDisconnect({ simulator: simulatorMode }),
    onSuccess: () => { toast({ title: 'Disconnected' }); invalidate(); },
    onError: (e: Error) => toast({ title: 'Disconnect failed', description: e.message, variant: 'destructive' }),
  });
  const stopMutation = useMutation({
    mutationFn: () => api.incubatorStop({ simulator: simulatorMode }),
    onSuccess: () => { toast({ title: 'Emergency stop executed' }); invalidate(); },
    onError: (e: Error) => toast({ title: 'Stop failed', description: e.message, variant: 'destructive' }),
  });
  const releaseEStopMutation = useMutation({
    mutationFn: () => api.incubatorReleaseEStop({ simulator: simulatorMode }),
    onSuccess: () => { toast({ title: 'E-stop cleared — reconnect to continue' }); invalidate(); },
    onError: (e: Error) => toast({ title: 'Release failed', description: e.message, variant: 'destructive' }),
  });

  const isLoading =
    connectMutation.isPending || disconnectMutation.isPending || stopMutation.isPending || releaseEStopMutation.isPending;

  // Device field: no device / single (label) / multiple (dropdown). A function
  // with early returns avoids a nested ternary (S3358) and keeps the component's
  // cognitive complexity down (S3776).
  const renderDeviceField = () => {
    if (compatibleDevices.length === 0) {
      return <span className="text-xs text-muted-foreground h-8 flex items-center">No incubator device linked to this PC</span>;
    }
    if (compatibleDevices.length === 1) {
      return <span className="text-sm font-mono h-8 flex items-center">{selectedDevice?.name ?? '—'}</span>;
    }
    return (
      <Select value={selectedDeviceId != null ? String(selectedDeviceId) : undefined} onValueChange={v => setSelectedDeviceId(Number(v))}>
        <SelectTrigger className="h-8 text-sm"><SelectValue placeholder="Select device" /></SelectTrigger>
        <SelectContent>
          {compatibleDevices.map(d => <SelectItem key={d.id} value={String(d.id)}>{d.name}</SelectItem>)}
        </SelectContent>
      </Select>
    );
  };

  return (
    <div className="space-y-3 p-3 border rounded-md bg-muted/20">
      {/* Header: title + live status */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <Thermometer className="w-4 h-4 text-primary" /> Incubator
        </div>
        <div className="flex items-center gap-2">
          <StatusIndicator status={indicator} size="sm" />
          <Badge variant={badgeVariant} className="text-xs">{badgeLabel}</Badge>
        </div>
      </div>

      {/* Controls */}
      <div className="flex flex-wrap items-end gap-4">
        <div className="flex flex-col gap-1 min-w-36">
          <Label className="text-xs text-muted-foreground">Device</Label>
          {renderDeviceField()}
        </div>

        <div className="flex flex-col gap-1 min-w-44">
          <Label className="text-xs text-muted-foreground">Driver</Label>
          <Select value={selectedDriver} onValueChange={setSelectedDriver}>
            <SelectTrigger className="h-8 text-sm"><SelectValue placeholder="Auto" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="auto">Auto</SelectItem>
              {availableDrivers.filter(Boolean).map(drv => (
                <SelectItem key={drv} value={drv}>{drv}{drv === 'mock' ? ' (simulation)' : ' (hardware)'}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="flex flex-col gap-1">
          <Label className="text-xs text-muted-foreground">Simulator mode</Label>
          <div className="flex items-center gap-1.5 h-8">
            <Switch id="inc-sim" checked={simulatorMode} onCheckedChange={setSimulatorMode} />
            <Label htmlFor="inc-sim" className="text-xs">Sim</Label>
          </div>
        </div>
      </div>

      {/* Actions */}
      <div className="flex items-center gap-2 flex-wrap">
        {!sessionActive ? (
          <Button size="sm" disabled={isLoading || compatibleDevices.length === 0} onClick={() => connectMutation.mutate()}>
            <Play className="w-3 h-3 mr-1" />
            {connectMutation.isPending ? 'Connecting…' : 'Connect'}
          </Button>
        ) : (
          <>
            <Button size="sm" variant="outline" disabled={isLoading} onClick={() => disconnectMutation.mutate()}>
              <Square className="w-3 h-3 mr-1" />
              {disconnectMutation.isPending ? 'Disconnecting…' : 'Disconnect'}
            </Button>
            {/* Never disabled. A stop control that goes dead while another command
                is in flight is dead exactly when it is reached for. */}
            <Button size="sm" variant="destructive" onClick={() => stopMutation.mutate()}>
              <AlertTriangle className="w-3 h-3 mr-1" /> E-Stop
            </Button>
          </>
        )}
        {/* Release is never disabled either: recovery must not be gated on
            whatever request happens to be in flight. */}
        {isFault && (
          <Button size="sm" variant="secondary" onClick={() => releaseEStopMutation.mutate()}>
            <RefreshCw className="w-3 h-3 mr-1" /> Release E-Stop
          </Button>
        )}
      </div>
    </div>
  );
}

export function IncubatorControls() {
  const selection = useIncubatorDeviceSelection();

  return (
    <div className="space-y-4 p-4">
      <IncubatorConnectPanel selection={selection} />
      <IncubatorPanel deviceId={selection.selectedDeviceId} />
    </div>
  );
}
