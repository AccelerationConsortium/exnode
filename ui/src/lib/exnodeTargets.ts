/**
 * Helpers for addressing whichever ExNode Type is running on this node.
 *
 * There is deliberately NO list of ExNode Types here. Every type mounts its
 * router at /{name}/ and exposes the same stop / release_e_stop / status
 * contract, so the header P0 control takes the name GET /status reports and puts
 * it straight in the URL. A hardcoded union would have to be extended -- along
 * with a lookup table per endpoint -- before a newly added ExNode Type could be
 * stopped from the header, which is exactly the kind of thing nobody notices
 * until the button does nothing.
 */

/** Path-safe ExNode Type name, matching the registry's directory naming. */
const EXNODE_NAME = /^[a-z][a-z0-9_]*$/;

/**
 * True when `v` can be interpolated into an ExNode route.
 *
 * A format check, not a membership check: the server is the authority on which
 * types exist. This only refuses values that would build a nonsense URL.
 */
export function isExnodeName(v: unknown): v is string {
  return typeof v === 'string' && EXNODE_NAME.test(v);
}

/** "my_device" -> "My device", for display only. */
export function exnodeLabel(name: string): string {
  // NOSONAR - replaceAll needs lib es2021; this project targets lower.
  const spaced = name.replace(/_/g, ' ');
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}
