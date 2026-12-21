/**
 * Choosing a plate rather than typing its id.
 *
 * Two properties matter. The barcode must come FROM the chosen plate: it used
 * to be a second text box beside the id, and two fields that can disagree about
 * one plate is how a slot ends up labelled with somebody else's barcode. And an
 * unreachable catalogue must not look like an empty one -- a node whose imaging
 * database is down has to stay drivable, so it falls back to a plain id box
 * rather than offering a list with nothing in it.
 *
 * NOT covered here: actually picking an item. Radix Select renders its list in
 * a portal and opens on pointer events jsdom does not model, so a test of the
 * selection itself would assert the harness rather than the component. The
 * barcode-from-the-plate contract is exercised where it is consumed, in
 * Resources, which reads it off the row this passes back.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { PlatePicker } from './PlatePicker';
import { api } from '@/lib/api';

const PLATES = [
  { id: 73, name: 'GFP timecourse', barcode: 'AC-00417', wells_count: 96 },
  { id: 12, name: 'Tuesday wash', barcode: null, wells_count: 384 },
];

function renderPicker(
  response: Record<string, unknown>,
  onChange = vi.fn(),
  props: Record<string, unknown> = {},
) {
  vi.spyOn(api, 'plates').mockResolvedValue(response as never);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <PlatePicker value="" onChange={onChange} {...props} />
    </QueryClientProvider>,
  );
  return onChange;
}

describe('PlatePicker', () => {
  it('offers the catalogue as a list when it can be read', async () => {
    renderPicker({ plates: PLATES, total: 2 });
    // The trigger renders the placeholder until something is chosen; the point
    // here is that it is a listbox rather than a number box.
    await waitFor(() => expect(screen.getByRole('combobox')).toBeTruthy());
    expect(screen.queryByPlaceholderText('plate id')).toBeNull();
  });

  it('labels the trigger in one line, name and id', async () => {
    // The trigger used to repaint the chosen item's own two-line markup, which
    // in a 32px-high control spilled out of the box -- the name broken across
    // two lines above it and "ID 73 \u00b7 96-well" stranded below.
    renderPicker({ plates: PLATES, total: 2 }, vi.fn(), { value: '73' });

    const trigger = await screen.findByRole('combobox');
    await waitFor(() => expect(trigger.textContent).toContain('GFP timecourse'));
    expect(trigger.textContent).toContain('ID 73');
    expect(trigger.textContent).not.toContain('96-well');
  });

  it('keeps the chosen name when the list it was read from no longer holds it', async () => {
    // The name is read off the list, and the list is what the search filters.
    // Losing the selection from it must not blank the label somebody is
    // reading to confirm what they picked.
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.spyOn(api, 'plates').mockResolvedValue({ plates: PLATES, total: 2 } as never);
    render(
      <QueryClientProvider client={client}>
        <PlatePicker value="73" onChange={vi.fn()} />
      </QueryClientProvider>,
    );
    await waitFor(() =>
      expect(screen.getByRole('combobox').textContent).toContain('GFP timecourse'),
    );

    // What a search that matches only the other plate leaves behind.
    act(() => {
      client.setQueryData(['db', 'plates', ''], { plates: [PLATES[1]], total: 1 });
    });

    expect(screen.getByRole('combobox').textContent).toContain('GFP timecourse');
    expect(screen.getByRole('combobox').textContent).toContain('ID 73');
    expect(screen.getByRole('combobox').textContent).not.toContain('96-well');
  });

  it('falls back to a typed id when the catalogue cannot be reached', async () => {
    // An error is not an empty catalogue. Rendering "no plates" here would send
    // an operator looking for a plate that is registered and simply unreachable.
    renderPicker({ plates: [], total: 0, error: 'could not connect' });
    await waitFor(() => expect(screen.getByPlaceholderText('plate id')).toBeTruthy());
    expect(screen.queryByRole('combobox')).toBeNull();
  });

  it('asks the catalogue for nothing while disabled', async () => {
    // The reservation field is gated behind a switch. Querying a database this
    // node does not own, for a control nobody can use yet, is wasted traffic.
    const spy = vi.spyOn(api, 'plates').mockResolvedValue({ plates: [], total: 0 } as never);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <PlatePicker value="" onChange={vi.fn()} disabled />
      </QueryClientProvider>,
    );
    await new Promise((r) => setTimeout(r, 50));
    expect(spy).not.toHaveBeenCalled();
  });
});
