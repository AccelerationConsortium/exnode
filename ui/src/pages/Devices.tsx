import { RefreshCw, Server, Wifi, WifiOff, Settings2 } from 'lucide-react';
import { Panel } from '@/components/Panel';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { useDbStatus, useDevices } from '@/hooks/useAgentStatus';
import { cn } from '@/lib/utils';

const statusColors: Record<string, string> = {
  operational: 'bg-status-ready/20 text-status-ready border-status-ready/50',
  offline: 'bg-muted text-muted-foreground border-muted',
  error: 'bg-status-error/20 text-status-error border-status-error/50',
  maintenance: 'bg-status-busy/20 text-status-busy border-status-busy/50',
};

export default function Devices() {
  const { data: dbStatus } = useDbStatus();
  const { data: devicesData, isLoading, refetch } = useDevices();

  if (!dbStatus?.connected) {
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold mb-1">Devices</h1>
          <p className="text-muted-foreground">Device registry and status</p>
        </div>
        <Panel>
          <div className="text-center py-8 text-muted-foreground">
            Database is not connected. Device registry requires a database connection.
          </div>
        </Panel>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold mb-1">Devices</h1>
          <p className="text-muted-foreground">Device registry and status</p>
        </div>
        <Button onClick={() => refetch()} variant="outline" size="sm">
          <RefreshCw className={cn('w-4 h-4 mr-2', isLoading && 'animate-spin')} />
          Refresh
        </Button>
      </div>

      {/* Discovery: IP used to find this PC */}
      {devicesData?.local_ips?.length ? (
        <Panel>
          <div className="flex items-center justify-between gap-4 flex-wrap">
            <div>
              <p className="data-label">IPs tried for discovery</p>
              <p className="text-sm font-mono mt-1">{devicesData.local_ips.join(", ")}</p>
            </div>
            <div>
              <p className="data-label">IP that matched PC in DB</p>
              <p className="text-sm font-mono mt-1">
                {devicesData.matched_ip ?? (devicesData.pc_id == null ? "None (PC not registered)" : "—")}
              </p>
            </div>
          </div>
        </Panel>
      ) : null}

      {/* Device Stats */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Total Devices</p>
              <p className="text-2xl font-semibold mt-1">
                {devicesData?.devices?.length ?? '—'}
              </p>
            </div>
            <Server className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Operational</p>
              <p className="text-2xl font-semibold mt-1 text-status-ready">
                {devicesData?.devices?.filter(d => d.status === 'operational').length ?? '—'}
              </p>
            </div>
            <Wifi className="w-8 h-8 text-status-ready" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Offline</p>
              <p className="text-2xl font-semibold mt-1">
                {devicesData?.devices?.filter(d => d.status === 'offline').length ?? '—'}
              </p>
            </div>
            <WifiOff className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Device Types</p>
              <p className="text-2xl font-semibold mt-1">
                {devicesData?.device_types?.length ?? '—'}
              </p>
            </div>
            <Settings2 className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>
      </div>

      {/* Device List */}
      <Panel title="Device Registry" icon={<Server className="w-4 h-4" />}>
        {isLoading ? (
          <div className="text-center py-8 text-muted-foreground">Loading devices...</div>
        ) : devicesData?.devices?.length === 0 ? (
          <div className="text-center py-8 space-y-2 text-muted-foreground">
            <p>
              {devicesData?.pc_id == null
                ? "Current PC not found by IP. Register this PC in device_ip_addresses (device_type='pc') or run Bootstrap in Admin."
                : "No devices linked to this PC. Add rows to pc_device_connections for this PC (or run Bootstrap in Admin)."}
            </p>
            {devicesData?.local_ips?.length ? (
              <p className="text-xs mt-2">This machine's IPs: {devicesData.local_ips.join(", ")}</p>
            ) : null}
          </div>
        ) : (
          <div className="space-y-2">
            {devicesData?.devices?.map((device) => (
              <div
                key={device.id}
                className="flex items-center gap-4 p-4 rounded-lg bg-secondary/50 border border-border hover:bg-secondary transition-colors"
              >
                <div className="flex-shrink-0">
                  <Server className="w-5 h-5 text-muted-foreground" />
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{device.name}</span>
                    <Badge variant="outline" className="text-xs font-mono">
                      {device.device_type}
                    </Badge>
                    {device.category && (
                      <Badge variant="secondary" className="text-xs">
                        {device.category}
                      </Badge>
                    )}
                  </div>
                  <div className="flex items-center gap-4 mt-1 text-xs text-muted-foreground">
                    <span>ID: {device.id}</span>
                    {device.location && <span>Location: {device.location}</span>}
                  </div>
                </div>
                <Badge className={cn('text-xs', statusColors[device.status] || statusColors.offline)}>
                  {device.status}
                </Badge>
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
