/**
 * Alert spread collision resolution algorithm.
 * Takes news items with coordinates and resolves visual overlaps
 * so alert boxes don't stack on top of each other on the map.
 *
 * At very low zoom (< 3.5), applies geospatial clustering to merge
 * nearby alerts into single cluster badges before running spread.
 *
 * Vergilius (T52 n.10): when the caller passes a `view` (the map's screen
 * size, the strips the HUD panels cover and a projector) the boxes are laid
 * out in SCREEN space inside the free rectangle: never under a panel or the
 * bars, never over each other. What does not fit is not dropped: it is folded
 * into the nearest shown box as a "+N MORE" badge (zoom in to separate them).
 * Without a `view` the old geographic spread below is used.
 */

import type { NewsArticle } from '@/types/dashboard';
import { ALERT_BOX_WIDTH_PX, ALERT_MAX_OFFSET_PX } from '@/lib/constants';

export interface SpreadAlertItem extends NewsArticle {
  coords: [number, number];
  originalIdx: number;
  x: number;
  y: number;
  offsetX: number;
  offsetY: number;
  boxH: number;
  alertKey: string;
  showLine: boolean;
  cluster_count?: number;
  /** Box width in px (screen-space layout only). */
  boxW?: number;
  /** Title width cap in px, set only when the free strip was narrower than a full box. */
  textMaxW?: number;
  /** Alerts that did not fit on screen and are folded into this box. */
  hidden_count?: number;
}

/** What the caller knows about the screen: size, covered strips, projector. */
export interface AlertView {
  width: number;
  height: number;
  /** Strips (px) covered by HUD panels and bars: boxes stay out of them. */
  insets: { left: number; right: number; top: number; bottom: number };
  /** [lat, lng] -> px in the map canvas. */
  project: (coords: [number, number]) => { x: number; y: number };
  /** At most this many boxes are shown; the rest are folded into them. */
  maxBoxes?: number;
}

/**
 * Rendered box size from the title (MapMarkers.tsx: JetBrains Mono 12 px bold,
 * title max 260 px wide, padding 8/20/8/12, border up to 3 px, min width 200,
 * header 14 px, footer 10 px when the box stands for a cluster).
 */
export function estimateBox(
  n: { title?: string; cluster_count?: number },
  maxW = Infinity,
): { w: number; h: number } {
  const titleLen = (n.title || '').length;
  // maxW (screen-space layout, narrow free strip): the title wraps in less than 260 px.
  const textMax = Math.min(260, maxW - 36);
  const textW = Math.min(textMax, titleLen * 7.3);
  const lines = Math.max(1, Math.ceil((titleLen * 7.3) / textMax));
  const hasFooter = (n.cluster_count || 1) > 1;
  return {
    w: Math.min(maxW, 296, Math.max(200, 36 + textW)),
    h: 44 + lines * 17 + (hasFooter ? 17 : 0),
  };
}

/** Rendered box height (legacy path). */
function estimateBoxH(n: { title?: string; cluster_count?: number }): number {
  return estimateBox(n).h;
}

const alertKeyOf = (n: { title?: string; coords?: [number, number] }) =>
  `${n.title}|${n.coords?.[0]},${n.coords?.[1]}`;

// Candidate offsets (box top-centre minus its point), nearest first. A box that
// hangs above its point costs a little more, so boxes sit below when they can.
const CAND_STEP = 24;
const CANDIDATES: [number, number][] = (() => {
  const n = Math.floor(ALERT_MAX_OFFSET_PX / CAND_STEP);
  const out: [number, number][] = [];
  for (let j = -n; j <= n; j++) for (let i = -n; i <= n; i++) out.push([i * CAND_STEP, j * CAND_STEP]);
  const cost = ([dx, dy]: [number, number]) => Math.hypot(dx, dy) + (dy < 0 ? 40 : 0);
  return out.sort((a, b) => cost(a) - cost(b));
})();

interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}
const GAP_PX = 6;
const clash = (a: Rect, b: Rect) =>
  a.x < b.x + b.w + GAP_PX && b.x < a.x + a.w + GAP_PX && a.y < b.y + b.h + GAP_PX && b.y < a.y + a.h + GAP_PX;

type Placeable = NewsArticle & {
  coords: [number, number];
  originalIdx: number;
  x: number;
  y: number;
  offsetX: number;
  offsetY: number;
  boxH: number;
};

/** Screen-space layout inside the free rectangle (see the header comment). */
function placeInView(items: Placeable[], view: AlertView): SpreadAlertItem[] {
  const { width, height, insets } = view;
  const free = { l: insets.left, t: insets.top, r: width - insets.right, b: height - insets.bottom };
  // A window too narrow (or short) for the columns: use the whole span, the boxes
  // then sit over the panels (the old behaviour) instead of vanishing. Below 300 px
  // but not below the narrowest box (200 px) the boxes stay in the free strip and
  // their titles wrap in it (T52 n.10, measured at 683 px with the left column open).
  if (free.r - free.l < 200) (free.l = 0), (free.r = width);
  if (free.b - free.t < 120) (free.t = 0), (free.b = height);
  const maxBoxes = view.maxBoxes ?? Infinity;
  const placed: { item: Placeable; p: { x: number; y: number }; rect: Rect; hidden: number }[] = [];
  const left: { p: { x: number; y: number } }[] = [];

  const byRisk = [...items].sort((a, b) => (b.risk_score || 0) - (a.risk_score || 0));
  for (const item of byRisk) {
    const p = view.project(item.coords);
    // A point outside the canvas has no visible marker: nothing to show for it.
    if (!(p.x >= 0 && p.x <= width && p.y >= 0 && p.y <= height)) continue;
    const { w, h } = estimateBox(item, free.r - free.l);
    let rect: Rect | null = null;
    if (placed.length < maxBoxes && w <= free.r - free.l && h <= free.b - free.t) {
      for (const [dx, dy] of CANDIDATES) {
        const r = {
          x: Math.min(Math.max(p.x + dx - w / 2, free.l), free.r - w),
          y: Math.min(Math.max(p.y + dy, free.t), free.b - h),
          w,
          h,
        };
        if (!placed.some((q) => clash(r, q.rect))) {
          rect = r;
          break;
        }
      }
    }
    if (rect) placed.push({ item, p, rect, hidden: 0 });
    else left.push({ p });
  }

  for (const l of left) {
    let best: (typeof placed)[number] | null = null;
    let bestD = Infinity;
    for (const q of placed) {
      const d = Math.hypot(q.p.x - l.p.x, q.p.y - l.p.y);
      if (d < bestD) {
        bestD = d;
        best = q;
      }
    }
    if (best) best.hidden += 1;
  }

  return placed.map(({ item, p, rect, hidden }) => {
    const offsetX = rect.x + rect.w / 2 - p.x;
    const offsetY = rect.y - p.y;
    return {
      ...item,
      x: p.x,
      y: p.y,
      offsetX,
      offsetY,
      boxW: rect.w,
      boxH: rect.h,
      textMaxW: rect.w < estimateBox(item).w ? rect.w - 36 : undefined,
      hidden_count: hidden || undefined,
      alertKey: alertKeyOf(item),
      showLine: Math.hypot(offsetX, offsetY) > 5,
    };
  }) as SpreadAlertItem[];
}

/**
 * Pre-cluster nearby articles at low zoom to reduce visual clutter.
 * Uses a simple grid-based spatial merge: articles within `cellDeg` degrees
 * are collapsed into a single representative (the highest risk_score article).
 */
function clusterArticles(
  articles: NewsArticle[],
  cellDeg: number,
): NewsArticle[] {
  const buckets = new Map<string, NewsArticle[]>();

  for (const a of articles) {
    if (!a.coords) continue;
    const cx = Math.floor(a.coords[0] / cellDeg);
    const cy = Math.floor(a.coords[1] / cellDeg);
    const key = `${cx},${cy}`;
    const bucket = buckets.get(key);
    if (bucket) bucket.push(a);
    else buckets.set(key, [a]);
  }

  const results: NewsArticle[] = [];
  for (const bucket of buckets.values()) {
    // Sort by risk_score descending — the top article becomes the representative
    bucket.sort((a, b) => (b.risk_score || 0) - (a.risk_score || 0));
    const rep = { ...bucket[0] };
    // Attach cluster_count to the representative
    (rep as NewsArticle & { cluster_count?: number }).cluster_count = bucket.length;
    results.push(rep);
  }

  return results;
}

/**
 * Resolves alert box collisions using a grid-based spatial algorithm (O(n) per iteration).
 * Returns positioned items with offsets and alert keys.
 */
export function spreadAlertItems(
  news: NewsArticle[],
  zoom: number,
  dismissedAlerts: Set<string> = new Set(),
  view?: AlertView,
): SpreadAlertItem[] {
  // At low zoom, pre-cluster nearby alerts to reduce clutter
  const effectiveNews = zoom < 3.5
    ? clusterArticles(news, zoom < 2 ? 15 : 8)
    : news;

  const pixelsPerDeg = (256 * Math.pow(2, zoom)) / 360;

  const items = effectiveNews
    .map((n, idx) => ({ ...n, originalIdx: idx }))
    .filter((n) => n.coords)
    .map((n) => ({
      ...n,
      x: n.coords![1] * pixelsPerDeg,
      y: -n.coords![0] * pixelsPerDeg,
      offsetX: 0,
      offsetY: 0,
      boxH: estimateBoxH(n as { title?: string; cluster_count?: number }),
    }));

  if (view) {
    return placeInView(
      items.filter((n) => !dismissedAlerts.has(alertKeyOf(n))) as Placeable[],
      view,
    );
  }

  const BOX_W = ALERT_BOX_WIDTH_PX;
  const GAP = 6;
  const MAX_OFFSET = ALERT_MAX_OFFSET_PX;

  // Grid-based Collision Resolution (O(n) per iteration instead of O(n²))
  const CELL_W = BOX_W + GAP;
  const CELL_H = 100;
  const maxIter = 30;

  for (let iter = 0; iter < maxIter; iter++) {
    let moved = false;
    const grid: Record<string, number[]> = {};
    for (let i = 0; i < items.length; i++) {
      const cx = Math.floor((items[i].x + items[i].offsetX) / CELL_W);
      const cy = Math.floor((items[i].y + items[i].offsetY) / CELL_H);
      const key = `${cx},${cy}`;
      (grid[key] ??= []).push(i);
    }
    const checked = new Set<string>();
    for (const key in grid) {
      const [cx, cy] = key.split(',').map(Number);
      for (let dx = -1; dx <= 1; dx++) {
        for (let dy = -1; dy <= 1; dy++) {
          const nk = `${cx + dx},${cy + dy}`;
          if (!grid[nk]) continue;
          const pairKey =
            cx + dx < cx || (cx + dx === cx && cy + dy < cy) ? `${nk}|${key}` : `${key}|${nk}`;
          if (key !== nk && checked.has(pairKey)) continue;
          checked.add(pairKey);
          const cellA = grid[key];
          const cellB = key === nk ? cellA : grid[nk];
          for (const i of cellA) {
            const startJ = key === nk ? cellA.indexOf(i) + 1 : 0;
            for (let jIdx = startJ; jIdx < cellB.length; jIdx++) {
              const j = cellB[jIdx];
              if (i === j) continue;
              const a = items[i],
                b = items[j];
              const adx = Math.abs(a.x + a.offsetX - (b.x + b.offsetX));
              const ady = Math.abs(a.y + a.offsetY - (b.y + b.offsetY));
              const minDistX = BOX_W + GAP;
              const minDistY = (a.boxH + b.boxH) / 2 + GAP;
              if (adx < minDistX && ady < minDistY) {
                moved = true;
                const overlapX = minDistX - adx;
                const overlapY = minDistY - ady;
                if (overlapY < overlapX) {
                  // Vergilius (verifica finale N8): prima i due riquadri si
                  // spingevano uno in su e uno in giu'. Il riquadro spinto in
                  // su finiva sopra il proprio punto e, vicino al bordo alto,
                  // fuori schermo (misurati y = -38 e y = -42 a 1500x700).
                  // Ora si sposta solo quello piu' in basso, e solo verso il
                  // basso: la distanza fra i due e' la stessa, ma nessun
                  // riquadro sale mai sopra il suo punto.
                  const push = overlapY + 1;
                  if (a.y + a.offsetY <= b.y + b.offsetY) {
                    b.offsetY += push;
                  } else {
                    a.offsetY += push;
                  }
                } else {
                  const push = overlapX / 2 + 1;
                  if (a.x + a.offsetX <= b.x + b.offsetX) {
                    a.offsetX -= push;
                    b.offsetX += push;
                  } else {
                    a.offsetX += push;
                    b.offsetX -= push;
                  }
                }
              }
            }
          }
        }
      }
    }
    if (!moved) break;
  }

  // Clamp offsets so boxes stay near their origin
  for (const item of items) {
    item.offsetX = Math.max(-MAX_OFFSET, Math.min(MAX_OFFSET, item.offsetX));
    // Mai negativo: il riquadro pende sempre sotto il proprio punto (N8).
    item.offsetY = Math.max(0, Math.min(MAX_OFFSET, item.offsetY));
  }

  return items
    .filter((item) => {
      const alertKey = `${item.title}|${item.coords?.[0]},${item.coords?.[1]}`;
      return !dismissedAlerts.has(alertKey);
    })
    .map((item) => ({
      ...item,
      alertKey: `${item.title}|${item.coords?.[0]},${item.coords?.[1]}`,
      showLine: Math.abs(item.offsetX) > 5 || Math.abs(item.offsetY) > 5,
    })) as SpreadAlertItem[];
}

