/**
 * Incubator connect panel: the stop controls must never be disabled.
 *
 * The panel once gated E-Stop and Release E-Stop on `isLoading`, which covers
 * connect, disconnect, stop and release. The button therefore went dead while
 * any of those was in flight: the header's E-stop would stop the device and the
 * panel's would do nothing, though both POST the same endpoint.
 *
 * The failure is silent by construction: a disabled button swallows the click,
 * so there is no request, no error and no toast. Only an assertion on the
 * enabled state can catch it, which is why this file exists.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { IncubatorControls } from './IncubatorControls';
import { api } from '@/lib/api';

vi.mock('@/hooks/use-toast', () => ({ useToast: () => ({ toast: vi.fn() }) }));
vi.mock('@/contexts/SimulatorModeContext', () => ({ useSimulatorMode: () => [false, vi.fn()] }));
vi.mock('@/hooks/useAgentStatus', () => ({
  useDevices: () => ({ data: { devices: [{ id: 1, name: 'inheco-1', device_type: 'incubator' }] } }),
  useDbDiscovery: () => ({ data: { device_id: 1 } }),
}));
vi.mock('@/components/PlatePicker', () => ({ PlatePicker: () => null }));
vi.mock('@/lib/exnodeDeviceCategories', () => ({
  filterDevicesForExnode: (devices: unknown[]) => devices,
}));

/** The drawer panel's own poll; connected so its controls are live. */
function mockAccessState() {
  vi.spyOn(api, 'incubatorAccessState').mockResolvedValue({
    connected: true,
    open_drawer_id: null,
    drawers: [],
    door_positions_known: false,
  } as never);
}

function renderControls() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <IncubatorControls />
    </QueryClientProvider>,
  );
}

describe('Incubator connect panel', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    // Connected AND faulted, so E-Stop and Release E-Stop both render.
    vi.spyOn(api, 'exnodeReady').mockResolvedValue({
      ready: true, driver_type: 'PLR_inheco', available_drivers: ['PLR_inheco', 'mock'],
    } as never);
    vi.spyOn(api, 'incubatorStatus').mockResolvedValue({ state: 'E_STOP' } as never);
    mockAccessState();
  });

  it('leaves every E-Stop enabled', async () => {
    renderControls();
    const buttons = await screen.findAllByRole('button', { name: /^E-Stop$/i });
    expect(buttons.length).toBeGreaterThan(0);
    for (const button of buttons) {
      expect(button).toBeEnabled();
    }
  });

  it('leaves every Release E-Stop enabled', async () => {
    renderControls();
    const buttons = await screen.findAllByRole('button', { name: /Release E-Stop/i });
    expect(buttons.length).toBeGreaterThan(0);
    for (const button of buttons) {
      expect(button).toBeEnabled();
    }
  });

  it('keeps Release E-Stop enabled while another command is still in flight', async () => {
    // At rest `isLoading` is false, so the two assertions above pass whether or
    // not the gate is present -- they cannot catch the regression on their own.
    // Only a request that never settles holds `isLoading` true long enough to.
    vi.spyOn(api, 'incubatorReleaseEStop').mockReturnValue(new Promise(() => {}) as never);

    renderControls();
    const [release] = await screen.findAllByRole('button', { name: /Release E-Stop/i });
    release.click();

    await waitFor(() => expect(api.incubatorReleaseEStop).toHaveBeenCalled());
    expect(release).toBeEnabled();
  });

  it('keeps E-Stop enabled while another command is still in flight', async () => {
    // The regression itself: a pending connect/disconnect/stop used to disable it.
    // A never-settling stop leaves `isLoading` true for the rest of the test, so
    // if the gate came back this assertion fails rather than merely racing it.
    vi.spyOn(api, 'incubatorStop').mockReturnValue(new Promise(() => {}) as never);

    renderControls();
    const [estop] = await screen.findAllByRole('button', { name: /^E-Stop$/i });
    estop.click();

    await waitFor(() => expect(api.incubatorStop).toHaveBeenCalled());
    expect(estop).toBeEnabled();

    // And it must stay clickable -- a second press is how an operator reacts to
    // a stop that appears not to have worked.
    estop.click();
    await waitFor(() => expect(api.incubatorStop).toHaveBeenCalledTimes(2));
  });
});



/**
 * The drawer controls follow the machine's capabilities, not a driver name.
 * The failure mode is a control that looks available and cannot work, or one
 * that is missing on a machine that has it.
 */

const SCILA_OPS = [
  'initialize',
  'set_temperature',
  'stop_temperature_control',
  'open_drawer',
  'close_drawer',
  'read_environment',
  'maintenance',
];

/** An incubator model with climate control and nothing else. */
const CLIMATE_ONLY_OPS = ['initialize', 'set_temperature', 'read_environment'];

const drawersHeading = () => screen.queryByRole('heading', { name: /^Drawers$/i });

function mockConnected(supported: string[] | null, preview: string[] | null = null) {
  vi.spyOn(api, 'exnodeReady').mockResolvedValue({
    ready: true,
    driver_type: 'x',
    available_drivers: ['mock'],
  } as never);
  vi.spyOn(api, 'incubatorStatus').mockResolvedValue({
    state: 'READY',
    supported_operations: supported,
  } as never);
  vi.spyOn(api, 'exnodeDrivers').mockResolvedValue(['mock'] as never);
  mockAccessState();
  return vi.spyOn(api, 'incubatorCapabilities').mockResolvedValue({
    device_id: 1,
    supported_operations: preview,
  } as never);
}

/** Nothing connected: the page has only the selected device row to go on. */
function mockDisconnected(preview: string[] | null) {
  vi.spyOn(api, 'exnodeReady').mockResolvedValue({
    ready: false,
    available_drivers: ['PLR_inheco', 'mock'],
  } as never);
  vi.spyOn(api, 'incubatorStatus').mockResolvedValue({ state: 'disconnected' } as never);
  vi.spyOn(api, 'exnodeDrivers').mockResolvedValue(['PLR_inheco', 'mock'] as never);
  mockAccessState();
  return vi.spyOn(api, 'incubatorCapabilities').mockResolvedValue({
    device_id: 1,
    supported_operations: preview,
  } as never);
}

describe('Incubator controls adapt to the machine', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('gives a connected drawer machine its drawer controls', async () => {
    mockConnected(SCILA_OPS);
    renderControls();
    expect(await screen.findByRole('button', { name: /open drawer 1/i })).toBeTruthy();
  });

  it('gives a connected climate-only machine no drawer panel', async () => {
    mockConnected(CLIMATE_ONLY_OPS);
    renderControls();

    // Before the capability query settles the page shows everything, so the
    // panel must be waited AWAY rather than merely queried once: a single
    // assertion here would pass against the pre-settle state and prove nothing.
    await waitFor(() => expect(drawersHeading()).toBeNull());
  });

  it('asks what the selected device can do before connecting', async () => {
    const capabilities = mockDisconnected(SCILA_OPS);
    renderControls();
    await waitFor(() => expect(capabilities).toHaveBeenCalledWith(1));
  });

  it('gives a disconnected climate-only device no drawer panel', async () => {
    mockDisconnected(CLIMATE_ONLY_OPS);
    renderControls();
    await waitFor(() => expect(drawersHeading()).toBeNull());
  });

  it('shows the drawers when the device row cannot identify the machine', async () => {
    // An incubator model this ExNode has never heard of: null is "cannot say",
    // and locking the operator out of their own hardware is the worse answer.
    mockDisconnected(null);
    renderControls();
    expect(await screen.findByRole('heading', { name: /^Drawers$/i })).toBeTruthy();
  });

  it('lets the connected driver override a stale device row', async () => {
    // The driver on the other end of the wire outranks the row: if the row
    // promises drawers and the connected machine has none, the row is wrong.
    mockConnected(CLIMATE_ONLY_OPS, SCILA_OPS);
    renderControls();
    await waitFor(() => expect(drawersHeading()).toBeNull());
  });
});

describe('Driver dropdown is scoped to the selected device', () => {
  // The dropdown once rendered `available_drivers` from /ready (the whole
  // registry) rather than the drivers valid for the device actually selected.
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(api, 'exnodeReady').mockResolvedValue({
      ready: false,
      available_drivers: ['PLR_inheco', 'mock'],
    } as never);
    vi.spyOn(api, 'incubatorStatus').mockResolvedValue({ state: 'disconnected' } as never);
    mockAccessState();
  });

  it('asks the API for the drivers of the selected device', async () => {
    const drivers = vi.spyOn(api, 'exnodeDrivers').mockResolvedValue(['PLR_inheco'] as never);
    renderControls();
    await waitFor(() => expect(drivers).toHaveBeenCalledWith('incubator', 1));
  });

  it('falls back to the session list only until the scoped list arrives', async () => {
    // A pending scoped fetch must not blank the dropdown; the unscoped list is
    // the placeholder, then the scoped list replaces it.
    let resolve!: (v: string[]) => void;
    vi.spyOn(api, 'exnodeDrivers').mockReturnValue(
      new Promise<string[]>(r => { resolve = r; }) as never,
    );
    renderControls();
    await waitFor(() => expect(api.exnodeDrivers).toHaveBeenCalled());
    expect(screen.getByRole('button', { name: /^Connect$/i })).toBeEnabled();
    resolve(['PLR_inheco']);
  });
});

// NOTE: "the dropdown must not LIST a foreign driver" is asserted in the Python
// suite, not here. Radix renders SelectItems into a portal only once opened, and
// this project has no user-event dependency to drive that in jsdom: an assertion
// on the closed select passes whether or not the filtering works, which is worse
// than no test. The API is where the guarantee has to hold anyway: it refuses a
// mismatched driver even when the request bypasses this page entirely.
