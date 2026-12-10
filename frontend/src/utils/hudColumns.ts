/**
 * Vergilius (T52 n.5): in a narrow window (the dashboard docked at half a screen next to the chat, or a small
 * laptop) the two side columns (320 + 400 px plus margins) do not fit together: the right one was drawn over the
 * left one. Below NARROW_PX only one column stays open: the one opened last; a load or a resize that finds both
 * open keeps the left (DATA LAYERS).
 */
export const NARROW_PX = 1100;

export interface ColumnState {
  left: boolean;
  right: boolean;
}

export function fitColumns(cur: ColumnState, prev: ColumnState, narrow: boolean): ColumnState {
  if (!narrow || !cur.left || !cur.right) return cur;
  if (!prev.left) return { left: true, right: false };
  if (!prev.right) return { left: false, right: true };
  return { left: true, right: false };
}
