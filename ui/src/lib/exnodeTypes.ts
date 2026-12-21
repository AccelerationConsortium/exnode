/**
 * The ONE mapping from ``device_types.category`` to an ExNode REST segment.
 *
 * This lived in three identical copies (here, in Controls.tsx and in
 * usePrimaryExnode.ts), and adding an ExNode Type updated two of them. The third
 * kept answering null, so the pages built on it could not tell which ExNode
 * owned the device and silently fell back to their "unknown" branch. Nothing
 * threw; a page just stopped narrowing.
 *
 * The mapping need not be 1:1 with the ExNode name: a category is a DB ontology
 * value that can predate these packages, while the segment is where the ExNode
 * mounts. Translating between them in one place is what keeps them from
 * disagreeing.
 */

/** ExNode Types that expose driver sessions and appear on Controls. */
export const SUPPORTED_EXNODES = ['centrifuge', 'incubator'] as const;

export type SupportedExnode = (typeof SUPPORTED_EXNODES)[number];

/**
 * Membership test for a value that is only known to be a string.
 *
 * `SUPPORTED_EXNODES.includes(x)` does not compile when `x: string`, because a
 * readonly tuple's `includes` takes the union. Callers get their segment from
 * the API or the database, so `string` is the honest type: narrowing happens
 * HERE rather than at each call site with a cast.
 */
export function isSupportedExnode(name: string | null | undefined): name is SupportedExnode {
  return SUPPORTED_EXNODES.includes(name as SupportedExnode);
}

/** Map ``device_types.category`` from the DB to an ExNode REST segment.
 *  Must agree with CATEGORY_SYNONYMS in core/database.py, or discovery and the
 *  UI disagree about what a device is. */
export function dbCategoryToExnodeName(category: string | null | undefined): string | null {
  const c = (category ?? '').trim().toLowerCase();
  if (c === 'centrifuge') return 'centrifuge';
  if (c === 'incubator') return 'incubator';
  return null;
}
