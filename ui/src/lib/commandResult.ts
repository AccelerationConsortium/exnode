/**
 * Shapes returned by ExNode device command POSTs (e.g. /centrifuge/stop).
 */
export interface CommandResult {
  success: boolean;
  message?: string;
  simulator?: boolean;
  simulator_status?: string;
}

export function formatCommandMessage(data: CommandResult | undefined, fallback: string): string {
  const base = data?.message || fallback;
  if (data?.simulator) {
    return `${base} [Simulator: ${data.simulator_status || 'executor_acknowledged'}]`;
  }
  return base;
}
