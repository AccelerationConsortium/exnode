/**
 * Header P0 emergency stop (H-UI1, and the first real case for M-UI-TESTS).
 *
 * Two defects this locks down:
 *
 *  1. The button was disabled whenever no ExNode was selected on the Controls
 *     page. A safety control you have to configure before it works is not a
 *     safety control -- and "nothing selected" is also what you get when the
 *     status poll fails, i.e. exactly when the UI has lost track of a running device.
 *
 *  2. It targeted the Controls *selection*, not the connected device. One ExNode
 *     runs per PC, but every node mounts every router and the selection
 *     persists in sessionStorage -- so you could pick Centrifuge, navigate away
 *     while the incubator was live, press E-stop, and get a success toast for a call
 *     that reached nothing.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { TooltipProvider } from '@/components/ui/tooltip';
import { HeaderEmergencyStop } from './HeaderEmergencyStop';
import { EStopCommandProvider } from '@/contexts/EStopCommandContext';
import { api } from '@/lib/api';

const toast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({ useToast: () => ({ toast }) }));
vi.mock('@/contexts/SimulatorModeContext', () => ({ useSimulatorMode: () => [false] }));

function renderHeader() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <EStopCommandProvider>
          <HeaderEmergencyStop />
        </EStopCommandProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

const eStopButton = () => screen.getByRole('button', { name: /emergency stop/i });

/**
 * Wait for the status poll to land before acting.
 *
 * `toBeEnabled` cannot serve as the wait any more -- the button is always
 * enabled by design -- so gate on the accessible name, which now carries the
 * resolved target. Clicking before the query settles would just exercise the
 * no-target path.
 */
const buttonTargeting = (label: RegExp) =>
  screen.findByRole('button', { name: label });

/** Wait for the status query to resolve AND re-render, when the label cannot say so. */
async function settleStatusPoll() {
  await waitFor(() => expect(api.status).toHaveBeenCalled());
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

beforeEach(() => {
  toast.mockClear();
  sessionStorage.clear();
  vi.restoreAllMocks();
  vi.spyOn(api, 'exnodeStop').mockResolvedValue({ success: true, message: 'stopped' } as never);
  vi.spyOn(api, 'exnodeStatus').mockResolvedValue({ state_text: 'READY' } as never);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('header E-stop availability', () => {
  it('is enabled with nothing selected and no ExNode connected', async () => {
    vi.spyOn(api, 'status').mockResolvedValue({ exnode_type: null } as never);

    renderHeader();

    // The old build disabled the button here and told the user to go and pick
    // an ExNode first.
    await waitFor(() => expect(eStopButton()).toBeEnabled());
  });

  it('stays enabled when the status poll fails', async () => {
    // The dangerous case: a failed poll is the UI losing track, not the device
    // stopping. Disabling here would grey out E-stop while the device is running.
    vi.spyOn(api, 'status').mockRejectedValue(new Error('network down'));

    renderHeader();

    await waitFor(() => expect(eStopButton()).toBeEnabled());
  });

  it('says so rather than silently doing nothing when there is no target', async () => {
    vi.spyOn(api, 'status').mockResolvedValue({ exnode_type: null } as never);
    renderHeader();
    await waitFor(() => expect(eStopButton()).toBeEnabled());

    fireEvent.click(eStopButton());

    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: expect.stringMatching(/no exnode connected/i) }),
      ),
    );
    expect(api.exnodeStop).not.toHaveBeenCalled();
  });
});

describe('header E-stop targeting', () => {
  it('stops the ExNode the node reports as connected', async () => {
    vi.spyOn(api, 'status').mockResolvedValue({ exnode_type: 'incubator' } as never);

    renderHeader();
    fireEvent.click(await buttonTargeting(/emergency stop incubator/i));

    await waitFor(() => expect(api.exnodeStop).toHaveBeenCalledWith('incubator', expect.anything()));
  });

  it('ignores a stale Controls selection that disagrees with the live node', async () => {
    // The exact hazard: centrifuge left selected, incubator actually running.
    sessionStorage.setItem('exnodefactory:commandTarget', 'centrifuge');
    vi.spyOn(api, 'status').mockResolvedValue({ exnode_type: 'incubator' } as never);

    renderHeader();
    fireEvent.click(await buttonTargeting(/emergency stop incubator/i));

    await waitFor(() => expect(api.exnodeStop).toHaveBeenCalled());
    expect(api.exnodeStop).toHaveBeenCalledWith('incubator', expect.anything());
    expect(api.exnodeStop).not.toHaveBeenCalledWith('centrifuge', expect.anything());
  });

  it('falls back to the Controls selection when status is unreachable', async () => {
    sessionStorage.setItem('exnodefactory:commandTarget', 'centrifuge');
    vi.spyOn(api, 'status').mockRejectedValue(new Error('network down'));

    renderHeader();
    fireEvent.click(await buttonTargeting(/emergency stop centrifuge/i));

    await waitFor(() => expect(api.exnodeStop).toHaveBeenCalledWith('centrifuge', expect.anything()));
  });

  it('reaches an ExNode Type the UI has never heard of', async () => {
    // The extensibility guarantee: a newly scaffolded type must be stoppable
    // with no UI change. This name appears nowhere in the frontend.
    vi.spyOn(api, 'status').mockResolvedValue({ exnode_type: 'plate_hotel' } as never);

    renderHeader();
    fireEvent.click(await buttonTargeting(/emergency stop plate hotel/i));

    await waitFor(() =>
      expect(api.exnodeStop).toHaveBeenCalledWith('plate_hotel', expect.anything()),
    );
  });

  it('refuses a malformed exnode_type instead of building a junk URL', async () => {
    // A Controls selection is set so this has something to prove: with the name
    // rejected the press must fall back to 'incubator', and without the check it
    // would POST to /../../etc/passwd/stop. Waiting on the fallback's own label
    // also means the assertion cannot pass merely by firing before the poll lands.
    sessionStorage.setItem('exnodefactory:commandTarget', 'incubator');
    vi.spyOn(api, 'status').mockResolvedValue({ exnode_type: '../../etc/passwd' } as never);

    renderHeader();
    // Cannot gate on the label here: the fallback's label is also what renders
    // before the poll lands, so waiting for it would pass without the response
    // ever being considered. Settle the query explicitly instead.
    await settleStatusPoll();
    fireEvent.click(eStopButton());

    await waitFor(() => expect(api.exnodeStop).toHaveBeenCalledWith('incubator', expect.anything()));
    expect(api.exnodeStop).not.toHaveBeenCalledWith('../../etc/passwd', expect.anything());
  });
});
