import { useQuery } from '@tanstack/react-query';
import { StatusIndicator, type StatusIndicatorProps } from '@/components/StatusIndicator';
import { useAgentReady, useAgentStatus } from '@/hooks/useAgentStatus';
import { usePrimaryExnodeName } from '@/hooks/usePrimaryExnode';
import { api, type ExNodeStatusResponse } from '@/lib/api';

function fetchExnodeStatus(exnode: string): Promise<ExNodeStatusResponse> {
  switch (exnode) {
    case 'incubator':
      return api.incubatorStatus();
    default:
      return api.centrifugeStatus();
  }
}

/** Map /status init_state_text to dot color. Uses device FSM only, not GET /ready (API liveness). */
function indicatorFromInitText(
  initText: string | undefined,
  apiLiveness: boolean | undefined,
): StatusIndicatorProps['status'] {
  if (apiLiveness === false) {
    return 'offline';
  }
  if (!initText) {
    return 'offline';
  }
  const t = initText.toLowerCase();
  if (t === 'ready' || t === 'idle') {
    return 'ready';
  }
  if (t === 'running' || t === 'busy') {
    return 'busy';
  }
  if (t === 'error' || t === 'e_stop') {
    return 'error';
  }
  if (t === 'not_initialized') {
    return 'not_initialized';
  }
  if (t === 'disconnected') {
    return 'offline';
  }
  return 'offline';
}

/** Agent + device state (moved from sidebar for visibility on every page). */
export function HeaderStatus() {
  const { data: readyData } = useAgentReady();
  const { data: statusData } = useAgentStatus();
  const primaryExnode = usePrimaryExnodeName();

  // GET /status only reflects centrifuge; on Scila-only PCs use /incubator/status (etc.)
  const useExnodeStatus =
    Boolean(primaryExnode) &&
    (statusData?.init_state_text === 'not_initialized' || statusData?.exnode_type == null);

  const { data: exnodeStatus } = useQuery({
    queryKey: [primaryExnode, 'status', 'header'],
    queryFn: () => fetchExnodeStatus(primaryExnode),
    enabled: useExnodeStatus,
    refetchInterval: 3000,
    retry: false,
  });

  const stateText = useExnodeStatus && exnodeStatus?.state_text
    ? exnodeStatus.state_text.toLowerCase()
    : statusData?.init_state_text;

  const status = indicatorFromInitText(stateText, readyData?.ready);

  return (
    <div
      className="flex min-w-0 items-center gap-2.5 pl-1"
      title={`Status: ${stateText?.replace(/_/g, ' ') || 'Unknown'}`}
    >
      <StatusIndicator status={status} size="md" />
      <div className="hidden min-w-0 text-xs sm:text-sm min-[400px]:block">
        <span className="text-muted-foreground">Status: </span>
        <span className="font-medium capitalize text-foreground">
          {stateText?.replace(/_/g, ' ') || 'Unknown'}
        </span>
      </div>
    </div>
  );
}
