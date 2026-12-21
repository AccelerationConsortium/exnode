/**
 * Shared plumbing for the incubator control panels.
 *
 * Every panel needs the same three things: the access-state poll, a way to turn
 * a CommandResponse into a toast, and the unknown-shaped-value cast. Each panel
 * having its own copy meant four subtly-diverging poll intervals and four
 * reporters — and the poll in particular has to be identical, because two panels
 * reading occupancy on different intervals is how a grid and the panel beside it
 * start disagreeing about which slot holds what.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/hooks/use-toast';
import { api } from '@/lib/api';
import type { ExNodeCommandResponse } from '@/lib/api';

/** Narrow an unknown API payload to an indexable record. */
export function asRecord(v: unknown): Record<string, unknown> {
  return (v as Record<string, unknown>) ?? {};
}

/** Parse a plate-id text field to a number, or null when blank/invalid. */
export function parsePlateId(v: string): number | null {
  const n = Number(v);
  return v.trim() !== '' && Number.isFinite(n) ? n : null;
}

/**
 * The incubator's access state, polled on the ONE shared interval.
 *
 * Hardware-free on the backend (cached/in-memory only), so 2s is safe. Every
 * panel uses this rather than its own query so they cannot drift apart, and the
 * shared `['incubator', 'access_state']` key means one request serves them all.
 */
export function useIncubatorAccessState(): Record<string, unknown> {
  const { data } = useQuery({
    queryKey: ['incubator', 'access_state'],
    queryFn: () => api.incubatorAccessState(),
    refetchInterval: 2000,
  });
  return asRecord(data);
}

export interface CommandReporter {
  /** Toast the result, then refresh every incubator query. */
  report: (result: ExNodeCommandResponse, fallback: string) => void;
  /** Toast a transport-level failure. */
  onError: (error: Error) => void;
}

/**
 * Turn a unit-operation result into operator feedback.
 *
 * A rejected operation comes back as HTTP 200 with `success: false` — the
 * service's capability guard and its precondition checks both answer that way,
 * so a panel that only handled thrown errors would silently swallow "this
 * machine has no drawers" and "that slot is already occupied".
 */
export function useCommandReporter(): CommandReporter {
  const { toast } = useToast();
  const queryClient = useQueryClient();

  return {
    report: (result, fallback) => {
      if (result?.success === false) {
        toast({
          title: 'Failed',
          description: result.message || fallback,
          variant: 'destructive',
        });
      } else {
        toast({ title: result?.message || fallback });
      }
      queryClient.invalidateQueries({ queryKey: ['incubator'] });
    },
    onError: (error) =>
      toast({ title: 'Error', description: error.message, variant: 'destructive' }),
  };
}

/** A mutation that reports through {@link useCommandReporter}. */
export function useReportedMutation<TArgs = void>(
  mutationFn: (args: TArgs) => Promise<ExNodeCommandResponse>,
  fallbackMessage: string,
  options: { onSuccess?: (result: ExNodeCommandResponse) => void } = {},
) {
  const { report, onError } = useCommandReporter();
  return useMutation({
    mutationFn,
    onSuccess: (result) => {
      report(result, fallbackMessage);
      options.onSuccess?.(result);
    },
    onError,
  });
}
