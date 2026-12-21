import { useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { RefreshCw, Filter, Clock, CheckCircle, XCircle, Loader2, FileText, ChevronDown, Ban } from 'lucide-react';
import { DeviceListingScopeBanner } from '@/components/DeviceListingScopeBanner';
import { DeviceListingFilterSelect } from '@/components/DeviceListingFilterSelect';
import { useDeviceListingFilter } from '@/hooks/useDeviceListingFilter';
import { Panel } from '@/components/Panel';
import { TaskOutputs } from '@/components/TaskOutputs';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { useDbStatus, useDbTasks } from '@/hooks/useAgentStatus';
import { api } from '@/lib/api';
import { formatLabDateTime } from '@/lib/datetime';
import { cn } from '@/lib/utils';

type TaskRow = {
  id: number;
  name: string;
  type: string;
  status: string;
  source: string;
  created_at: string;
  error_message?: string | null;
  result?: Record<string, unknown> | null;
};

const statusConfig: Record<string, { icon: React.ElementType; class: string }> = {
  pending: { icon: Clock, class: 'bg-status-busy/20 text-status-busy border-status-busy/50' },
  running: { icon: Loader2, class: 'bg-primary/20 text-primary border-primary/50' },
  completed: { icon: CheckCircle, class: 'bg-status-ready/20 text-status-ready border-status-ready/50' },
  failed: { icon: XCircle, class: 'bg-status-error/20 text-status-error border-status-error/50' },
  cancelled: { icon: Ban, class: 'bg-muted text-muted-foreground border-border' },
};

const statusTransitions: Record<string, string[]> = {
  pending: ['running', 'cancelled'],
  running: ['completed', 'failed', 'cancelled'],
  completed: ['running', 'failed', 'cancelled'],
  failed: ['pending'],
  cancelled: ['pending'],
};

export default function Tasks() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [filters, setFilters] = useState({
    status: 'all',
    limit: 50,
  });
  const [updatingTaskId, setUpdatingTaskId] = useState<number | null>(null);
  const [failDialog, setFailDialog] = useState<{ taskId: number; taskName: string } | null>(null);
  const [failErrorMessage, setFailErrorMessage] = useState('');

  const { data: dbStatus } = useDbStatus();
  const { filter: deviceFilter, setFilter: setDeviceFilter, scopeDescription, devices } =
    useDeviceListingFilter();

  const { data: tasksData, isLoading, isError, error, refetch } = useDbTasks(
    {
      limit: filters.limit,
      status: filters.status === 'all' ? undefined : filters.status,
    },
    deviceFilter,
  );

  const handleStatusUpdate = async (
    taskId: number,
    newStatus: string,
    opts?: { error_message?: string },
  ) => {
    setUpdatingTaskId(taskId);
    try {
      const body: { status: string; error_message?: string } = { status: newStatus };
      const msg = opts?.error_message?.trim();
      if (msg) {
        body.error_message = msg;
      }
      await api.dbUpdateTaskStatus(taskId, body);
      void queryClient.invalidateQueries({ queryKey: ['db', 'logs'] });
      void queryClient.invalidateQueries({ queryKey: ['db', 'tasks'] });
      void queryClient.invalidateQueries({ queryKey: ['db', 'task', taskId] });
      refetch();
    } catch (e) {
      console.error('Failed to update task status:', e);
    } finally {
      setUpdatingTaskId(null);
    }
  };

  const confirmMarkFailed = async () => {
    if (!failDialog) return;
    await handleStatusUpdate(failDialog.taskId, 'failed', { error_message: failErrorMessage });
    setFailDialog(null);
    setFailErrorMessage('');
  };

  if (!dbStatus?.connected) {
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold mb-1">Tasks</h1>
          <p className="text-muted-foreground">View and manage device tasks</p>
        </div>
        <Panel>
          <div className="text-center py-8 text-muted-foreground">
            Database is not connected. Tasks require a database connection.
          </div>
        </Panel>
      </div>
    );
  }

  let taskListMain: ReactNode;
  if (isLoading) {
    taskListMain = <div className="text-center py-8 text-muted-foreground">Loading tasks...</div>;
  } else if (isError) {
    taskListMain = (
      <div className="text-center py-8 text-destructive text-sm">
        Could not load tasks: {error instanceof Error ? error.message : String(error)}
      </div>
    );
  } else if (!tasksData?.tasks?.length) {
    taskListMain = <div className="text-center py-8 text-muted-foreground">No tasks found</div>;
  } else {
    taskListMain = (
      <div className="space-y-2">
        {tasksData?.tasks?.map((raw) => {
          const task = raw as TaskRow;
          const config = statusConfig[task.status] || statusConfig.pending;
          const Icon = config.icon;
          return (
            <div
              key={task.id}
              className="flex items-center gap-4 p-4 rounded-lg bg-secondary/50 border border-border hover:bg-secondary transition-colors"
            >
              <div className="flex-shrink-0">
                <Icon className={cn('w-5 h-5', task.status === 'running' && 'animate-spin')} />
              </div>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{task.name}</span>
                  <Badge variant="outline" className="text-xs font-mono">
                    {task.type}
                  </Badge>
                </div>
                <div className="flex items-center gap-4 mt-1 text-xs text-muted-foreground">
                  <span>ID: {task.id}</span>
                  <span>Source: {task.source}</span>
                  <span>{formatLabDateTime(task.created_at)}</span>
                </div>
                {task.status === 'failed' && task.error_message ? (
                  <p className="mt-2 text-xs text-status-error whitespace-pre-wrap break-words border-l-2 border-status-error/50 pl-2">
                    {task.error_message}
                  </p>
                ) : null}
                <TaskOutputs result={task.result} />
              </div>
              <Button
                variant="ghost"
                size="sm"
                className="text-xs text-muted-foreground hover:text-foreground"
                onClick={() => navigate(`/logs?task_id=${task.id}`)}
              >
                <FileText className="w-3.5 h-3.5 mr-1" />
                Logs
              </Button>
              {statusTransitions[task.status]?.length > 0 ? (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button className="flex items-center gap-1 cursor-pointer">
                      <Badge className={cn('text-xs', config.class)}>
                        {updatingTaskId === task.id ? (
                          <Loader2 className="w-3 h-3 animate-spin mr-1" />
                        ) : null}
                        {task.status}
                        <ChevronDown className="w-3 h-3 ml-1" />
                      </Badge>
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    {statusTransitions[task.status].map((s: string) => {
                      const targetConfig = statusConfig[s] || statusConfig.pending;
                      const TargetIcon = targetConfig.icon;
                      return (
                        <DropdownMenuItem
                          key={s}
                          onClick={() => {
                            if (s === 'failed') {
                              setFailDialog({ taskId: task.id, taskName: task.name });
                              setFailErrorMessage('');
                            } else {
                              void handleStatusUpdate(task.id, s);
                            }
                          }}
                        >
                          <TargetIcon className="w-3.5 h-3.5 mr-2" />
                          Mark as {s}
                        </DropdownMenuItem>
                      );
                    })}
                  </DropdownMenuContent>
                </DropdownMenu>
              ) : (
                <Badge className={cn('text-xs', config.class)}>{task.status}</Badge>
              )}
            </div>
          );
        })}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <Dialog
        open={!!failDialog}
        onOpenChange={(open) => {
          if (!open) {
            setFailDialog(null);
            setFailErrorMessage('');
          }
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>
              {failDialog ? `Mark "${failDialog.taskName}" as failed` : 'Mark task as failed'}
            </DialogTitle>
            <DialogDescription>
              Enter an optional error message for the task.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label htmlFor="task-fail-message">Error message</Label>
            <Textarea
              id="task-fail-message"
              placeholder="Describe what went wrong…"
              value={failErrorMessage}
              onChange={(e) => setFailErrorMessage(e.target.value)}
              rows={4}
              className="resize-y"
            />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setFailDialog(null)}>
              Cancel
            </Button>
            <Button type="button" variant="destructive" onClick={() => void confirmMarkFailed()}>
              Mark as failed
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold mb-1">Tasks</h1>
          <p className="text-muted-foreground">View and manage device tasks</p>
        </div>
        <Button onClick={() => refetch()} variant="outline" size="sm">
          <RefreshCw className={cn('w-4 h-4 mr-2', isLoading && 'animate-spin')} />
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
          <div className="w-36">
            <Select value={filters.status} onValueChange={(v) => setFilters({ ...filters, status: v })}>
              <SelectTrigger>
                <SelectValue placeholder="Status" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All</SelectItem>
                <SelectItem value="pending">Pending</SelectItem>
                <SelectItem value="running">Running</SelectItem>
                <SelectItem value="completed">Completed</SelectItem>
                <SelectItem value="failed">Failed</SelectItem>
              </SelectContent>
            </Select>
          </div>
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

      {/* Task List */}
      <Panel>
        {taskListMain}
        {tasksData && (
          <div className="mt-4 pt-4 border-t border-border text-sm text-muted-foreground">
            Showing {tasksData.tasks.length} of {tasksData.total} tasks
            {tasksData.has_more && ' (more available)'}
          </div>
        )}
      </Panel>
    </div>
  );
}
