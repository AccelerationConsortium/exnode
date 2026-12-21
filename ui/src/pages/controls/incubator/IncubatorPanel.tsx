/**
 * Incubator controls (temperature + drawers + climate/access status), rendered
 * inside the Incubator custom Controls page. Self-contained TanStack-Query
 * component — no connect UI of its own (connect lives in the page header).
 *
 * Each drawer is its own open or close button. Which one is open comes from the
 * device's door-position reading when the driver can supply it (PyLabRobot
 * GetDoorStatus, polled with temperature), and from the last command otherwise.
 *
 * Maintenance opens every drawer and powers the Scila off, so it sits behind a
 * confirmation dialog rather than firing on a single click.
 */

import { useEffect, useState } from 'react';
import { Thermometer, ThermometerSnowflake, DoorOpen, DoorClosed, RefreshCw, Wrench } from 'lucide-react';
import { Panel } from '@/components/Panel';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { useSimulatorMode } from '@/contexts/SimulatorModeContext';
import { api } from '@/lib/api';
import { useIncubatorCapabilities } from './useIncubatorCapabilities';
import { parsePlateId, useIncubatorAccessState, useReportedMutation } from './panelHelpers';
import { PlatePicker } from '@/components/PlatePicker';

const DRAWER_COUNT = 4;

type DrawerRow = {
  drawer_id: number;
  status?: string | null;
  reserved_plate_id?: number | null;
  plate_id?: number | null;
  /** Device reading when present. Undefined means this payload did not say. */
  door_open?: boolean | null;
};

type DrawerForm = {
  /** Server reservation + loaded plate this form was seeded from. */
  serverKey: string;
  reserved: boolean;
  reservePlate: string;
  closePlate: string;
};

type OpenRequest = { drawerId: number; reserved: boolean; plateId: string };
type CloseRequest = { drawerId: number; plateId: string };

function doorIsOpen(row: DrawerRow, openDrawerId: number | null | undefined): boolean {
  if (typeof row.door_open === 'boolean') return row.door_open;
  return openDrawerId != null && row.drawer_id === openDrawerId;
}

function drawerBadgeLabel(openIds: number[]): string {
  if (openIds.length === 0) return 'all closed';
  if (openIds.length === 1) return `Drawer ${openIds[0]} open`;
  return `Drawers ${openIds.join(', ')} open`;
}

/** `deviceId` is the page's selected device -- the drawer controls are gated on
    what that machine has, which is knowable before anything is connected. */
export function IncubatorPanel({ deviceId }: { deviceId: number | undefined }) {
  const [simulatorMode] = useSimulatorMode();
  const { supports } = useIncubatorCapabilities(deviceId);
  const access = useIncubatorAccessState();

  const connected = Boolean(access.connected);
  const openDrawerId = access.open_drawer_id as number | null | undefined;
  const doorPositionsKnown = Boolean(access.door_positions_known);
  const tempC = access.temperature_c as number | undefined;
  const setpointC = access.setpoint_c as number | undefined;
  const tempControl = access.temperature_control_enabled as boolean | undefined;

  const [celsius, setCelsius] = useState(37);
  const [forms, setForms] = useState<Record<number, DrawerForm>>({});

  const apiDrawers = (access.drawers as DrawerRow[] | undefined) ?? [];
  const rows: DrawerRow[] = Array.from({ length: DRAWER_COUNT }, (_, index) => {
    const drawerId = index + 1;
    const fromApi = apiDrawers.find((drawer) => drawer.drawer_id === drawerId);
    return {
      drawer_id: drawerId,
      status: fromApi?.status ?? null,
      reserved_plate_id: fromApi?.reserved_plate_id ?? null,
      plate_id: fromApi?.plate_id ?? null,
      door_open: fromApi?.door_open,
    };
  });
  // Stable across the 2s poll, so an unchanged reservation does not wipe a
  // plate the operator is still choosing.
  const formKey = rows
    .map((row) => `${row.drawer_id}:${row.reserved_plate_id ?? ''}:${row.plate_id ?? ''}`)
    .join('|');

  useEffect(() => {
    setForms((prev) => {
      const next: Record<number, DrawerForm> = {};
      let changed = false;
      for (const row of rows) {
        const serverKey = `${row.reserved_plate_id ?? ''}:${row.plate_id ?? ''}`;
        const prior = prev[row.drawer_id];
        if (prior && prior.serverKey === serverKey) {
          next[row.drawer_id] = prior;
          continue;
        }
        changed = true;
        next[row.drawer_id] = {
          serverKey,
          reserved: row.reserved_plate_id != null,
          reservePlate: row.reserved_plate_id != null ? String(row.reserved_plate_id) : '',
          closePlate: row.plate_id != null ? String(row.plate_id) : '',
        };
      }
      return changed ? next : prev;
    });
    // rows is rebuilt every render; formKey is the part that means "reseed".
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [formKey]);

  const setTempMutation = useReportedMutation(
    () => api.incubatorSetTemperature({ celsius, simulator: simulatorMode }),
    'Temperature setpoint applied',
  );
  const stopTempMutation = useReportedMutation(
    () => api.incubatorStopTemperatureControl({ simulator: simulatorMode }),
    'Temperature control disabled',
  );
  const readEnvMutation = useReportedMutation(
    () => api.incubatorReadEnvironment({ simulator: simulatorMode }),
    'Environment read',
  );
  const openDrawerMutation = useReportedMutation(
    ({ drawerId, reserved, plateId }: OpenRequest) =>
      api.incubatorOpenDrawer({
        drawer_id: drawerId,
        reserved,
        plate_id: reserved ? parsePlateId(plateId) : null,
        simulator: simulatorMode,
      }),
    'Drawer opened',
  );
  const closeDrawerMutation = useReportedMutation(
    ({ drawerId, plateId }: CloseRequest) =>
      api.incubatorCloseDrawer({
        drawer_id: drawerId,
        plate_id: parsePlateId(plateId),
        simulator: simulatorMode,
      }),
    'Drawer closed',
  );
  const maintenanceMutation = useReportedMutation(
    () => api.incubatorMaintenance({ simulator: simulatorMode }),
    'Maintenance sent: the Scila is powering off',
  );

  const busy =
    setTempMutation.isPending ||
    stopTempMutation.isPending ||
    readEnvMutation.isPending ||
    openDrawerMutation.isPending ||
    closeDrawerMutation.isPending ||
    maintenanceMutation.isPending;

  const fmt = (v: number | undefined) => (typeof v === 'number' ? `${v.toFixed(1)} °C` : '—');

  // Two columns only when there are two panels. On a drawerless machine the
  // Temperature panel gets the full width instead of sitting half-empty beside
  // a gap where drawers would have been.
  const hasDrawers = supports('open_drawer');
  const openIds = rows.filter((row) => doorIsOpen(row, openDrawerId)).map((row) => row.drawer_id);

  return (
    <div className={hasDrawers ? 'grid gap-4 lg:grid-cols-2' : 'grid gap-4'}>
      <Panel
        title="Temperature"
        icon={<Thermometer className="w-4 h-4" />}
        headerRight={
          <Button
            size="sm"
            variant="ghost"
            disabled={busy || !connected}
            onClick={() => readEnvMutation.mutate()}
            title="Read current environment now"
          >
            <RefreshCw className={`w-3 h-3 ${readEnvMutation.isPending ? 'animate-spin' : ''}`} />
          </Button>
        }
      >
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-4 text-sm">
            <div>
              <span className="text-muted-foreground">Current </span>
              <span className="font-mono">{fmt(tempC)}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Setpoint </span>
              <span className="font-mono">{fmt(setpointC)}</span>
            </div>
            <Badge variant={tempControl ? 'default' : 'outline'} className="text-xs uppercase">
              {tempControl ? 'control on' : 'control off'}
            </Badge>
          </div>

          <div className="flex items-end gap-2">
            <div className="flex flex-col gap-1 flex-1">
              <Label className="text-xs text-muted-foreground">Setpoint (°C)</Label>
              <Input type="number" value={celsius} onChange={(e) => setCelsius(Number(e.target.value))} className="h-8" />
            </div>
            <Button disabled={busy || !connected} onClick={() => setTempMutation.mutate()}>
              <Thermometer className="mr-2 h-4 w-4" />
              Set
            </Button>
            {/* Hidden rather than disabled on machines that cannot disable
                climate control. A control that is always
                dead teaches operators that disabled means "ignore me". */}
            {supports('stop_temperature_control') && (
              <Button variant="outline" disabled={busy || !connected} onClick={() => stopTempMutation.mutate()}>
                <ThermometerSnowflake className="mr-2 h-4 w-4" />
                Stop
              </Button>
            )}
          </div>
        </div>
      </Panel>

      {supports('open_drawer') && (
      <Panel
        title="Drawers"
        icon={<DoorOpen className="w-4 h-4" />}
        headerRight={
          <Badge variant={openIds.length > 0 ? 'default' : 'outline'} className="text-xs">
            {drawerBadgeLabel(openIds)}
          </Badge>
        }
      >
        <div className="space-y-3">
          <p className="text-xs text-muted-foreground">
            {doorPositionsKnown
              ? 'Open and closed follow the device’s door-position reading.'
              : 'Door position updates when the device reports it. Until then this is the last commanded state.'}
          </p>
          {rows.map((row) => {
            const open = doorIsOpen(row, openDrawerId);
            const anotherOpen = rows.some(
              (other) => other.drawer_id !== row.drawer_id && doorIsOpen(other, openDrawerId),
            );
            const form = forms[row.drawer_id];
            return (
              <div key={row.drawer_id} className="space-y-2 rounded-md border p-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium">Drawer {row.drawer_id}</span>
                  <Badge variant={open ? 'default' : 'outline'} className="text-xs">
                    {open ? 'open' : 'closed'}
                  </Badge>
                  {row.status && (
                    <Badge variant="outline" className="text-xs uppercase">
                      {row.status}
                    </Badge>
                  )}
                  {row.reserved_plate_id != null && (
                    <span className="text-xs text-primary">reserved #{row.reserved_plate_id}</span>
                  )}
                  {row.plate_id != null && (
                    <span className="text-xs text-primary">loaded #{row.plate_id}</span>
                  )}
                  <div className="ml-auto">
                    {open ? (
                      <Button
                        variant="outline"
                        size="sm"
                        aria-label={`Close drawer ${row.drawer_id}`}
                        disabled={busy || !connected}
                        onClick={() =>
                          closeDrawerMutation.mutate({
                            drawerId: row.drawer_id,
                            plateId: form?.closePlate ?? '',
                          })
                        }
                      >
                        <DoorClosed className="mr-2 h-4 w-4" />
                        {closeDrawerMutation.isPending &&
                        closeDrawerMutation.variables?.drawerId === row.drawer_id
                          ? 'Closing…'
                          : 'Close'}
                      </Button>
                    ) : (
                      <Button
                        size="sm"
                        aria-label={`Open drawer ${row.drawer_id}`}
                        disabled={busy || !connected || anotherOpen}
                        onClick={() =>
                          openDrawerMutation.mutate({
                            drawerId: row.drawer_id,
                            reserved: form?.reserved ?? false,
                            plateId: form?.reservePlate ?? '',
                          })
                        }
                      >
                        <DoorOpen className="mr-2 h-4 w-4" />
                        {openDrawerMutation.isPending &&
                        openDrawerMutation.variables?.drawerId === row.drawer_id
                          ? 'Opening…'
                          : 'Open'}
                      </Button>
                    )}
                  </div>
                </div>
                {open ? (
                  <div className="flex flex-col gap-1">
                    <Label className="text-xs text-muted-foreground">
                      Plate in drawer (clear to unload)
                    </Label>
                    <PlatePicker
                      value={form?.closePlate ?? ''}
                      onChange={(id) =>
                        setForms((prev) => ({
                          ...prev,
                          [row.drawer_id]: {
                            ...(prev[row.drawer_id] ?? {
                              serverKey: '',
                              reserved: false,
                              reservePlate: '',
                              closePlate: '',
                            }),
                            closePlate: id,
                          },
                        }))
                      }
                      placeholder="empty — unload the drawer"
                      className="h-8 w-52"
                    />
                  </div>
                ) : (
                  <div className="flex flex-wrap items-end gap-3">
                    <div className="flex items-center gap-2 h-8">
                      <Switch
                        id={`inc-reserve-${row.drawer_id}`}
                        checked={form?.reserved ?? false}
                        onCheckedChange={(reserved) =>
                          setForms((prev) => ({
                            ...prev,
                            [row.drawer_id]: {
                              ...(prev[row.drawer_id] ?? {
                                serverKey: '',
                                reserved: false,
                                reservePlate: '',
                                closePlate: '',
                              }),
                              reserved,
                            },
                          }))
                        }
                      />
                      <Label htmlFor={`inc-reserve-${row.drawer_id}`} className="text-xs">
                        Reserve on open
                      </Label>
                    </div>
                    {(form?.reserved ?? false) && (
                      <PlatePicker
                        value={form?.reservePlate ?? ''}
                        onChange={(id) =>
                          setForms((prev) => ({
                            ...prev,
                            [row.drawer_id]: {
                              ...(prev[row.drawer_id] ?? {
                                serverKey: '',
                                reserved: true,
                                reservePlate: '',
                                closePlate: '',
                              }),
                              reservePlate: id,
                            },
                          }))
                        }
                        placeholder="no plate reserved"
                        className="h-8 w-52"
                      />
                    )}
                  </div>
                )}
              </div>
            );
          })}
          {rows.some((row) => doorIsOpen(row, openDrawerId)) && (
            <p className="text-xs text-muted-foreground">
              One drawer can be open at a time — close it before opening another.
            </p>
          )}

          {supports('maintenance') && (
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button variant="outline" size="sm" disabled={busy || !connected}>
                  <Wrench className="mr-2 h-4 w-4" />
                  {maintenanceMutation.isPending ? 'Maintenance…' : 'Maintenance'}
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Run maintenance?</AlertDialogTitle>
                  <AlertDialogDescription>
                    The Scila opens all {DRAWER_COUNT} drawers and then powers itself off. You will
                    need to power it on and reconnect before using it again.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction onClick={() => maintenanceMutation.mutate()}>
                    Open drawers and power off
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          )}
        </div>
      </Panel>
      )}
    </div>
  );
}
