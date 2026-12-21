import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import type { DbDeviceRow } from '@/lib/api';
import type { DeviceListingFilterValue } from '@/hooks/useDeviceListingFilter';

type Props = {
  readonly value: DeviceListingFilterValue;
  readonly onValueChange: (value: DeviceListingFilterValue) => void;
  readonly devices: DbDeviceRow[];
};

/** Device scope selector for Tasks / Logs (and similar list pages). */
export function DeviceListingFilterSelect({ value, onValueChange, devices }: Props) {
  return (
    <div className="w-56">
      <Select value={value} onValueChange={onValueChange}>
        <SelectTrigger>
          <SelectValue placeholder="Device" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="auto">Auto (by connection)</SelectItem>
          <SelectItem value="all">All devices</SelectItem>
          {devices.map((d) => (
            <SelectItem key={d.id} value={String(d.id)}>
              {d.name} (#{d.id})
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}
