/**
 * Vergilius (scheda 60): what the operator is looking at, for the model.
 *
 * Idea from upstream sb.grounding.v1 (voiceGroundingTypes.ts, useVoiceGrounding
 * scaleClass/composeCounts), rebuilt small and without the voice controller:
 * view box + zoom, selected item, counts of live entities inside the view.
 * Only the browser knows the exact view and the culled data, so it composes
 * the snapshot and POSTs it to /api/ai/view-state (RAM only on the backend).
 */
import { readDataKey } from '@/hooks/useDataStore';
import { findSelectedEntity } from '@/components/map/geoJSONBuilders';
import type { DashboardData, SelectedEntity } from '@/types/dashboard';

export const OPERATOR_VIEW_EVENT = 'vergilius:operator-view';

export interface OperatorView {
  bounds: [number, number, number, number]; // west, south, east, north
  zoom: number;
}

export interface ViewStateSnapshot {
  view: OperatorView & { scale_class: string };
  selection: { id: string; type: string; name: string } | null;
  counts: Record<string, number>;
}

// Live layers counted inside the view (keys of DashboardData with lat/lng items).
export const COUNTED_LAYERS = [
  'commercial_flights',
  'private_flights',
  'private_jets',
  'military_flights',
  'tracked_flights',
  'uavs',
  'ships',
  'earthquakes',
  'firms_fires',
  'liveuamap',
  'gdelt',
  'cctv',
] as const;

// Selection type (findSelectedEntity) -> data key holding that entity.
const SELECTION_DATA_KEY: Record<string, keyof DashboardData> = {
  flight: 'commercial_flights',
  private_flight: 'private_flights',
  military_flight: 'military_flights',
  private_jet: 'private_jets',
  tracked_flight: 'tracked_flights',
  ship: 'ships',
  uav: 'uavs',
};

let currentView: OperatorView | null = null;

export function setOperatorView(view: OperatorView): void {
  currentView = view;
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(OPERATOR_VIEW_EVENT));
}

export function getOperatorView(): OperatorView | null {
  return currentView;
}

export function scaleClass(zoom: number): string {
  if (zoom < 3) return 'world';
  if (zoom < 5) return 'continent';
  if (zoom < 7) return 'country';
  if (zoom < 10) return 'region';
  if (zoom < 13) return 'city';
  return 'street';
}

function cleanText(value: unknown, limit: number): string {
  // eslint-disable-next-line no-control-regex
  return String(value ?? '').replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, ' ').trim().slice(0, limit);
}

function pointOf(item: unknown): [number, number] | null {
  if (!item || typeof item !== 'object') return null;
  const rec = item as Record<string, unknown>;
  const lat = Number(rec.lat ?? rec.latitude);
  const lng = Number(rec.lng ?? rec.lon ?? rec.longitude);
  return Number.isFinite(lat) && Number.isFinite(lng) ? [lat, lng] : null;
}

export function countInView(items: unknown, bounds: OperatorView['bounds']): number {
  if (!Array.isArray(items)) return 0;
  const [west, south, east, north] = bounds;
  const crosses = west > east; // view across the antimeridian
  let total = 0;
  for (const item of items) {
    const p = pointOf(item);
    if (!p || p[0] < south || p[0] > north) continue;
    const lng = p[1];
    if (crosses ? lng >= west || lng <= east : lng >= west && lng <= east) total += 1;
  }
  return total;
}

/** True when the entity is in the browser's live data (its card can open). */
export function entityInLiveData(entity: { id: string | number; type: string }): boolean {
  const key = SELECTION_DATA_KEY[entity.type];
  if (!key) return false;
  const data = { [key]: readDataKey(key) } as DashboardData;
  return findSelectedEntity({ id: entity.id, type: entity.type }, data) !== null;
}

export function composeViewState(selected: SelectedEntity | null): ViewStateSnapshot | null {
  const view = currentView;
  if (!view) return null;
  let [west, south, east, north] = view.bounds;
  // MapLibre can report longitudes past +-180 when the world wraps.
  if (east - west >= 360) {
    west = -180;
    east = 180;
  }
  const wrap = (lng: number) => ((((lng + 180) % 360) + 360) % 360) - 180;
  const bounds: OperatorView['bounds'] = east - west >= 360 ? [west, south, east, north] : [wrap(west), south, wrap(east), north];
  const counts: Record<string, number> = {};
  for (const key of COUNTED_LAYERS) {
    const items = readDataKey(key);
    if (Array.isArray(items) && items.length) counts[key] = countInView(items, bounds);
  }
  return {
    view: { bounds, zoom: Math.round(view.zoom * 100) / 100, scale_class: scaleClass(view.zoom) },
    selection:
      selected && selected.id !== undefined && selected.id !== ''
        ? { id: cleanText(selected.id, 80), type: cleanText(selected.type, 30), name: cleanText(selected.name, 60) }
        : null,
    counts,
  };
}
