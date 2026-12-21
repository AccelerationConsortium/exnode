/**
 * Scila Maintenance control.
 *
 * Maintenance opens every drawer and then powers the Scila off, so the property
 * under test is that one click never sends it: the button only opens a
 * confirmation, and the request goes out from the confirm action alone. The
 * button is also hidden on machines that cannot run it, like every other
 * capability-gated control on this panel.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { IncubatorPanel } from './IncubatorPanel';
import { api } from '@/lib/api';

vi.mock('@/hooks/use-toast', () => ({ useToast: () => ({ toast: vi.fn() }) }));
vi.mock('@/contexts/SimulatorModeContext', () => ({ useSimulatorMode: () => [false, vi.fn()] }));
vi.mock('@/components/PlatePicker', () => ({ PlatePicker: () => null }));

const supported = new Set<string>();
vi.mock('./useIncubatorCapabilities', () => ({
  useIncubatorCapabilities: () => ({ supports: (op: string) => supported.has(op), known: true }),
}));

async function renderPanel(ops: string[], access: Record<string, unknown> = {}) {
  supported.clear();
  ops.forEach((op) => supported.add(op));
  vi.spyOn(api, 'incubatorAccessState').mockResolvedValue({
    connected: true,
    open_drawer_id: null,
    drawers: [],
    door_positions_known: false,
    ...access,
  } as never);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <IncubatorPanel deviceId={1} />
    </QueryClientProvider>,
  );
  // Wait for access state, so "connected" has enabled the controls.
  await screen.findByRole('button', { name: /open drawer 1/i });
}

describe('Scila maintenance control', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('is hidden on a driver that cannot run maintenance', async () => {
    await renderPanel(['open_drawer', 'close_drawer']);
    expect(screen.queryByRole('button', { name: /maintenance/i })).toBeNull();
  });

  it('asks for confirmation before sending, and sends only on confirm', async () => {
    const send = vi
      .spyOn(api, 'incubatorMaintenance')
      .mockResolvedValue({ success: true, message: 'ok' } as never);
    await renderPanel(['open_drawer', 'close_drawer', 'maintenance']);

    const trigger = screen.getByRole('button', { name: /maintenance/i });
    await vi.waitFor(() => expect((trigger as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(trigger);

    expect(await screen.findByRole('alertdialog')).toBeTruthy();
    expect(send).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /open drawers and power off/i }));
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  });

  it('sends nothing when the confirmation is cancelled', async () => {
    const send = vi.spyOn(api, 'incubatorMaintenance');
    await renderPanel(['open_drawer', 'close_drawer', 'maintenance']);

    const trigger = screen.getByRole('button', { name: /maintenance/i });
    await vi.waitFor(() => expect((trigger as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(trigger);
    fireEvent.click(await screen.findByRole('button', { name: /cancel/i }));

    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(send).not.toHaveBeenCalled();
  });

  it('opens a specific drawer from that drawer’s button', async () => {
    const send = vi
      .spyOn(api, 'incubatorOpenDrawer')
      .mockResolvedValue({ success: true, message: 'ok' } as never);
    await renderPanel(['open_drawer', 'close_drawer']);

    const open = await screen.findByRole('button', { name: 'Open drawer 3' });
    await vi.waitFor(() => expect((open as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(open);

    await vi.waitFor(() =>
      expect(send).toHaveBeenCalledWith(expect.objectContaining({ drawer_id: 3, reserved: false })),
    );
    expect(screen.queryByLabelText(/drawer \(1/i)).toBeNull();
  });

  it('shows close only on the drawer the device reports open', async () => {
    const send = vi
      .spyOn(api, 'incubatorCloseDrawer')
      .mockResolvedValue({ success: true, message: 'ok' } as never);
    await renderPanel(['open_drawer', 'close_drawer'], {
      door_positions_known: true,
      open_drawer_id: 2,
      drawers: [
        { drawer_id: 1, door_open: false },
        { drawer_id: 2, door_open: true, plate_id: 5 },
        { drawer_id: 3, door_open: false },
        { drawer_id: 4, door_open: false },
      ],
    });

    expect(await screen.findByText(/device.s door-position reading/i)).toBeTruthy();
    expect(await screen.findByRole('button', { name: 'Close drawer 2' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Open drawer 2' })).toBeNull();
    expect((screen.getByRole('button', { name: 'Open drawer 1' }) as HTMLButtonElement).disabled).toBe(
      true,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Close drawer 2' }));
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ drawer_id: 2, plate_id: 5 }));
  });

  it('after maintenance every drawer is open and any one closes by its own id', async () => {
    const send = vi
      .spyOn(api, 'incubatorCloseDrawer')
      .mockResolvedValue({ success: true, message: 'ok' } as never);
    await renderPanel(['open_drawer', 'close_drawer', 'maintenance'], {
      door_positions_known: true,
      open_drawer_id: 1,
      drawers: [1, 2, 3, 4].map((drawer_id) => ({ drawer_id, door_open: true })),
    });

    for (const id of [1, 2, 3, 4]) {
      expect(await screen.findByRole('button', { name: `Close drawer ${id}` })).toBeTruthy();
    }
    const close3 = screen.getByRole('button', { name: 'Close drawer 3' }) as HTMLButtonElement;
    expect(close3.disabled).toBe(false);
    fireEvent.click(close3);

    await vi.waitFor(() =>
      expect(send).toHaveBeenCalledWith(expect.objectContaining({ drawer_id: 3 })),
    );
  });
});
