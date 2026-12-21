import { ShieldOff, Square } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { useEStopCommand } from '@/contexts/EStopCommandContext';
import { exnodeLabel, isExnodeName } from '@/lib/exnodeTargets';
import { useSimulatorMode } from '@/contexts/SimulatorModeContext';
import { useToast } from '@/hooks/use-toast';
import { formatCommandMessage, type CommandResult } from '@/lib/commandResult';
import { api, type ExNodeCommandResponse } from '@/lib/api';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, type ReactNode } from 'react';

/** POST …/command returns 200 with success:false for handled failures — surface as mutation error. */
function ensureCommandOk(data: ExNodeCommandResponse | undefined, context: string): void {
  if (data == null) {
    throw new Error(`${context}: empty response from API`);
  }
  if (data.success === false) {
    throw new Error(data.message?.trim() || `${context} was rejected`);
  }
}

/**
 * Header P0 control: E-stop for the ExNode connected on this node, then the same
 * control becomes release until the latch is cleared (persisted in sessionStorage).
 *
 * The target is the CONNECTED ExNode, not the one selected on Controls. One ExNode
 * runs per PC, but every node mounts every router, and the Controls selection
 * persists in sessionStorage — so aiming at the selection meant you could pick
 * Centrifuge, navigate away while the incubator was the live device, hit E-stop, and get
 * a success toast for a call that reached nothing. GET /status reports which type
 * actually holds a driver; the Controls selection is only the fallback for when
 * that endpoint cannot be reached.
 */
export function HeaderEmergencyStop() {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [simulatorMode] = useSimulatorMode();
  const { commandTarget, latchTarget, setLatchTarget } = useEStopCommand();

  const { data: nodeStatus } = useQuery({
    queryKey: ['agent', 'status', 'estop-target'],
    queryFn: () => api.status(),
    refetchInterval: 5000,
    retry: false,
  });

  const liveTarget: string | null = isExnodeName(nodeStatus?.exnode_type)
    ? nodeStatus.exnode_type
    : null;

  /** The ExNode this press will actually reach. */
  const target = liveTarget ?? commandTarget;

  /** Latch applies only to the ExNode this control is currently aimed at. */
  const activeLatchTarget = latchTarget != null && latchTarget === target ? latchTarget : null;

  const { data: latchStatus } = useQuery({
    queryKey: [activeLatchTarget, 'status', 'estop-latch'],
    queryFn: () => api.exnodeStatus(activeLatchTarget!),
    enabled: activeLatchTarget != null,
    refetchInterval: 5000,
    retry: false,
  });

  useEffect(() => {
    if (activeLatchTarget == null) return;
    if (latchStatus && latchStatus.state_text !== 'E_STOP') {
      setLatchTarget(null);
    }
  }, [activeLatchTarget, latchStatus, setLatchTarget]);

  const stopMutation = useMutation({
    mutationFn: async (target: string) => {
      const data = await api.exnodeStop(target, { simulator: simulatorMode });
      ensureCommandOk(data, `${exnodeLabel(target)} E-stop`);
      return data;
    },
    onSuccess: (data: CommandResult, target) => {
      toast({
        title: 'Emergency stop',
        description: formatCommandMessage(data, `${exnodeLabel(target)}: operation stopped`),
      });
      setLatchTarget(target);
      queryClient.invalidateQueries({ queryKey: ['agent'] });
      queryClient.invalidateQueries({ queryKey: [target] });
    },
    onError: (error: Error) => {
      toast({ title: 'E-stop failed', description: error.message, variant: 'destructive' });
    },
  });

  const releaseMutation = useMutation({
    mutationFn: async (target: string) => {
      const data = await api.exnodeReleaseEStop(target, { simulator: simulatorMode });
      ensureCommandOk(data, `${exnodeLabel(target)} release`);
      return data;
    },
    onSuccess: (data: CommandResult, target) => {
      toast({
        title: 'E-stop released',
        description: formatCommandMessage(data, `${exnodeLabel(target)}: latch cleared — use Connect or switch driver.`),
      });
      setLatchTarget(null);
      queryClient.invalidateQueries({ queryKey: ['agent'] });
      queryClient.invalidateQueries({ queryKey: [target] });
    },
    onError: (error: Error) => {
      toast({ title: 'Release failed', description: error.message, variant: 'destructive' });
    },
  });

  const latched =
    activeLatchTarget != null &&
    (latchStatus == null || latchStatus.state_text === 'E_STOP');

  let tooltip: ReactNode;
  let ariaLabel: string;
  if (latched && activeLatchTarget) {
    tooltip = (
      <p>
        Clear the software emergency latch for <strong>{exnodeLabel(activeLatchTarget)}</strong> (drops
        the driver session). Then use <strong>Connect</strong> or <strong>Switch driver</strong> on
        Controls.
      </p>
    );
    ariaLabel = `Release emergency stop latch for ${exnodeLabel(activeLatchTarget)}`;
  } else if (target) {
    tooltip = (
      <p>
        P0 emergency stop for <strong>{exnodeLabel(target)}</strong>
        {liveTarget ? ' (the ExNode connected on this node)' : ' (selected on Controls — this node reports no connected ExNode)'}
        . The button will switch to <strong>RELEASE</strong> until you clear the latch.
      </p>
    );
    ariaLabel = `Emergency stop ${exnodeLabel(target)}`;
  } else {
    tooltip = (
      <p>
        No ExNode is connected on this node, so there is no motion to stop. The button stays
        available: press it to confirm, or <strong>Connect</strong> on the Controls page.
      </p>
    );
    ariaLabel = 'Emergency stop (no ExNode connected)';
  }

  const onClick = () => {
    if (latched && activeLatchTarget) {
      releaseMutation.mutate(activeLatchTarget);
      return;
    }
    if (target) {
      stopMutation.mutate(target);
      return;
    }
    // Never silently do nothing: a control that looks armed and isn't is worse
    // than one that says so. With no driver anywhere on this node there is no
    // hardware a stop could reach — every service's stop is a software no-op
    // without one — so saying so loses nothing.
    toast({
      title: 'No ExNode connected',
      description:
        'Nothing on this node holds a driver, so there is no motion to stop. Connect on the Controls page first.',
      variant: 'destructive',
    });
  };

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex">
          <Button
            type="button"
            variant={latched ? 'secondary' : 'destructive'}
            size="sm"
            className="h-9 shrink-0 gap-1.5 px-2.5 font-semibold sm:px-3"
            onClick={onClick}
            // Deliberately never disabled — not on "nothing selected", not while a
            // request is in flight. A P0 control the operator has to configure, or
            // wait for, is not a P0 control; if the first press hangs they must be
            // able to press again. Duplicate stops are harmless: they bypass the
            // queue and are idempotent.
            // Names the device, so a screen reader announces WHICH ExNode this
            // will stop rather than just "Emergency stop". The visible label has
            // no room for it, and on a P0 control the target is the part that
            // matters most.
            aria-label={ariaLabel}
          >
            {latched ? (
              <ShieldOff className="h-3.5 w-3.5 sm:h-4 sm:w-4" aria-hidden />
            ) : (
              <Square className="h-3.5 w-3.5 sm:h-4 sm:w-4" aria-hidden />
            )}
            <span className="max-[360px]:sr-only">{latched ? 'RELEASE' : 'E-STOP'}</span>
          </Button>
        </span>
      </TooltipTrigger>
      <TooltipContent side="bottom" align="end" className="max-w-xs">
        {tooltip}
      </TooltipContent>
    </Tooltip>
  );
}
