/**
 * Format API timestamps for display in the lab’s time zone.
 * Without VITE_LAB_TIMEZONE, uses the browser locale (toLocaleString default);
 * with it, matches POSTGRES_TIMEZONE (e.g. so UTC browsers still show the lab's zone).
 */
export function formatLabDateTime(value: string | Date | null | undefined): string {
  if (value == null || value === "") {
    return "—";
  }
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) {
    return String(value);
  }
  const labTz = import.meta.env.VITE_LAB_TIMEZONE;
  if (labTz && typeof labTz === "string" && labTz.trim() !== "") {
    try {
      return d.toLocaleString(undefined, { timeZone: labTz.trim() });
    } catch {
      return d.toLocaleString();
    }
  }
  return d.toLocaleString();
}
