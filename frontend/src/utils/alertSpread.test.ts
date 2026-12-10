import { describe, it, expect } from 'vitest';
import { spreadAlertItems, type AlertView } from '@/utils/alertSpread';

describe('spreadAlertItems', () => {
  const makeAlert = (title: string, lat: number, lng: number, cluster_count = 1) => ({
    title,
    coords: [lat, lng],
    cluster_count,
    alert_level: 3,
  });

  it('returns empty array for empty input', () => {
    expect(spreadAlertItems([], 4, new Set())).toEqual([]);
  });

  it('throws on null input (caller must null-check)', () => {
    expect(() => spreadAlertItems(null as any, 4, new Set())).toThrow();
  });

  it('filters out items without coords', () => {
    const items = [{ title: 'No coords', alert_level: 1 }, makeAlert('Has coords', 40, -74)];
    const result = spreadAlertItems(items, 4, new Set());
    expect(result.length).toBe(1);
    expect(result[0].title).toBe('Has coords');
  });

  it('filters dismissed alerts by alertKey', () => {
    const items = [makeAlert('Fire in NYC', 40.7, -74.0), makeAlert('Floods in LA', 34.0, -118.2)];
    const dismissed = new Set(['Fire in NYC|40.7,-74']);
    const result = spreadAlertItems(items, 4, dismissed);
    expect(result.length).toBe(1);
    expect(result[0].title).toBe('Floods in LA');
  });

  it('preserves originalIdx for popup selection', () => {
    const items = [
      { title: 'Skip me', alert_level: 1 }, // no coords
      makeAlert('Alert A', 10, 20),
      makeAlert('Alert B', 30, 40),
    ];
    const result = spreadAlertItems(items, 4, new Set());
    expect(result[0].originalIdx).toBe(1);
    expect(result[1].originalIdx).toBe(2);
  });

  it('adds alertKey and showLine properties', () => {
    const items = [makeAlert('Test Alert', 51.5, -0.1)];
    const result = spreadAlertItems(items, 4, new Set());
    expect(result[0]).toHaveProperty('alertKey');
    expect(result[0]).toHaveProperty('showLine');
    expect(result[0].alertKey).toContain('Test Alert');
  });

  it('spreads overlapping alerts apart (offsets are non-zero for stacked items)', () => {
    // Place 5 alerts at the exact same location — they should be spread apart
    const items = Array.from({ length: 5 }, (_, i) => makeAlert(`Alert ${i}`, 40.0, -74.0));
    const result = spreadAlertItems(items, 8, new Set()); // zoom 8 = close enough to overlap
    const hasNonZeroOffset = result.some(
      (r: any) => Math.abs(r.offsetX) > 1 || Math.abs(r.offsetY) > 1,
    );
    expect(hasNonZeroOffset).toBe(true);
  });
});

// Vergilius (T52 n.10): layout in screen space inside the free rectangle.
describe('spreadAlertItems with a view (screen space)', () => {
  const W = 1366;
  const H = 768;
  const insets = { left: 352, right: 432, top: 56, bottom: 132 };
  // Equirectangular canvas W x H: x = (lng+180)/360*W, y = (90-lat)/180*H.
  const view = (over: Partial<AlertView> = {}): AlertView => ({
    width: W,
    height: H,
    insets,
    project: ([lat, lng]) => ({ x: ((lng + 180) / 360) * W, y: ((90 - lat) / 180) * H }),
    ...over,
  });
  const alert = (title: string, lat: number, lng: number, risk = 5) => ({
    title,
    coords: [lat, lng] as [number, number],
    cluster_count: 1,
    alert_level: 3,
    risk_score: risk,
  });
  const rectOf = (r: any) => ({
    x: r.x + r.offsetX - r.boxW / 2,
    y: r.y + r.offsetY,
    w: r.boxW,
    h: r.boxH,
  });
  const inside = (q: { x: number; y: number; w: number; h: number }) =>
    q.x >= insets.left - 0.01 &&
    q.x + q.w <= W - insets.right + 0.01 &&
    q.y >= insets.top - 0.01 &&
    q.y + q.h <= H - insets.bottom + 0.01;
  const disjoint = (a: any, b: any) =>
    a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y;

  it('stacks alerts of one point without overlap and inside the free rectangle', () => {
    const items = Array.from({ length: 6 }, (_, i) => alert(`Alert number ${i} on the same spot`, 10, 5, 9 - i));
    const out = spreadAlertItems(items, 6, new Set(), view());
    expect(out.length).toBe(6);
    const rects = out.map(rectOf);
    rects.forEach((q) => expect(inside(q)).toBe(true));
    for (let i = 0; i < rects.length; i++)
      for (let j = i + 1; j < rects.length; j++) expect(disjoint(rects[i], rects[j])).toBe(true);
  });

  it('pulls a box whose point sits under a panel into the free rectangle', () => {
    const right = alert('Under the right panel', 0, 100); // x about 1060 > 1366-432
    const left = alert('Under the left panel', 0, -150); // x about 114 < 352
    const out = spreadAlertItems([right, left], 6, new Set(), view());
    expect(out.length).toBe(2);
    out.forEach((r) => expect(inside(rectOf(r))).toBe(true));
    out.forEach((r) => expect(r.showLine).toBe(true));
  });

  it('keeps a box near the top edge below the top bar', () => {
    const out = spreadAlertItems([alert('Near the top', 88, 5)], 6, new Set(), view());
    expect(rectOf(out[0]).y).toBeGreaterThanOrEqual(insets.top);
  });

  it('folds what does not fit into the nearest box, nothing is lost', () => {
    const items = Array.from({ length: 9 }, (_, i) => alert(`Alert ${i} with a title`, 10 + i * 0.1, 5, 9 - i));
    const out = spreadAlertItems(items, 6, new Set(), view({ maxBoxes: 3 }));
    expect(out.length).toBe(3);
    const hidden = out.reduce((s, r) => s + (r.hidden_count || 0), 0);
    expect(out.length + hidden).toBe(9);
    // the three shown are the riskiest ones
    expect(out.map((r) => r.title).sort()).toEqual(['Alert 0 with a title', 'Alert 1 with a title', 'Alert 2 with a title']);
  });

  it('skips a point outside the canvas and a dismissed alert', () => {
    const items = [alert('Gone', 10, 5), alert('Off screen', 10, 400), alert('Shown', 20, 30)];
    const dismissed = new Set(['Gone|10,5']);
    const out = spreadAlertItems(items, 6, dismissed, view());
    expect(out.map((r) => r.title)).toEqual(['Shown']);
  });

  it('uses the whole width when the window is too narrow for the columns', () => {
    const narrow = view({ width: 683, insets: { left: 352, right: 432, top: 56, bottom: 132 } });
    const out = spreadAlertItems([alert('Narrow window', 0, 0)], 6, new Set(), narrow);
    expect(out.length).toBe(1);
    const q = rectOf(out[0]);
    expect(q.x).toBeGreaterThanOrEqual(0);
    expect(q.x + q.w).toBeLessThanOrEqual(683);
  });

  it('keeps the boxes in a free strip narrower than a full box and wraps the title there', () => {
    // 683 px window, left column open, right column folded: 683 - 352 - 40 = 291 px free.
    const strip = { left: 352, right: 40, top: 56, bottom: 132 };
    const narrow = view({ width: 683, insets: strip });
    const long = Array.from({ length: 3 }, (_, i) =>
      alert(`Alert number ${i} with a long title that needs the whole box width and more`, 10, -60, 9 - i),
    );
    const out = spreadAlertItems([...long, alert('Short', 40, -60, 1)], 6, new Set(), narrow);
    expect(out.length).toBe(4);
    for (const o of out) {
      const q = rectOf(o);
      expect(q.x).toBeGreaterThanOrEqual(strip.left - 0.01);
      expect(q.x + q.w).toBeLessThanOrEqual(683 - strip.right + 0.01);
      expect(q.w).toBeLessThanOrEqual(291);
      if (o.title === 'Short') expect(o.textMaxW).toBeUndefined();
      else expect(o.textMaxW).toBe(q.w - 36);
    }
    for (let i = 0; i < out.length; i++)
      for (let j = i + 1; j < out.length; j++) expect(disjoint(rectOf(out[i]), rectOf(out[j]))).toBe(true);
  });

  it('does not cap the title width when the free rectangle is wide enough', () => {
    const out = spreadAlertItems([alert('A long alert title that needs the whole box width and more', 10, 5)], 6, new Set(), view());
    expect(out.length).toBe(1);
    expect(out[0].textMaxW).toBeUndefined();
  });

  it('shows nothing (and does not throw) when the canvas itself is smaller than a box', () => {
    const tiny = view({ width: 150, height: 100, insets: { left: 0, right: 0, top: 0, bottom: 0 } });
    expect(spreadAlertItems([alert('Too big', 10, 5)], 6, new Set(), tiny)).toEqual([]);
  });
});
