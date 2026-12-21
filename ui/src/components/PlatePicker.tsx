/**
 * Choose a plate from whichever catalogue this node reads.
 *
 * Lifted from the incubator's Storage panel, which had the only working
 * version. Two pickers over the same data is how the plate routes diverged
 * once already -- one of them knew about the lab's imaging database and the
 * other did not -- so this is the one both are meant to use.
 *
 * It CHOOSES; it never invents. Plates belong to the imaging database and are
 * registered there.
 */

import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { cn } from '@/lib/utils';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';

/** Radix reserves the empty string, so "no plate" travels under this. */
const NO_PLATE = '__no_plate__';

export interface PlateChoice {
  id: number;
  name?: string | null;
  barcode?: string | null;
  wells_count?: number | null;
}

interface Props {
  /** Selected plate id as a string, or '' for none. */
  value: string;
  /** Receives the id and the whole row, so a caller can take the barcode from
   *  the plate rather than asking an operator to retype it. */
  onChange: (id: string, plate: PlateChoice | null) => void;
  className?: string;
  /** Shown on the trigger when nothing is chosen. */
  placeholder?: string;
  disabled?: boolean;
}

export function PlatePicker({
  value,
  onChange,
  className,
  placeholder = 'no plate',
  disabled = false,
}: Props) {
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');

  // Debounced: the list reloads as somebody types, and every keystroke is a
  // round trip to a database this node does not own.
  useEffect(() => {
    const t = setTimeout(() => setQuery(search), 200);
    return () => clearTimeout(t);
  }, [search]);

  const { data } = useQuery({
    queryKey: ['db', 'plates', query],
    queryFn: () => api.plates(false, query),
    staleTime: 30_000,
    enabled: !disabled,
  });

  const plates = data?.plates ?? [];

  // Remembered, because the search narrows the very list the name is read
  // from: without this the trigger would drop back to "Plate 73" the moment
  // somebody typed.
  const [chosen, setChosen] = useState<PlateChoice | null>(null);
  useEffect(() => {
    if (!value) {
      setChosen(null);
      return;
    }
    const found = plates.find((p) => String(p.id) === value);
    if (found) setChosen(found);
  }, [value, plates]);
  const chosenName = chosen?.name?.trim() || `Plate ${value}`;

  // An error means the catalogue could not be reached, which is not the same
  // as it holding no plates -- one means nothing is registered, the other that
  // nobody can tell. Falling back to a free-text id keeps a node drivable
  // either way.
  const unreachable = Boolean(data?.error);

  if (unreachable) {
    return (
      <Input
        type="number"
        min={1}
        placeholder="plate id"
        value={value}
        onChange={(e) => onChange(e.target.value, null)}
        disabled={disabled}
        className={className}
        title="Plate catalogue unavailable; enter an id if you know one"
      />
    );
  }

  return (
    <Select
      disabled={disabled}
      value={value || NO_PLATE}
      onValueChange={(v) =>
        v === NO_PLATE
          ? onChange('', null)
          : onChange(v, plates.find((p) => String(p.id) === v) ?? null)
      }
    >
      {/* Left to itself the trigger repaints the chosen item's own markup,
          which is two lines tall, and in a 32px-high control that spilled out
          of the box. So the trigger gets a label of its own: one line, name
          truncated, id intact -- the id is what is stored against the slot. */}
      <SelectTrigger
        className={cn(
          '[&>span]:flex [&>span]:min-w-0 [&>span]:items-center [&>span]:gap-1.5 [&>span]:line-clamp-none',
          className,
        )}
        title={value ? `${chosenName} (ID ${value})` : undefined}
      >
        <SelectValue placeholder={placeholder}>
          {value ? (
            <>
              <span className="truncate">{chosenName}</span>
              <span className="shrink-0 text-xs text-muted-foreground">ID {value}</span>
            </>
          ) : (
            <span className="truncate text-muted-foreground">{placeholder}</span>
          )}
        </SelectValue>
      </SelectTrigger>
      <SelectContent className="max-w-[22rem]">
        {/* The search sits INSIDE the list. Beside it, it reads as a second
            field to fill in, and has twice been mistaken for a way to enter a
            plate that is not registered -- which it never was. */}
        <div className="px-2 pb-2 pt-1">
          <Input
            placeholder="search name, barcode or id"
            aria-label="Search the plate list"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            // Radix moves focus to the typed item otherwise, so the box loses
            // it on the first keystroke.
            onKeyDown={(e) => e.stopPropagation()}
            className="h-8"
          />
        </div>
        <SelectItem value={NO_PLATE}>{placeholder}</SelectItem>
        {plates.length === 0 && search ? (
          <p className="px-2 py-3 text-xs text-muted-foreground">
            No plate matches “{search}”. Plates are registered in the imaging
            database — this list only chooses from them.
          </p>
        ) : (
          plates.map((p) => (
            <SelectItem key={p.id} value={String(p.id)}>
              {/* Name on top, identity beneath: the id is what is stored
                  against the slot, so it has to be visible rather than
                  inferred. */}
              <span className="flex min-w-0 flex-col">
                <span className="truncate">{p.name ?? `Plate ${p.id}`}</span>
                <span className="text-xs text-muted-foreground">
                  ID {p.id}
                  {p.wells_count ? ` · ${p.wells_count}-well` : ''}
                  {p.barcode ? ` · ${p.barcode}` : ''}
                </span>
              </span>
            </SelectItem>
          ))
        )}
      </SelectContent>
    </Select>
  );
}
