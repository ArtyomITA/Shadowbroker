/**
 * Vergilius: padding for a map_focus (fly_to with bounds) that keeps the target
 * out from under the HUD side columns. The columns are pointer-events-auto over
 * their whole width, so a ring drawn under one cannot be clicked (probe 5b, ring 4).
 * Pure on purpose: the viewer feeds it the on-screen rects, the test feeds it numbers.
 */
export interface Box {
  left: number;
  right: number;
  height: number;
}

export interface MapBox extends Box {
  width: number;
}

const GAP = 16;
// cameraForBounds returns undefined when the padding eats the viewport: stay under this share.
const MAX_SIDES_SHARE = 0.6;
// a HUD column is tall; the small toggle buttons on the edge are not worth a padding.
const COLUMN_MIN_SHARE = 0.4;

export function hudPadding(map: MapBox, boxes: Box[], base: number) {
  const mid = (map.left + map.right) / 2;
  let left = base;
  let right = base;
  for (const b of boxes) {
    if (b.height < map.height * COLUMN_MIN_SHARE) continue;
    if ((b.left + b.right) / 2 < mid) left = Math.max(left, b.right - map.left + GAP);
    else right = Math.max(right, map.right - b.left + GAP);
  }
  const room = map.width * MAX_SIDES_SHARE;
  if (left + right > room) {
    const k = room / (left + right);
    left *= k;
    right *= k;
  }
  return { top: base, bottom: base, left, right };
}
