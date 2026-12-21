/**
 * Which ExNode Type a device's category means.
 *
 * This map and CATEGORY_SYNONYMS in core/database.py answer the same question
 * from two sides. Discovery decides which device a node drives; this decides
 * which panel is drawn over it. When they differ the result is not an error:
 * the wrong panel comes up, with the right device named underneath it.
 */

import { describe, expect, it } from 'vitest';

import { dbCategoryToExnodeName } from './exnodeTypes';

describe('dbCategoryToExnodeName', () => {
  it('passes the categories spelled the same on both sides', () => {
    expect(dbCategoryToExnodeName('centrifuge')).toBe('centrifuge');
    expect(dbCategoryToExnodeName('incubator')).toBe('incubator');
  });

  it('ignores case and surrounding space, as a hand-edited row may carry both', () => {
    expect(dbCategoryToExnodeName('  Incubator ')).toBe('incubator');
  });

  it('returns null for a category no ExNode Type claims', () => {
    // 'cctv' is a camera. Returning a type here would offer controls for
    // hardware this repo does not drive.
    expect(dbCategoryToExnodeName('cctv')).toBeNull();
    expect(dbCategoryToExnodeName(null)).toBeNull();
  });
});
