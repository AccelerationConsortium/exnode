import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/hooks/use-toast';
import { formatCommandMessage, type CommandResult } from '@/lib/commandResult';

/** Success/error toasts and cache invalidation for simple device API calls (disconnect, home, stop, etc.). */
export function useStandardDeviceMutation(
  mutationFn: () => Promise<CommandResult>,
  successMsg: string,
) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSuccess: (data: CommandResult) => {
      toast({ title: 'Success', description: formatCommandMessage(data, successMsg) });
      queryClient.invalidateQueries({ queryKey: ['agent'] });
      queryClient.invalidateQueries({ queryKey: ['centrifuge'] });
      queryClient.invalidateQueries({ queryKey: ['incubator'] });
    },
    onError: (error: Error) => {
      toast({ title: 'Error', description: error.message, variant: 'destructive' });
    },
  });
}
