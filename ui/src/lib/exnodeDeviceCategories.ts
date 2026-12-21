/**
 * Maps ExNode type names to DB device_types.category values used on GET /db/devices.
 */
//
// Must agree with dbCategoryToExnodeName in exnodeTypes.ts and with
// CATEGORY_SYNONYMS in core/database.py. Three places answer the same question
// (which devices to offer, which panel to draw, which device to discover), and
// when they disagree the result is never an error: a device is silently
// filtered out of its own dropdown.
export const EXNODE_DEVICE_CATEGORIES: Record<string, string[]> = {
  centrifuge: ['centrifuge'],
  incubator: ['incubator'],
};

export function deviceCategoriesForExnode(exnodeName: string): string[] {
  return EXNODE_DEVICE_CATEGORIES[exnodeName] ?? [];
}

export function filterDevicesForExnode<T extends { category?: string | null }>(
  devices: T[],
  exnodeName: string,
): T[] {
  const categories = deviceCategoriesForExnode(exnodeName);
  if (categories.length === 0) {
    return devices;
  }
  return devices.filter((d) => d.category != null && categories.includes(d.category));
}
