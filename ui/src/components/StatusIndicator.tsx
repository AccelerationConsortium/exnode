import { cn } from '@/lib/utils';

export interface StatusIndicatorProps {
  status: 'ready' | 'busy' | 'error' | 'offline' | 'not_initialized';
  size?: 'sm' | 'md' | 'lg';
  showLabel?: boolean;
}

const statusConfig = {
  ready: { class: 'status-ready', label: 'Ready' },
  busy: { class: 'status-busy', label: 'Busy' },
  error: { class: 'status-error', label: 'Error' },
  offline: { class: 'status-offline', label: 'Offline' },
  not_initialized: { class: 'status-offline', label: 'Not Initialized' },
};

const sizeClasses = {
  sm: 'w-2 h-2',
  md: 'w-3 h-3',
  lg: 'w-4 h-4',
};

export function StatusIndicator({ status, size = 'md', showLabel = false }: StatusIndicatorProps) {
  const config = statusConfig[status] || statusConfig.offline;

  return (
    <div className="flex items-center gap-2">
      <div className={cn('status-indicator', config.class, sizeClasses[size])} />
      {showLabel && (
        <span className="text-sm font-medium">{config.label}</span>
      )}
    </div>
  );
}
