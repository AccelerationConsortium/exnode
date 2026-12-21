import { useMemo, useState } from 'react';
import { RefreshCw, Box, Package, MapPin, Pencil, Check, X } from 'lucide-react';
import { Panel } from '@/components/Panel';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { DeviceListingScopeBanner } from '@/components/DeviceListingScopeBanner';
import { DeviceListingFilterSelect } from '@/components/DeviceListingFilterSelect';
import { PlatePicker } from '@/components/PlatePicker';
import { useQuery } from '@tanstack/react-query';
import { useDbStatus, useResources, useConnectedExnodeSessions } from '@/hooks/useAgentStatus';
import { useDeviceListingFilter } from '@/hooks/useDeviceListingFilter';
import { dbCategoryToExnodeName } from '@/lib/exnodeTypes';
import { cn } from '@/lib/utils';
import { api } from '@/lib/api';

/** Enough to cover the slots on a page without a request per slot. A plate
 *  outside this window falls back to its bare id rather than a wrong name. */
const PLATE_LOOKUP_LIMIT = 500;

const statusColors: Record<string, string> = {
  available: 'bg-status-ready/20 text-status-ready border-status-ready/50',
  occupied: 'bg-status-busy/20 text-status-busy border-status-busy/50',
  reserved: 'bg-primary/20 text-primary border-primary/50',
  maintenance: 'bg-muted text-muted-foreground border-muted',
  disabled: 'bg-muted text-muted-foreground border-muted',
};

export default function Resources() {
  const { data: dbStatus } = useDbStatus();
  const { filter: deviceFilter, setFilter: setDeviceFilter, scopeDescription, devices } =
    useDeviceListingFilter();
  const { data: resourcesData, isLoading, refetch } = useResources(deviceFilter);
  // Slots store a plate ID and nothing else about the plate. Rather than copy
  // the labware onto the slot -- which is that copy going stale -- the page
  // reads it back off the plate each time. One request, not one per slot.
  const { data: platesData } = useQuery({
    queryKey: ['db', 'plates', 'resources-lookup'],
    queryFn: () => api.plates(false, '', PLATE_LOOKUP_LIMIT),
    staleTime: 60_000,
  });
  const platesById = useMemo(
    () => new Map((platesData?.plates ?? []).map((p) => [p.id, p])),
    [platesData],
  );
  /** "GFP timecourse · 96 well plate", or just "#73" for a plate outside the
   *  window. Never a wrong name -- only less of one. */
  function describePlate(id: number): string {
    const plate = platesById.get(id);
    if (!plate) return `#${id}`;
    const labware = plate.labware_name ?? (plate.wells_count ? `${plate.wells_count}-well` : null);
    return labware ? `${plate.name} · ${labware}` : plate.name;
  }
  const { connected: connectedSessions } = useConnectedExnodeSessions();
  const deviceConnected = connectedSessions.length > 0;
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editOccupied, setEditOccupied] = useState(false);
  const [editPlateId, setEditPlateId] = useState('');
  const [editBarcode, setEditBarcode] = useState('');
  const [saving, setSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  function startEdit(location: { id: number; status: string; plate_id?: number | null; plate_barcode?: string | null }) {
    setEditingId(location.id);
    setEditOccupied(location.status === 'occupied');
    setEditPlateId(location.plate_id != null ? String(location.plate_id) : '');
    setEditBarcode(location.plate_barcode ?? '');
  }

  function cancelEdit() {
    setEditingId(null);
  }

  function startEditWithClear(location: { id: number; status: string; plate_id?: number | null }) {
    setEditError(null);
    startEdit(location);
  }

  async function saveEdit(
    locationName: string | undefined,
    deviceCategory: string | null | undefined,
  ) {
    if (editingId == null || !locationName) return;
    const exnodeType = dbCategoryToExnodeName(deviceCategory);
    if (!exnodeType) {
      setEditError('Unknown device category for this location');
      return;
    }
    if (!deviceConnected) {
      setEditError('No device connected — connect on Controls first');
      return;
    }
    setSaving(true);
    setEditError(null);
    try {
      const result = await api.forceSetResource(exnodeType, {
        resource_name: locationName,
        is_occupied: editOccupied,
        occupied_by: editOccupied && editPlateId ? parseInt(editPlateId, 10) : null,
        plate_barcode: editOccupied && editBarcode ? editBarcode : null,
      });
      if (!result.success) {
        setEditError(result.message || 'Update failed');
        return;
      }
      setEditingId(null);
      refetch();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setEditError(msg);
      console.error('Failed to update resource:', err);
    } finally {
      setSaving(false);
    }
  }

  if (!dbStatus?.connected) {
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold mb-1">Resources</h1>
          <p className="text-muted-foreground">Storage locations and resource tracking</p>
        </div>
        <Panel>
          <div className="text-center py-8 text-muted-foreground">
            Database is not connected. Resource view requires a database connection.
          </div>
        </Panel>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold mb-1">Resources</h1>
          <p className="text-muted-foreground">Storage locations and resource tracking</p>
        </div>
        <Button onClick={() => refetch()} variant="outline" size="sm">
          <RefreshCw className={cn('w-4 h-4 mr-2', isLoading && 'animate-spin')} />
          Refresh
        </Button>
      </div>

      {/* Resource Stats */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Total Locations</p>
              <p className="text-2xl font-semibold mt-1">
                {resourcesData?.locations?.length ?? '—'}
              </p>
            </div>
            <MapPin className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Available</p>
              <p className="text-2xl font-semibold mt-1 text-status-ready">
                {resourcesData?.locations?.filter(l => l.status === 'available').length ?? '—'}
              </p>
            </div>
            <Box className="w-8 h-8 text-status-ready" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Occupied</p>
              <p className="text-2xl font-semibold mt-1 text-status-busy">
                {resourcesData?.locations?.filter(l => l.status === 'occupied').length ?? '—'}
              </p>
            </div>
            <Package className="w-8 h-8 text-status-busy" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Devices with Storage</p>
              <p className="text-2xl font-semibold mt-1">
                {resourcesData?.devices_with_storage ?? '—'}
              </p>
            </div>
            <MapPin className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>
      </div>

      <DeviceListingScopeBanner description={scopeDescription} />

      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm text-muted-foreground">Device scope</span>
        <DeviceListingFilterSelect
          value={deviceFilter}
          onValueChange={setDeviceFilter}
          devices={devices}
        />
      </div>

      {/* Storage Locations */}
      <Panel title="Storage Locations" icon={<Box className="w-4 h-4" />}>
        {isLoading ? (
          <div className="text-center py-8 text-muted-foreground">Loading resources...</div>
        ) : resourcesData?.locations?.length === 0 ? (
          <div className="text-center py-8 text-muted-foreground">
            {deviceConnected
              ? 'No storage locations for the connected device. Run the device bootstrap SQL or connect with a device_id that has storage_locations rows.'
              : 'No storage locations in the database.'}
          </div>
        ) : (
          <div className="space-y-2">
            {resourcesData?.locations?.map((location) => (
              <div
                key={location.id}
                className="flex items-center gap-4 p-4 rounded-lg bg-secondary/50 border border-border hover:bg-secondary transition-colors"
              >
                <div className="flex-shrink-0">
                  {location.status === 'occupied' ? (
                    <Package className="w-5 h-5 text-status-busy" />
                  ) : (
                    <Box className="w-5 h-5 text-muted-foreground" />
                  )}
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">
                      {location.location_name || `Location ${location.location_number}`}
                    </span>
                    <Badge variant="outline" className="text-xs font-mono">
                      #{location.location_number}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-4 mt-1 text-xs text-muted-foreground">
                    <span>Device: {location.device_name}</span>
                    <span>Capacity: {location.capacity}</span>
                    {location.plate_id && (
                      <span className="text-primary">
                        Plate: {describePlate(location.plate_id)}
                      </span>
                    )}
                    {/* Returned by /db/resources since it was written, and never
                        rendered -- so a barcode recorded against a slot was only
                        visible by querying the database directly. */}
                    {location.plate_barcode && (
                      <span className="text-primary font-mono">
                        Barcode: {location.plate_barcode}
                      </span>
                    )}
                    {location.labware_type && (
                      <span className="text-primary">
                        Type: {location.labware_type}
                        {location.stored_with_lid ? ' (lidded)' : ''}
                      </span>
                    )}
                    {location.reserved_plate_id && (
                      <span className="text-primary">
                        Reserved for: {describePlate(location.reserved_plate_id)}
                      </span>
                    )}
                  </div>
                </div>

                {editingId === location.id ? (
                  <div className="flex items-center gap-2">
                    <Select value={editOccupied ? 'occupied' : 'available'} onValueChange={(v) => setEditOccupied(v === 'occupied')}>
                      <SelectTrigger className="w-32 h-8 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="available">available</SelectItem>
                        <SelectItem value="occupied">occupied</SelectItem>
                      </SelectContent>
                    </Select>
                    {editOccupied && (
                      <>
                        {/* One control, not two. The barcode belongs to the
                            plate, so it comes from the chosen row rather than
                            being retyped beside it -- two fields that can
                            disagree about one plate is how a slot ends up
                            labelled with somebody else's barcode. */}
                        <PlatePicker
                          value={editPlateId}
                          onChange={(id, plate) => {
                            setEditPlateId(id);
                            setEditBarcode(plate?.barcode ?? '');
                          }}
                          className="w-56 h-8 text-xs"
                        />
                      </>
                    )}
                    <Button variant="ghost" size="sm" className="h-8 w-8 p-0" onClick={() => saveEdit(location.location_name, location.device_category)} disabled={saving}>
                      <Check className="w-4 h-4 text-status-ready" />
                    </Button>
                    <Button variant="ghost" size="sm" className="h-8 w-8 p-0" onClick={cancelEdit} disabled={saving}>
                      <X className="w-4 h-4 text-muted-foreground" />
                    </Button>
                    {editError && (
                      <span className="text-xs text-destructive">{editError}</span>
                    )}
                  </div>
                ) : (
                  <div className="flex items-center gap-2">
                    <Badge className={cn('text-xs', statusColors[location.status] || statusColors.available)}>
                      {location.status}
                    </Badge>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-8 w-8 p-0"
                      disabled={!deviceConnected}
                      title={deviceConnected ? 'Edit resource' : 'Connect to device first'}
                      onClick={() => startEditWithClear(location)}
                    >
                      <Pencil className={cn('w-3.5 h-3.5', deviceConnected ? 'text-muted-foreground' : 'text-muted-foreground/30')} />
                    </Button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
