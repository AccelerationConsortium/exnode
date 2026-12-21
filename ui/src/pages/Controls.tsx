/**
 * Controls Page - Unit Operation Execution
 * 
 * This page dynamically loads ExNode-specific control components from the
 * ExNode UI Registry. If no specific component is registered, it shows
 * the generic template controls.
 * 
 * Per ExNodeFactory Architecture (docs/ARCHITECTURE.md):
 * - UI submits requests through Protocol Adapters (REST API)
 * - Manual control has P1 priority (preempts automated operations)
 * - UI never accesses hardware directly
 * 
 * Adding ExNode-Specific Controls:
 * 1. Create component in src/pages/controls/YourExNodeControls.tsx
 * 2. Register in src/exnode-registry/index.ts:
 *    ```
 *    import YourControls from '../pages/controls/YourExNodeControls';
 *    exnodeUIRegistry.register({
 *      name: 'your_exnode_type',
 *      displayName: 'Your ExNode',
 *      ControlsPage: YourControls,
 *    });
 *    ```
 */

import { useEffect, useMemo, useState } from 'react';
import { useStandardDeviceMutation } from '@/hooks/useStandardDeviceMutation';
import { useSimulatorMode } from '@/contexts/SimulatorModeContext';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Play, Square, Home, Power, AlertTriangle, Zap, Settings2, RefreshCw, Info } from 'lucide-react';
import { Panel } from '@/components/Panel';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { Badge } from '@/components/ui/badge';
import { useToast } from '@/hooks/use-toast';
import { useAgentReady, useAgentStatus, useDevices, useDbDiscovery } from '@/hooks/useAgentStatus';
import { formatCommandMessage, type CommandResult } from '@/lib/commandResult';
import { api } from '@/lib/api';
import { StatusIndicator } from '@/components/StatusIndicator';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { exnodeUIRegistry } from '@/exnode-registry';
import { useEStopCommand } from '@/contexts/EStopCommandContext';
import { filterDevicesForExnode } from '@/lib/exnodeDeviceCategories';
import { dbCategoryToExnodeName, isSupportedExnode } from '@/lib/exnodeTypes';

type OperationKind = 'primitive' | 'unit_operation';
type ParameterType = 'text' | 'number' | 'boolean';

interface ParamDefinition {
  key: string;
  label: string;
  type: ParameterType;
  defaultValue: string | number | boolean;
  min?: number;
  max?: number;
  step?: number;
}

interface OperationDefinition {
  kind: OperationKind;
  /** Optional human-friendly label shown in the operation picker (defaults to the method name). */
  label?: string;
  description: string;
  hint?: string;
  params: ParamDefinition[];
}


const CONTROLS_DRIVER_KEY = 'exnodefactory:controlsDriver';

function readControlsDriver(): string {
  try {
    return sessionStorage.getItem(CONTROLS_DRIVER_KEY) ?? '';
  } catch {
    return '';
  }
}

function persistControlsDriver(driver: string): void {
  try {
    if (!driver) sessionStorage.removeItem(CONTROLS_DRIVER_KEY);
    else sessionStorage.setItem(CONTROLS_DRIVER_KEY, driver);
  } catch {
    /* ignore */
  }
}


/**
 * Convert a registry method name (camelCase) to its backend Unit Operation name
 * (snake_case), e.g. "doorOpen" → "door_open", "spin" → "spin". Used to match a UI
 * operation against the connected driver's advertised `supported_operations`.
 */
function camelToSnake(name: string): string {
  return name.replace(/([A-Z])/g, '_$1').toLowerCase();
}

const BUTTON_WIRED_METHODS = new Set(['connect', 'disconnect', 'home', 'stop', 'switchDriver']);
const EXCLUDED_FROM_GENERIC_CATALOG = new Set([
  'connect',
  'disconnect',
  'home',
  'stop',
  'switchDriver',
  'status', // GET-only polling; shown in header / ready queries
  'releaseEStop', // header RELEASE after E-stop; not a device UO
]);

const OPERATION_DEFINITIONS: Record<string, OperationDefinition> = {
  connect: {
    kind: 'primitive',
    description: 'Connect to the device driver.',
    params: [
      { key: 'profile', label: 'Profile', type: 'text', defaultValue: 'default' },
      { key: 'timeout_s', label: 'Timeout (seconds)', type: 'number', defaultValue: 60, min: 1 },
    ],
  },
  disconnect: { kind: 'primitive', description: 'Disconnect from the device driver.', params: [] },
  home: { kind: 'primitive', description: 'Move device to reference/home position.', params: [] },
  park: { kind: 'primitive', description: 'Move device to parking position.', params: [] },
  stop: { kind: 'primitive', description: 'Stop current operation (P0 emergency).', params: [] },
  switchDriver: {
    kind: 'primitive',
    description: 'Switch to a different driver.',
    params: [
      { key: 'driver', label: 'Driver', type: 'text', defaultValue: 'mock' },
      { key: 'profile', label: 'Profile', type: 'text', defaultValue: 'default' },
      { key: 'timeout_s', label: 'Timeout (seconds)', type: 'number', defaultValue: 60, min: 1 },
    ],
  },
  spin: {
    kind: 'unit_operation',
    label: 'spin (standalone)',
    description: 'Standalone rotor spin (no plate load/unload). Reserved for hardware that offers a simple spin; hidden on devices that only support a spin cycle.',
    params: [
      { key: 'velocity_percent', label: 'Velocity (%)', type: 'number', defaultValue: 50, min: 0, max: 100 },
      { key: 'time_seconds', label: 'Time (seconds)', type: 'number', defaultValue: 30, min: 1 },
      { key: 'accel_percent', label: 'Acceleration (%)', type: 'number', defaultValue: 50, min: 0, max: 100 },
      { key: 'decel_percent', label: 'Deceleration (%)', type: 'number', defaultValue: 50, min: 0, max: 100 },
    ],
  },
  spinCycle: {
    kind: 'unit_operation',
    label: 'spinCycle',
    description: 'Run a full spin cycle: loads plate 1, spins, then unloads.',
    hint: 'Plate 1 (bucket 1) must be empty and plate 2 (bucket 2) must be loaded. Plate 1 is loaded automatically as part of the spin operation.',
    params: [
      { key: 'velocity_percent', label: 'Velocity (%)', type: 'number', defaultValue: 50, min: 0, max: 100 },
      { key: 'time_seconds', label: 'Time (seconds)', type: 'number', defaultValue: 30, min: 1 },
      { key: 'accel_percent', label: 'Acceleration (%)', type: 'number', defaultValue: 50, min: 0, max: 100 },
      { key: 'decel_percent', label: 'Deceleration (%)', type: 'number', defaultValue: 50, min: 0, max: 100 },
    ],
  },
  doorOpen: {
    kind: 'unit_operation',
    description: 'Open door for selected bucket.',
    params: [{ key: 'bucket_number', label: 'Bucket Number', type: 'number', defaultValue: 1, min: 1, max: 2 }],
  },
  doorClose: { kind: 'unit_operation', description: 'Close door.', params: [] },
  loadPlate: {
    kind: 'unit_operation',
    description: 'Load plate into bucket.',
    params: [
      { key: 'bucket_number', label: 'Bucket Number', type: 'number', defaultValue: 1, min: 1, max: 2 },
      { key: 'gripper_offset', label: 'Gripper Offset', type: 'number', defaultValue: 8, min: 2.6, max: 21.1, step: 0.1 },
      { key: 'plate_height', label: 'Plate Height', type: 'number', defaultValue: 15, min: 2.6, max: 48.3, step: 0.1 },
    ],
  },
  unloadPlate: {
    kind: 'unit_operation',
    description: 'Unload plate from bucket.',
    params: [
      { key: 'bucket_number', label: 'Bucket Number', type: 'number', defaultValue: 1, min: 1, max: 2 },
      { key: 'gripper_offset', label: 'Gripper Offset', type: 'number', defaultValue: 8, min: 2.6, max: 21.1, step: 0.1 },
      { key: 'plate_height', label: 'Plate Height', type: 'number', defaultValue: 15, min: 2.6, max: 48.3, step: 0.1 },
    ],
  },
  // Incubator (Scila) operations
  setTemperature: {
    kind: 'unit_operation',
    description: 'Set incubator temperature setpoint.',
    params: [
      { key: 'celsius', label: 'Temperature (°C)', type: 'number', defaultValue: 37.0, min: -20, max: 80, step: 0.5 },
      { key: 'timeout_s', label: 'Timeout (seconds)', type: 'number', defaultValue: 10, min: 1 },
    ],
  },
  openDrawer: {
    kind: 'unit_operation',
    description: 'Open a drawer by 1-based id (1–4). Optionally reserve it for a plate.',
    params: [
      { key: 'drawer_id', label: 'Drawer ID (1–4)', type: 'number', defaultValue: 1, min: 1, max: 4 },
      { key: 'reserved', label: 'Reserve this drawer for a plate', type: 'boolean', defaultValue: false },
      { key: 'plate_id', label: 'Plate ID to reserve for (when reserving)', type: 'number', defaultValue: '', min: 1 },
      { key: 'timeout_s', label: 'Timeout (seconds)', type: 'number', defaultValue: 60, min: 1 },
    ],
  },
  closeDrawer: {
    kind: 'unit_operation',
    description: 'Close a drawer by 1-based id (1–4); it must be the open one. Optionally record the plate being loaded.',
    params: [
      { key: 'drawer_id', label: 'Drawer ID (1–4)', type: 'number', defaultValue: 1, min: 1, max: 4 },
      { key: 'plate_id', label: 'Plate ID being loaded (optional)', type: 'number', defaultValue: '', min: 1 },
      { key: 'timeout_s', label: 'Timeout (seconds)', type: 'number', defaultValue: 60, min: 1 },
    ],
  },
  readEnvironment: {
    kind: 'unit_operation',
    description: 'Read current environmental sensor data (temperature, CO₂, humidity).',
    params: [
      { key: 'timeout_s', label: 'Timeout (seconds)', type: 'number', defaultValue: 5, min: 1 },
    ],
  },
};

export default function Controls() {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const { setCommandTarget } = useEStopCommand();
  const { data: readyData } = useAgentReady();
  const { data: statusData } = useAgentStatus();
  const { data: devicesData } = useDevices();
  const { data: discoveryData } = useDbDiscovery();

  const pcDevices = devicesData?.devices ?? [];
  const discoveredDeviceId = discoveryData?.device_id ?? null;

  // Primary device for this PC (same logic as API discovery: device_id from /db/discovery)
  const primaryDevice = useMemo(() => {
    if (discoveredDeviceId != null) {
      const match = pcDevices.find((d) => d.id === discoveredDeviceId);
      if (match) return match;
    }
    return pcDevices[0];
  }, [pcDevices, discoveredDeviceId]);

  // ExNode type: driver-connected status, else category of the discovered device for this PC
  const activeExnodeName = useMemo(() => {
    const fromStatus = statusData?.exnode_type;
    if (isSupportedExnode(fromStatus)) {
      return fromStatus;
    }
    if (primaryDevice) {
      const mapped = dbCategoryToExnodeName(primaryDevice.category);
      if (isSupportedExnode(mapped)) {
        return mapped;
      }
    }
    return '';
  }, [statusData?.exnode_type, primaryDevice]);

  const activeExnodeDisplayName = activeExnodeName
    ? (exnodeUIRegistry.get(activeExnodeName)?.displayName ?? activeExnodeName)
    : '—';

  // Get exnode-specific ready status (includes driver info)
  const { data: exnodeReady } = useQuery({
    queryKey: [activeExnodeName, 'ready'],
    queryFn: () => api.exnodeReady(activeExnodeName),
    enabled: Boolean(activeExnodeName),
    refetchInterval: 5000,
    retry: false,
  });

  const compatibleDevices = useMemo(
    () =>
      activeExnodeName
        ? filterDevicesForExnode(devicesData?.devices ?? [], activeExnodeName)
        : [],
    [devicesData?.devices, activeExnodeName],
  );

  const [selectedDeviceId, setSelectedDeviceId] = useState<number | undefined>();

  useEffect(() => {
    if (compatibleDevices.length === 0) {
      setSelectedDeviceId(undefined);
      return;
    }
    setSelectedDeviceId((prev) => {
      if (
        discoveredDeviceId != null &&
        compatibleDevices.some((d) => d.id === discoveredDeviceId)
      ) {
        return discoveredDeviceId;
      }
      if (prev != null && compatibleDevices.some((d) => d.id === prev)) {
        return prev;
      }
      return compatibleDevices[0].id;
    });
  }, [compatibleDevices, discoveredDeviceId]);

  const selectedDevice = compatibleDevices.find((d) => d.id === selectedDeviceId);
  const deviceId = selectedDevice?.id;

  // "Incubator (<model>)": the MODEL comes from the device row's type, never
  // from a string in the UI. One ExNode Type can serve several machines, so a
  // model baked into the registry is wrong on every node running another one.
  // Falls back to the bare type name when no device row is linked, rather than
  // inventing a model.
  const activeDeviceModel = (selectedDevice ?? primaryDevice)?.device_type;
  const activeMachineLabel = activeDeviceModel
    ? `${activeExnodeDisplayName} (${activeDeviceModel})`
    : activeExnodeDisplayName;

  const [selectedDriver, setSelectedDriverState] = useState<string>(readControlsDriver);
  const setSelectedDriver = (driver: string) => {
    setSelectedDriverState(driver);
    persistControlsDriver(driver);
  };

  // Current driver and available drivers
  const currentDriver = exnodeReady?.driver_type;
  const availableDrivers = exnodeReady?.available_drivers || [];
  /** Session active (Connect succeeded). Not the same as driver_initialized (driver object may exist after E-stop). */
  const driverSessionActive = Boolean(exnodeReady?.ready);

  const isReady = readyData?.ready;
  const isBusy = statusData?.init_state_text === 'busy';
  const isDisabled = !isReady || isBusy;

  useEffect(() => {
    if (activeExnodeName) {
      setCommandTarget(activeExnodeName);
    }
  }, [activeExnodeName, setCommandTarget]);
  const [simulatorMode, setSimulatorMode] = useSimulatorMode();

  // Dynamic operation selection/parameters for generic execution panel
  const [selectedOperation, setSelectedOperation] = useState('');
  const [selectedOperationParams, setSelectedOperationParams] = useState<Record<string, string | number | boolean>>({});

  const activeExnodeConfig = activeExnodeName ? exnodeUIRegistry.get(activeExnodeName) : undefined;
  const availableMethods = activeExnodeConfig?.api?.methods || {};
  const availableMethodNames = useMemo(() => Object.keys(availableMethods), [availableMethods]);
  const hasHomeOperation = useMemo(
    () => typeof availableMethods['home'] === 'function',
    [availableMethods],
  );

  // Driver's supported operations, used to gate the operation dropdown. Fixed per
  // session, so fetched once on connect (not polled) and refreshed on connect/disconnect
  // via the [activeExnodeName] invalidation those mutations already trigger.
  const statusMethod = availableMethods['status'];
  const { data: liveStatus } = useQuery({
    queryKey: [activeExnodeName, 'live-status'],
    queryFn: () =>
      (statusMethod as () => Promise<{
        supported_operations?: string[] | null;
      }>)(),
    enabled: Boolean(activeExnodeName) && typeof statusMethod === 'function' && driverSessionActive,
    retry: false,
  });

  // When the connected driver advertises capabilities, gate the catalog to them
  // (a driver need not support every operation its type declares). No capability info — disconnected, or an
  // ExNode/driver that doesn't advertise — falls back to the full type-level catalog.
  const supportedOps = Array.isArray(liveStatus?.supported_operations)
    ? liveStatus?.supported_operations ?? null
    : null;

  const availableOperations = useMemo(() => {
    return availableMethodNames
      .filter((methodName) => !EXCLUDED_FROM_GENERIC_CATALOG.has(methodName))
      .filter((methodName) => !supportedOps || supportedOps.includes(camelToSnake(methodName)))
      .map((methodName) => {
      const definition: OperationDefinition = OPERATION_DEFINITIONS[methodName] || {
        kind: 'unit_operation',
        description: 'No parameter schema defined yet.',
        params: [],
      };
      return {
        methodName,
        ...definition,
        wiredToButton: BUTTON_WIRED_METHODS.has(methodName),
      };
    });
  }, [availableMethodNames, supportedOps]);

  const primitiveOperations = availableOperations.filter((op) => op.kind === 'primitive');
  const unitOperations = availableOperations.filter((op) => op.kind === 'unit_operation');

  const selectedOperationDefinition = availableOperations.find((op) => op.methodName === selectedOperation);

  // Connect: route through registry method so centrifuge and incubator each hit their own endpoint
  const connectMutation = useMutation({
    mutationFn: () => {
      if (!activeExnodeName || deviceId == null) {
        throw new Error('No device linked to this PC. Check database discovery.');
      }
      const connectMethod = availableMethods['connect'];
      const params = {
        device_id: deviceId,
        driver: selectedDriver && selectedDriver !== 'auto' ? selectedDriver : undefined,
        fallback_to_mock: !selectedDriver || selectedDriver === 'auto',
        simulator: simulatorMode,
      };
      return typeof connectMethod === 'function' ? connectMethod(params) : api.connect(params);
    },
    onSuccess: (data: CommandResult) => {
      if (data?.success === false) {
        toast({
          title: 'Connection Failed',
          description: formatCommandMessage(data, 'Connect failed'),
          variant: 'destructive',
        });
        return;
      }
      toast({ title: 'Connected', description: formatCommandMessage(data, 'Connected') });
      queryClient.invalidateQueries({ queryKey: ['agent'] });
      queryClient.invalidateQueries({ queryKey: [activeExnodeName] });
    },
    onError: (error: Error) => {
      toast({ title: 'Connection Failed', description: error.message, variant: 'destructive' });
    },
  });

  // Centrifuge: POST /centrifuge/switch_driver. Incubator: disconnect then connect with new driver.
  const switchDriverMutation = useMutation({
    mutationFn: async (driver: string) => {
      if (activeExnodeName === 'incubator') {
        await api.incubatorDisconnect({ simulator: simulatorMode });
        return api.incubatorConnect({
          driver,
          device_id: deviceId,
          profile: 'default',
          timeout_s: 60,
          simulator: simulatorMode,
        });
      }
      return api.switchDriver({ driver });
    },
    onSuccess: (data) => {
      toast({ title: 'Driver Switched', description: formatCommandMessage(data as CommandResult, 'Driver switched') });
      queryClient.invalidateQueries({ queryKey: ['agent'] });
      queryClient.invalidateQueries({ queryKey: [activeExnodeName] });
    },
    onError: (error: Error) => {
      toast({ title: 'Switch Failed', description: error.message, variant: 'destructive' });
    },
  });

  const disconnectMutation = useStandardDeviceMutation(async () => {
    const m = availableMethods['disconnect'];
    if (typeof m !== 'function') {
      return api.disconnect({ simulator: simulatorMode });
    }
    // The registry types every method as () => Promise<unknown> because the map
    // is heterogeneous -- `status` returns a status payload while the rest
    // return a CommandResponse. disconnect is a command, so narrow it here
    // rather than loosening the shared mutation helper.
    return (await m({ simulator: simulatorMode })) as CommandResult;
  }, 'Device disconnected');

  const homeMutation = useStandardDeviceMutation(
    () => api.home({ simulator: simulatorMode }),
    'Device homed',
  );
  const executeOperationMutation = useMutation({
    mutationFn: async () => {
      if (!selectedOperation) {
        throw new Error('Please select an operation.');
      }

      const selectedMethod = availableMethods[selectedOperation];
      if (typeof selectedMethod !== 'function') {
        throw new TypeError(`Operation '${selectedOperation}' is not available on this ExNode.`);
      }

      const definition = OPERATION_DEFINITIONS[selectedOperation];
      const payload: Record<string, string | number | boolean> = {};

      if (definition) {
        for (const param of definition.params) {
          const rawValue = selectedOperationParams[param.key];
          if (param.type === 'boolean') {
            payload[param.key] = Boolean(rawValue);
          } else if (param.type === 'number') {
            // Optional numbers left blank are omitted so the backend applies its
            // default (e.g. plate_id → null) rather than sending 0.
            if (rawValue === '' || rawValue === null || rawValue === undefined) continue;
            payload[param.key] = Number(rawValue);
          } else {
            payload[param.key] = String(rawValue ?? '');
          }
        }
      }
      payload.simulator = simulatorMode;

      return selectedMethod(payload);
    },
    onSuccess: (data: CommandResult) => {
      toast({ title: 'Success', description: formatCommandMessage(data, `${selectedOperation} executed`) });
      queryClient.invalidateQueries({ queryKey: ['agent'] });
      queryClient.invalidateQueries({ queryKey: [activeExnodeName] });
    },
    onError: (error: Error) => {
      toast({ title: 'Execution Failed', description: error.message, variant: 'destructive' });
    },
  });

  const anyLoading =
    connectMutation.isPending ||
    disconnectMutation.isPending ||
    (hasHomeOperation && homeMutation.isPending) ||
    switchDriverMutation.isPending ||
    executeOperationMutation.isPending;

  const CustomControlsPage = activeExnodeConfig?.ControlsPage;
  if (CustomControlsPage) {
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold mb-1">Controls</h1>
          <p className="text-muted-foreground">{activeMachineLabel}</p>
        </div>
        <CustomControlsPage />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold mb-1">Controls</h1>
        <div className="flex items-center gap-2">
          <p className="text-muted-foreground">Execute Unit Operations on Execution Node</p>
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="inline-flex cursor-help text-muted-foreground hover:text-primary shrink-0" aria-label="Template controls info">
                <Info className="w-4 h-4" aria-hidden />
              </span>
            </TooltipTrigger>
            <TooltipContent side="bottom" align="start" className="min-w-72 max-w-[95vw] sm:max-w-md p-3">
              <p className="text-sm font-semibold mb-2">Template Instructions</p>
              <div className="text-sm text-muted-foreground space-y-2 break-words">
                <p>This is a <strong>template</strong> Controls page. To customize for your devices:</p>
                <ol className="list-decimal list-inside space-y-1 ml-2">
                  <li>Copy this file to <code className="bg-muted px-1 rounded break-all">src/pages/controls/YourDeviceControls.tsx</code></li>
                  <li>Add your device-specific Unit Operations to <code className="bg-muted px-1 rounded">src/lib/api.ts</code></li>
                  <li>Create control panels for each Unit Operation</li>
                  <li>Update routes in <code className="bg-muted px-1 rounded">App.tsx</code></li>
                </ol>
                <p className="mt-2">See <code className="bg-muted px-1 rounded">docs/UNIT_OPERATIONS.md</code> for Unit Operation specifications.</p>
              </div>
            </TooltipContent>
          </Tooltip>
        </div>
      </div>

      {/* Status Banner */}
      {!isReady && (
        <div className="bg-status-busy/20 border border-status-busy/50 rounded-lg p-4 text-status-busy flex items-center gap-3">
          <AlertTriangle className="w-5 h-5" />
          <span>Execution Node is not ready. Commands are disabled until the Execution Node reaches READY state.</span>
        </div>
      )}


      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2 lg:items-stretch">
        {/* Driver Status & Selection */}
        <Panel title="Driver" icon={<Settings2 className="w-4 h-4" />} className="min-h-0 lg:flex lg:h-full lg:flex-col">
          <div className="space-y-4 lg:flex-1">

            {/* Current Driver Status */}
            <div className="flex items-center justify-between">
              <span className="text-sm text-muted-foreground">Current Driver ({activeExnodeDisplayName})</span>
              <div className="flex items-center gap-2">
                <StatusIndicator status={driverSessionActive ? 'ready' : 'offline'} size="sm" />
                <Badge variant={currentDriver === 'mock' ? 'secondary' : 'default'}>
                  {driverSessionActive ? (currentDriver || 'None') : 'Not connected'}
                </Badge>
              </div>
            </div>
            
            {compatibleDevices.length > 0 ? (
              <div className="space-y-2">
                <Label className="text-sm">Device</Label>
                {compatibleDevices.length === 1 ? (
                  <div className="text-sm font-mono">
                    {selectedDevice?.name} ({selectedDevice?.device_type})
                  </div>
                ) : (
                  <Select
                    value={selectedDeviceId != null ? String(selectedDeviceId) : undefined}
                    onValueChange={(value) => setSelectedDeviceId(Number(value))}
                  >
                    <SelectTrigger className="mt-1">
                      <SelectValue placeholder="Select device" />
                    </SelectTrigger>
                    <SelectContent>
                      {compatibleDevices.map((device) => (
                        <SelectItem key={device.id} value={String(device.id)}>
                          {device.name} ({device.device_type})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">
                No {activeExnodeDisplayName} devices linked to this PC.
              </p>
            )}

            <div>
              <Label className="text-sm">Select Driver</Label>
              <Select
                value={selectedDriver || 'auto'}
                onValueChange={setSelectedDriver}
              >
                <SelectTrigger className="mt-1">
                  <SelectValue placeholder="Auto-select from device" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">Auto (try real, fallback to mock)</SelectItem>
                  {availableDrivers.filter(Boolean).map((drv) => (
                    <SelectItem key={drv} value={drv}>
                      {drv}{drv === 'mock' ? ' (simulation)' : ' (hardware)'}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground mt-1">
                Auto: tries real driver first, falls back to mock if connection fails.
              </p>
            </div>

            <div className="flex items-center justify-between rounded-md border border-border p-3">
              <div>
                <Label className="text-sm">Simulator mode</Label>
                <p className="text-xs text-muted-foreground">
                  Executor replies with simulator status and skips physical device commands.
                </p>
              </div>
              <Switch checked={simulatorMode} onCheckedChange={setSimulatorMode} />
            </div>

            {/* Switch Driver (when already connected) */}
            {driverSessionActive && availableDrivers.length > 1 && (
              <div className="pt-2 border-t border-border">
                <Label className="text-sm">Switch to Different Driver</Label>
                <div className="flex gap-2 mt-1">
                  {availableDrivers.filter(d => d !== currentDriver).map((drv) => (
                    <Button
                      key={drv}
                      variant="outline"
                      size="sm"
                      onClick={() => switchDriverMutation.mutate(drv)}
                      disabled={anyLoading}
                    >
                      <RefreshCw className="w-3 h-3 mr-1" />
                      {drv}
                    </Button>
                  ))}
                </div>
              </div>
            )}
          </div>
        </Panel>

        {/* Connection sizes to content; Movement fills remaining column height beside Driver. */}
        <div className="flex min-h-0 flex-col gap-6 lg:h-full lg:min-h-0">
          <Panel title="Connection" icon={<Power className="w-4 h-4" />} className="shrink-0">
            <div className="space-y-4">
              <p className="text-sm text-muted-foreground">
                Connect or disconnect the Execution Node from hardware.
              </p>
              <div className="grid grid-cols-2 gap-3">
                <Button
                  onClick={() => connectMutation.mutate()}
                  disabled={anyLoading}
                  className="control-btn control-btn-primary"
                >
                  <Play className="w-4 h-4 mr-2" />
                  Connect
                </Button>
                <Button
                  onClick={() => disconnectMutation.mutate()}
                  disabled={anyLoading}
                  className="control-btn"
                >
                  <Square className="w-4 h-4 mr-2" />
                  Disconnect
                </Button>
              </div>
            </div>
          </Panel>

          <Panel
            title="Movement"
            icon={<Home className="w-4 h-4" />}
            className="flex min-h-0 flex-col lg:min-h-0 lg:flex-1"
            contentClassName="flex min-h-0 flex-col lg:flex-1"
          >
            <div className="flex min-h-0 flex-col space-y-4 lg:flex-1">
              <p className="text-sm text-muted-foreground">
                {hasHomeOperation ? 'Move device to known positions.' : 'Positioning commands for this device are exposed as unit operations below.'}
              </p>
              {hasHomeOperation ? (
                <Button
                  onClick={() => homeMutation.mutate()}
                  disabled={isDisabled || anyLoading}
                  className="w-full control-btn"
                >
                  <Home className="w-4 h-4 mr-2" />
                  Home
                </Button>
              ) : (
                <p className="text-xs text-muted-foreground">No home command for this ExNode type.</p>
              )}
            </div>
          </Panel>
        </div>

        <Panel title="Unit Operation" icon={<Zap className="w-4 h-4" />} className="lg:col-span-2">
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2 lg:items-start lg:gap-8">
            <div className="min-w-0 space-y-4">
              <p className="text-sm font-medium text-muted-foreground">Available commands</p>
              <div className="space-y-3 rounded-md border border-border p-3">
                <div className="text-sm font-medium">Primitives</div>
                <div className="flex flex-wrap gap-2">
                  {primitiveOperations.length === 0 ? (
                    <span className="text-xs text-muted-foreground">No primitive methods discovered.</span>
                  ) : (
                    primitiveOperations.map((op) => (
                      <Badge key={op.methodName} variant="outline">
                        {op.label ?? op.methodName} {op.wiredToButton ? '(button wired)' : '(not wired)'}
                      </Badge>
                    ))
                  )}
                </div>
              </div>

              <div className="space-y-3 rounded-md border border-border p-3">
                <div className="text-sm font-medium">Unit operations</div>
                <div className="flex flex-wrap gap-2">
                  {unitOperations.length === 0 ? (
                    <span className="text-xs text-muted-foreground">No unit operation methods discovered.</span>
                  ) : (
                    unitOperations.map((op) => (
                      <Badge key={op.methodName} variant="outline">
                        {op.label ?? op.methodName} {op.wiredToButton ? '(button wired)' : '(not wired)'}
                      </Badge>
                    ))
                  )}
                </div>
              </div>
            </div>

            <div className="min-w-0 space-y-4">
              <p className="text-sm font-medium text-muted-foreground">Run operation</p>
              <div>
                <Label>Select Operation</Label>
                <Select
                  value={selectedOperation}
                  onValueChange={(value) => {
                    setSelectedOperation(value);
                    const definition = OPERATION_DEFINITIONS[value];
                    const initialParams: Record<string, string | number | boolean> = {};
                    if (definition) {
                      for (const param of definition.params) {
                        initialParams[param.key] = param.defaultValue;
                      }
                    }
                    setSelectedOperationParams(initialParams);
                  }}
                >
                  <SelectTrigger className="mt-1">
                    <SelectValue placeholder="Choose an operation" />
                  </SelectTrigger>
                  <SelectContent>
                    {availableOperations.map((op) => (
                      <SelectItem key={op.methodName} value={op.methodName}>
                        {op.label ?? op.methodName} ({op.kind.replace('_', ' ')})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              {selectedOperationDefinition && (
                <div className="space-y-3 rounded-md border border-border p-3">
                  <p className="text-sm text-muted-foreground">{selectedOperationDefinition.description}</p>
                  {selectedOperationDefinition.hint && (
                    <div className="flex items-start gap-2 rounded-md border border-blue-500/20 bg-blue-500/10 p-2 text-xs text-blue-400">
                      <Info className="mt-0.5 h-4 w-4 shrink-0" />
                      <span>{selectedOperationDefinition.hint}</span>
                    </div>
                  )}
                  {selectedOperationDefinition.params.length === 0 ? (
                    <p className="text-xs text-muted-foreground">This operation has no explicit parameters.</p>
                  ) : (
                    selectedOperationDefinition.params.map((param) => (
                      <div key={param.key}>
                        {param.type === 'boolean' ? (
                          <div className="flex items-center justify-between gap-2">
                            <Label>{param.label}</Label>
                            <Switch
                              checked={Boolean(selectedOperationParams[param.key])}
                              onCheckedChange={(checked) =>
                                setSelectedOperationParams((prev) => ({
                                  ...prev,
                                  [param.key]: checked,
                                }))
                              }
                            />
                          </div>
                        ) : (
                          <>
                            <Label>{param.label}</Label>
                            <Input
                              className="mt-1"
                              type={param.type}
                              min={param.min}
                              max={param.max}
                              step={param.step}
                              value={String(selectedOperationParams[param.key] ?? '')}
                              onChange={(e) =>
                                setSelectedOperationParams((prev) => ({
                                  ...prev,
                                  [param.key]: param.type === 'number' ? Number(e.target.value) : e.target.value,
                                }))
                              }
                            />
                          </>
                        )}
                      </div>
                    ))
                  )}
                </div>
              )}

              <Button
                onClick={() => executeOperationMutation.mutate()}
                disabled={isDisabled || anyLoading || !selectedOperation}
                className="w-full control-btn control-btn-primary"
              >
                <Play className="mr-2 h-4 w-4" />
                Execute Operation
              </Button>
            </div>
          </div>
        </Panel>
      </div>
    </div>
  );
}
