import { describe, expect, it } from 'vitest';
import { fitColumns } from './hudColumns';

const both = { left: true, right: true };

describe('fitColumns', () => {
  it('leaves a wide window alone', () => {
    expect(fitColumns(both, both, false)).toEqual(both);
  });

  it('leaves a narrow window with one column open alone', () => {
    expect(fitColumns({ left: false, right: true }, both, true)).toEqual({ left: false, right: true });
    expect(fitColumns({ left: true, right: false }, both, true)).toEqual({ left: true, right: false });
  });

  it('keeps the left when the window is narrowed or loaded with both open', () => {
    expect(fitColumns(both, both, true)).toEqual({ left: true, right: false });
  });

  it('keeps the column opened last', () => {
    // the user opens the right while the left is open
    expect(fitColumns(both, { left: true, right: false }, true)).toEqual({ left: false, right: true });
    // the user opens the left while the right is open
    expect(fitColumns(both, { left: false, right: true }, true)).toEqual({ left: true, right: false });
  });
});
