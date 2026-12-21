/** Explains the active device scope for Resources / Tasks / Logs. */
export function DeviceListingScopeBanner({ description }: { readonly description: string }) {
  return (
    <div className="px-4 py-2 rounded-lg bg-secondary/50 border border-border text-sm text-muted-foreground">
      {description}
    </div>
  );
}
