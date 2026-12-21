import { useState, type ReactNode } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Database, Server, Network, Wrench } from 'lucide-react';
import { Panel } from '@/components/Panel';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { Badge } from '@/components/ui/badge';
import { useToast } from '@/hooks/use-toast';
import { useDbStatus, useDbDiscovery } from '@/hooks/useAgentStatus';
import { api } from '@/lib/api';
import { StatusIndicator } from '@/components/StatusIndicator';

export default function Admin() {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const { data: dbStatus, isLoading: dbLoading, isError: dbStatusError, error: dbStatusErr } = useDbStatus();
  const { data: discovery } = useDbDiscovery();

  const [bootstrapParams, setBootstrapParams] = useState({
    pc_name: 'local-pc',
    device_name: 'Centrifuge-1',
    device_type_name: 'Centrifuge',
    set_primary: true,
  });

  const bootstrapMutation = useMutation({
    mutationFn: () => api.dbBootstrap(bootstrapParams),
    onSuccess: (data) => {
      toast({ title: 'Success', description: data.message });
      queryClient.invalidateQueries({ queryKey: ['db'] });
    },
    onError: (error: Error) => {
      toast({ title: 'Error', description: error.message, variant: 'destructive' });
    },
  });

  let databaseConnectionContent: ReactNode;
  if (dbLoading) {
    databaseConnectionContent = (
      <div className="text-muted-foreground">Checking connection...</div>
    );
  } else if (dbStatusError) {
    databaseConnectionContent = (
      <div className="space-y-4">
        <div className="p-3 bg-amber-500/20 dark:bg-amber-500/10 border border-amber-500/50 rounded-lg">
          <p className="text-sm font-medium text-amber-800 dark:text-amber-200">Cannot reach API</p>
          <p className="text-sm text-muted-foreground mt-1">
            The UI could not connect to the ExNodeFactory API. When using Docker, ensure the API is running on the host (port 8881) and listening on <code className="bg-muted px-1 rounded">0.0.0.0</code>. The container uses <code className="bg-muted px-1 rounded">host.docker.internal:8881</code> to reach the host.
          </p>
          {dbStatusErr?.message && (
            <p className="text-xs text-muted-foreground mt-2 font-mono">{dbStatusErr.message}</p>
          )}
        </div>
        <div className="flex items-center justify-between">
          <span className="data-label">Status</span>
          <StatusIndicator status="offline" size="sm" />
          <span className="text-sm">Disconnected (API unreachable)</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="data-label">Enabled</span>
          <Badge variant="secondary">Unknown</Badge>
        </div>
      </div>
    );
  } else {
    databaseConnectionContent = (
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <span className="data-label">Status</span>
          <div className="flex items-center gap-2">
            <StatusIndicator status={dbStatus?.connected ? 'ready' : 'offline'} size="sm" />
            <span className="text-sm">{dbStatus?.connected ? 'Connected' : 'Disconnected'}</span>
          </div>
        </div>
        <div className="flex items-center justify-between">
          <span className="data-label">Enabled</span>
          <Badge variant={dbStatus?.enabled ? 'default' : 'secondary'}>
            {dbStatus?.enabled ? 'Yes' : 'No'}
          </Badge>
        </div>
        {dbStatus?.database && (
          <div className="flex items-center justify-between">
            <span className="data-label">Database</span>
            <span className="data-value">{dbStatus.database}</span>
          </div>
        )}
        {!dbStatus?.enabled && !dbStatus?.database_url_set && (
          <div className="p-3 bg-muted/50 border border-border rounded-lg">
            <p className="text-sm text-muted-foreground">
              DATABASE_URL not set. Add it to <code className="bg-muted px-1 rounded">.env</code> and restart the API.
            </p>
          </div>
        )}
        {dbStatus?.error && (
          <div className="p-3 bg-destructive/20 border border-destructive/50 rounded-lg">
            <p className="text-sm text-destructive">{dbStatus.error}</p>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold mb-1">Admin</h1>
        <p className="text-muted-foreground">Connection settings and database management</p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Database Status */}
        <Panel title="Database Connection" icon={<Database className="w-4 h-4" />}>
          {databaseConnectionContent}
        </Panel>

        {/* Network Discovery */}
        <Panel title="Network Discovery" icon={<Network className="w-4 h-4" />}>
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <span className="data-label">Device ID</span>
              <span className="data-value font-mono">{discovery?.device_id ?? '—'}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="data-label">PC ID</span>
              <span className="data-value font-mono">{discovery?.pc_id ?? '—'}</span>
            </div>
            <div>
              <span className="data-label">Local IPs</span>
              <div className="flex flex-wrap gap-2 mt-2">
                {discovery?.local_ips?.map((ip) => (
                  <Badge key={ip} variant="outline" className="font-mono">
                    {ip}
                  </Badge>
                )) || <span className="text-muted-foreground text-sm">None detected</span>}
              </div>
            </div>
          </div>
        </Panel>

        {/* Bootstrap Local DB */}
        <Panel title="Bootstrap Local DB" icon={<Wrench className="w-4 h-4" />} className="lg:col-span-2">
          <div className="space-y-4">
            <p className="text-sm text-muted-foreground">
              Create minimal database entries for local development. This will upsert PC and device records.
            </p>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <Label>PC Name</Label>
                <Input
                  value={bootstrapParams.pc_name}
                  onChange={(e) => setBootstrapParams({ ...bootstrapParams, pc_name: e.target.value })}
                  className="mt-1"
                />
              </div>
              <div>
                <Label>Device Name</Label>
                <Input
                  value={bootstrapParams.device_name}
                  onChange={(e) => setBootstrapParams({ ...bootstrapParams, device_name: e.target.value })}
                  className="mt-1"
                />
              </div>
              <div>
                <Label>Device Type</Label>
                <Input
                  value={bootstrapParams.device_type_name}
                  onChange={(e) => setBootstrapParams({ ...bootstrapParams, device_type_name: e.target.value })}
                  className="mt-1"
                />
              </div>
              <div className="flex items-center gap-3 pt-6">
                <Switch
                  checked={bootstrapParams.set_primary}
                  onCheckedChange={(v) => setBootstrapParams({ ...bootstrapParams, set_primary: v })}
                />
                <Label>Set as Primary</Label>
              </div>
            </div>
            <Button
              onClick={() => bootstrapMutation.mutate()}
              disabled={!dbStatus?.enabled || bootstrapMutation.isPending}
              className="control-btn control-btn-primary"
            >
              <Server className="w-4 h-4 mr-2" />
              {bootstrapMutation.isPending ? 'Bootstrapping...' : 'Bootstrap Database'}
            </Button>
          </div>
        </Panel>
      </div>
    </div>
  );
}
