import { useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';
import { RefreshCw, Filter, X } from 'lucide-react';
import { DeviceListingScopeBanner } from '@/components/DeviceListingScopeBanner';
import { DeviceListingFilterSelect } from '@/components/DeviceListingFilterSelect';
import { useDeviceListingFilter } from '@/hooks/useDeviceListingFilter';
import { Panel } from '@/components/Panel';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { useDbStatus, useDbLogs, useDbTask } from '@/hooks/useAgentStatus';
import type { DbLogRow, DbLogsResponse } from '@/lib/api';
import { formatLabDateTime } from '@/lib/datetime';
import { cn } from '@/lib/utils';

const levelColors: Record<string, string> = {
  INFO: 'bg-log-info/20 text-log-info border-log-info/50',
  WARNING: 'bg-log-warning/20 text-log-warning border-log-warning/50',
  ERROR: 'bg-log-error/20 text-log-error border-log-error/50',
  DEBUG: 'bg-log-debug/20 text-log-debug border-log-debug/50',
};

function LogsFetchError({ error }: { readonly error: Error | null }) {
  return (
    <div className="text-center py-8 text-destructive text-sm">
      Could not load logs: {error instanceof Error ? error.message : String(error)}
      <p className="text-muted-foreground mt-2 text-xs">
        Request: <code className="bg-muted px-1 rounded">GET /api/db/logs</code> (proxied to the ExNode API). Check the Network tab
        and that <code className="bg-muted px-1 rounded">VITE_API_URL</code> matches your deployment.
      </p>
    </div>
  );
}

function LogsEmpty({ message }: { readonly message?: string }) {
  return (
    <div className="text-center py-8 text-muted-foreground">
      No logs found
      {message ? <p className="text-destructive text-xs mt-2">{message}</p> : null}
    </div>
  );
}

function LogsList({ logs }: { readonly logs: DbLogRow[] }) {
  return (
    <div className="space-y-2 max-h-[600px] overflow-auto">
      {logs.map((log) => (
        <div
          key={log.id}
          className="flex items-start gap-3 p-3 rounded-lg bg-secondary/50 border border-border hover:bg-secondary transition-colors"
        >
          <Badge className={cn('text-xs font-mono shrink-0', levelColors[log.level] || levelColors.INFO)}>
            {log.level}
          </Badge>
          <div className="flex-1 min-w-0">
            <p className="text-sm font-mono break-words">{log.message}</p>
            <div className="flex items-center gap-4 mt-1 text-xs text-muted-foreground">
              <span>{formatLabDateTime(log.timestamp)}</span>
              <span>{log.source}</span>
              {log.task_id != null && log.task_id !== 0 ? <span>Task #{log.task_id}</span> : null}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

function logsPanelBody(
  isLoading: boolean,
  isError: boolean,
  error: Error | null,
  logsData: DbLogsResponse | undefined,
): ReactNode {
  if (isLoading) {
    return <div className="text-center py-8 text-muted-foreground">Loading logs...</div>;
  }
  if (isError) {
    return <LogsFetchError error={error} />;
  }
  const rows = logsData?.logs ?? [];
  if (rows.length === 0) {
    const apiErr = typeof logsData?.error === 'string' ? logsData.error : undefined;
    return <LogsEmpty message={apiErr} />;
  }
  return <LogsList logs={rows} />;
}

export default function Logs() {
  const [searchParams, setSearchParams] = useSearchParams();
  const taskIdParam = searchParams.get('task_id');
  const taskId = taskIdParam ? Number.parseInt(taskIdParam, 10) : undefined;

  const [filters, setFilters] = useState({
    level: 'all',
    source: '',
    limit: 50,
  });

  const { data: dbStatus } = useDbStatus();
  const { filter: deviceFilter, setFilter: setDeviceFilter, scopeDescription, devices } =
    useDeviceListingFilter();

  const { data: logsData, isLoading, isError, error, refetch } = useDbLogs(
    {
      limit: filters.limit,
      level: filters.level === 'all' ? undefined : filters.level,
      source: filters.source || undefined,
      task_id: taskId,
    },
    deviceFilter,
  );

  const {
    data: taskDetail,
    isLoading: taskLoading,
    isError: taskError,
    refetch: refetchTask,
  } = useDbTask(taskId);

  if (!dbStatus?.connected) {
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold mb-1">Logs</h1>
          <p className="text-muted-foreground">View device and system logs</p>
        </div>
        <Panel>
          <div className="text-center py-8 text-muted-foreground">
            Database is not connected. Logs require a database connection.
          </div>
        </Panel>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold mb-1">Logs</h1>
          <p className="text-muted-foreground">View device and system logs</p>
        </div>
        <Button
          onClick={() => {
            void refetch();
            if (taskId != null) void refetchTask();
          }}
          variant="outline"
          size="sm"
        >
          <RefreshCw className={cn('w-4 h-4 mr-2', (isLoading || taskLoading) && 'animate-spin')} />
          Refresh
        </Button>
      </div>

      <DeviceListingScopeBanner description={scopeDescription} />

      {/* Filters */}
      <Panel title="Filters" icon={<Filter className="w-4 h-4" />}>
        <div className="flex flex-wrap gap-4 items-center">
          <DeviceListingFilterSelect
            value={deviceFilter}
            onValueChange={setDeviceFilter}
            devices={devices}
          />
          <div className="w-32">
            <Select value={filters.level} onValueChange={(v) => setFilters({ ...filters, level: v })}>
              <SelectTrigger>
                <SelectValue placeholder="Level" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All</SelectItem>
                <SelectItem value="INFO">INFO</SelectItem>
                <SelectItem value="WARNING">WARNING</SelectItem>
                <SelectItem value="ERROR">ERROR</SelectItem>
                <SelectItem value="DEBUG">DEBUG</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <Input
            placeholder="Task ID..."
            type="number"
            value={taskId ?? ''}
            onChange={(e) => {
              const val = e.target.value;
              if (val) {
                setSearchParams({ task_id: val });
              } else {
                setSearchParams({});
              }
            }}
            className="w-28"
          />
          <Input
            placeholder="Source filter..."
            value={filters.source}
            onChange={(e) => setFilters({ ...filters, source: e.target.value })}
            className="w-48"
          />
          <Select value={String(filters.limit)} onValueChange={(v) => setFilters({ ...filters, limit: Number(v) })}>
            <SelectTrigger className="w-24">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="25">25</SelectItem>
              <SelectItem value="50">50</SelectItem>
              <SelectItem value="100">100</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </Panel>

      {/* Log Entries */}
      <Panel>
        {logsPanelBody(isLoading, isError, error ?? null, logsData)}
        {logsData && (
          <div className="mt-4 pt-4 border-t border-border text-sm text-muted-foreground">
            Showing {logsData.logs.length} of {logsData.total} logs
            {logsData.scope ? (
              <span className="ml-2 text-xs opacity-80">(scope: {logsData.scope})</span>
            ) : null}
            {logsData.has_more ? ' (more available)' : null}
          </div>
        )}
      </Panel>
    </div>
  );
}
