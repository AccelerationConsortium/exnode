import { RefreshCw, Boxes, Cpu, Activity, AlertCircle } from 'lucide-react';
import { Panel } from '@/components/Panel';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { StatusIndicator } from '@/components/StatusIndicator';
import { useDbStatus, useNodes } from '@/hooks/useAgentStatus';
import { cn } from '@/lib/utils';

const stateColors: Record<string, string> = {
  DISCONNECTED: 'bg-muted text-muted-foreground border-muted',
  IDLE: 'bg-status-busy/20 text-status-busy border-status-busy/50',
  READY: 'bg-status-ready/20 text-status-ready border-status-ready/50',
  RUNNING: 'bg-primary/20 text-primary border-primary/50',
  ERROR: 'bg-status-error/20 text-status-error border-status-error/50',
  E_STOP: 'bg-destructive/20 text-destructive border-destructive/50',
};

const stateToStatus = (state: string): 'ready' | 'busy' | 'error' | 'offline' | 'not_initialized' => {
  switch (state) {
    case 'READY': return 'ready';
    case 'RUNNING': return 'busy';
    case 'ERROR':
    case 'E_STOP': return 'error';
    case 'IDLE': return 'not_initialized';
    default: return 'offline';
  }
};

export default function Nodes() {
  const { data: dbStatus } = useDbStatus();
  const { data: nodesData, isLoading, refetch } = useNodes();

  if (!dbStatus?.connected) {
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold mb-1">Execution Nodes</h1>
          <p className="text-muted-foreground">Monitor Execution Node instances and states</p>
        </div>
        <Panel>
          <div className="text-center py-8 text-muted-foreground">
            Database is not connected. Execution Node view requires a database connection.
          </div>
        </Panel>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold mb-1">Execution Nodes</h1>
          <p className="text-muted-foreground">Monitor Execution Node instances and states</p>
        </div>
        <Button onClick={() => refetch()} variant="outline" size="sm">
          <RefreshCw className={cn('w-4 h-4 mr-2', isLoading && 'animate-spin')} />
          Refresh
        </Button>
      </div>

      {/* ExNode Stats */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Total ExNodes</p>
              <p className="text-2xl font-semibold mt-1">
                {nodesData?.nodes?.length ?? '—'}
              </p>
            </div>
            <Boxes className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Ready</p>
              <p className="text-2xl font-semibold mt-1 text-status-ready">
                {nodesData?.nodes?.filter((n) => n.state === 'READY').length ?? '—'}
              </p>
            </div>
            <Activity className="w-8 h-8 text-status-ready" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Running</p>
              <p className="text-2xl font-semibold mt-1 text-primary">
                {nodesData?.nodes?.filter((n) => n.state === 'RUNNING').length ?? '—'}
              </p>
            </div>
            <Cpu className="w-8 h-8 text-primary" />
          </div>
        </Panel>
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Errors</p>
              <p className="text-2xl font-semibold mt-1 text-status-error">
                {nodesData?.nodes?.filter((n) => n.state === 'ERROR' || n.state === 'E_STOP').length ?? '—'}
              </p>
            </div>
            <AlertCircle className="w-8 h-8 text-status-error" />
          </div>
        </Panel>
      </div>

      {/* Execution State Reference */}
      <Panel title="Execution States" icon={<Activity className="w-4 h-4" />}>
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2 text-sm">
          <div className="flex items-center gap-2">
            <StatusIndicator status="offline" size="sm" />
            <span>DISCONNECTED</span>
          </div>
          <div className="flex items-center gap-2">
            <StatusIndicator status="not_initialized" size="sm" />
            <span>IDLE</span>
          </div>
          <div className="flex items-center gap-2">
            <StatusIndicator status="ready" size="sm" />
            <span>READY</span>
          </div>
          <div className="flex items-center gap-2">
            <StatusIndicator status="busy" size="sm" />
            <span>RUNNING</span>
          </div>
          <div className="flex items-center gap-2">
            <StatusIndicator status="error" size="sm" />
            <span>ERROR</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-2 h-2 rounded-full bg-destructive" />
            <span>E_STOP</span>
          </div>
        </div>
      </Panel>

      {/* ExNode List */}
      <Panel title="ExNode Instances" icon={<Boxes className="w-4 h-4" />}>
        {isLoading ? (
          <div className="text-center py-8 text-muted-foreground">Loading ExNodes...</div>
        ) : nodesData?.nodes?.length === 0 ? (
          <div className="text-center py-8 text-muted-foreground">
            No Execution Nodes found. ExNodes are derived from device-to-PC connections in the database.
          </div>
        ) : (
          <div className="space-y-3">
            {nodesData?.nodes?.map((node) => (
              <div
                key={node.id}
                className="p-4 rounded-lg bg-secondary/50 border border-border hover:bg-secondary transition-colors"
              >
                <div className="flex items-center justify-between mb-3">
                  <div className="flex items-center gap-3">
                    <StatusIndicator status={stateToStatus(node.state)} size="md" />
                    <div>
                      <span className="font-medium">{node.type || node.category}</span>
                      <p className="text-xs text-muted-foreground font-mono">
                        {node.id ?? '—'}
                      </p>
                    </div>
                  </div>
                  <Badge className={cn('text-xs', stateColors[node.state] || stateColors.DISCONNECTED)}>
                    {node.state}
                  </Badge>
                </div>

                <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
                  <div>
                    <span className="text-muted-foreground">Name:</span>
                    <span className="ml-2 font-mono">{node.name}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Status:</span>
                    <span className="ml-2">{node.status}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Type:</span>
                    <span className="ml-2">{node.type}</span>
                  </div>
                  {node.category && (
                    <div>
                      <span className="text-muted-foreground">Category:</span>
                      <span className="ml-2">{node.category}</span>
                    </div>
                  )}
                </div>

                {node.name && (
                  <div className="mt-3 flex flex-wrap gap-1">
                    <Badge variant="outline" className="text-xs">
                      {node.name}
                    </Badge>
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
