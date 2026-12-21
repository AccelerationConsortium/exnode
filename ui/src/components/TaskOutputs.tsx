/**
 * Where a task's output went, from the task row's `result`.
 *
 * Only operations that write files record anything there (today, plate reads:
 * image folders, the values CSV, the saved experiment, an export). The paths
 * are on the instrument's host, so they are shown in full for someone to take
 * there; nothing here can open them.
 */

/** Result keys shown, in order, with their labels. Unknown keys are ignored. */
const OUTPUTS: ReadonlyArray<[key: string, label: string]> = [
  ['image_folder_paths', 'Images'],
  ['values_csv_path', 'Values'],
  ['experiment_path', 'Experiment'],
  ['export_path', 'Export'],
];

function pathsOf(value: unknown): string[] {
  if (typeof value === 'string') return value ? [value] : [];
  if (Array.isArray(value)) return value.filter((v): v is string => typeof v === 'string' && !!v);
  return [];
}

export function TaskOutputs({ result }: Readonly<{ result?: Record<string, unknown> | null }>) {
  if (!result) return null;
  const rows = OUTPUTS.map(([key, label]) => [label, pathsOf(result[key])] as const).filter(
    ([, paths]) => paths.length > 0,
  );
  if (rows.length === 0) return null;

  return (
    <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
      {rows.map(([label, paths]) => (
        <div key={label} className="contents">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="font-mono break-all space-y-0.5">
            {paths.map((p) => (
              <div key={p}>{p}</div>
            ))}
          </dd>
        </div>
      ))}
    </dl>
  );
}
