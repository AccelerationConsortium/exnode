import { Activity, Cpu, HardDrive, Boxes, Server, Zap } from 'lucide-react';
import { Panel } from '@/components/Panel';
import { StatusIndicator } from '@/components/StatusIndicator';
import { useAgentReady, useAgentStatus, useAgentInfo, useDbStatus, useNodes, useDevices } from '@/hooks/useAgentStatus';

export default function Dashboard() {
  const { data: readyData, isLoading: readyLoading, error: readyError } = useAgentReady();
  const { data: statusData } = useAgentStatus();
  const { data: infoData } = useAgentInfo();
  const { data: dbStatusData } = useDbStatus();
  const { data: nodesData } = useNodes();
  const { data: devicesData } = useDevices();

  const getStatus = () => {
    if (readyError) return 'error';
    if (!readyData?.ready) return 'offline';
    if (statusData?.init_state_text === 'ready') return 'ready';
    if (statusData?.init_state_text === 'busy') return 'busy';
    if (statusData?.init_state_text === 'not_initialized') return 'not_initialized';
    return 'offline';
  };

  const status = getStatus();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold mb-1">Dashboard</h1>
        <p className="text-muted-foreground">Monitor Execution Node status and system health</p>
      </div>

      {/* Status Overview */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <Panel className={status === 'ready' ? 'glow-ready' : ''}>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">ExNode Status</p>
              <p className="text-xl font-semibold mt-1 capitalize">
                {statusData?.init_state_text?.replace('_', ' ') || 'Unknown'}
              </p>
            </div>
            <StatusIndicator status={status} size="lg" />
          </div>
        </Panel>

        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">ExNode Type</p>
              <p className="text-xl font-semibold mt-1 font-mono">
                {statusData?.exnode_type ?? '—'}
              </p>
            </div>
            <Cpu className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>

        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Active ExNodes</p>
              <p className="text-xl font-semibold mt-1">
                {nodesData?.nodes?.filter(n => n.state === 'READY' || n.state === 'RUNNING').length ?? '—'}
              </p>
            </div>
            <Boxes className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>

        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Database</p>
              <p className="text-xl font-semibold mt-1">
                {dbStatusData?.connected ? 'Connected' : 'Disabled'}
              </p>
            </div>
            <HardDrive className={`w-8 h-8 ${dbStatusData?.connected ? 'text-status-ready' : 'text-muted-foreground'}`} />
          </div>
        </Panel>
      </div>

      {/* System Stats */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Registered Devices</p>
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
              <p className="data-label">Operational Devices</p>
              <p className="text-2xl font-semibold mt-1 text-status-ready">
                {devicesData?.devices?.filter(d => d.status === 'operational').length ?? '—'}
              </p>
            </div>
            <Zap className="w-8 h-8 text-status-ready" />
          </div>
        </Panel>

        <Panel>
          <div className="flex items-center justify-between">
            <div>
              <p className="data-label">Execution Nodes</p>
              <p className="text-2xl font-semibold mt-1">
                {nodesData?.nodes?.length ?? '—'}
              </p>
            </div>
            <Boxes className="w-8 h-8 text-muted-foreground" />
          </div>
        </Panel>
      </div>

      {/* Detailed Info */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Panel title="System Information" icon={<Activity className="w-4 h-4" />}>
          <div className="space-y-3">
            <div className="flex justify-between">
              <span className="data-label">Python Version</span>
              <span className="data-value">{infoData?.python_version || '—'}</span>
            </div>
            <div className="flex justify-between">
              <span className="data-label">Architecture</span>
              <span className="data-value">{infoData?.python_bits ? `${infoData.python_bits}-bit` : '—'}</span>
            </div>
            <div className="flex justify-between">
              <span className="data-label">Platform</span>
              <span className="data-value text-xs">{infoData?.platform || '—'}</span>
            </div>
            <div className="flex justify-between">
              <span className="data-label">Agent Ready</span>
              <span className="data-value">
                {readyLoading ? 'Checking...' : readyData?.ready ? 'Yes' : 'No'}
              </span>
            </div>
          </div>
        </Panel>

        <Panel title="Last Messages" icon={<ScrollTextIcon className="w-4 h-4" />}>
          {statusData?.last_message?.length ? (
            <div className="space-y-2 max-h-40 overflow-auto">
              {statusData.last_message.map((msg, i) => (
                <p key={i} className="text-sm font-mono text-muted-foreground">{msg}</p>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">No messages</p>
          )}
        </Panel>
      </div>

      {/* Last Error */}
      {statusData?.last_error && (
        <Panel title="Last Error" icon={<AlertIcon className="w-4 h-4" />} className="border-destructive/50">
          <p className="text-sm font-mono text-destructive">{statusData.last_error}</p>
        </Panel>
      )}
    </div>
  );
}

function ScrollTextIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <path d="M8 21h12a2 2 0 0 0 2-2v-2H10v2a2 2 0 1 1-4 0V5a2 2 0 1 0-4 0v3h4" />
      <path d="M19 17V5a2 2 0 0 0-2-2H4" />
      <path d="M15 8h-5" />
      <path d="M15 12h-5" />
    </svg>
  );
}

function AlertIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
      <path d="M12 9v4" />
      <path d="M12 17h.01" />
    </svg>
  );
}
