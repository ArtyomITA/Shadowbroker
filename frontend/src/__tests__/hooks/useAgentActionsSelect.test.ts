/**
 * Vergilius (scheda 60): fly_to with bounds, select_entity, clear_selection
 * reach the dashboard callbacks, and the view-state helpers.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

import { useAgentActions } from '@/hooks/useAgentActions';
import { mergeData } from '@/hooks/useDataStore';
import { findSelectedEntity } from '@/components/map/geoJSONBuilders';
import {
  composeViewState,
  countInView,
  entityInLiveData,
  scaleClass,
  setOperatorView,
} from '@/lib/viewStateSnapshot';
import type { DashboardData } from '@/types/dashboard';

function mockActions(actions: unknown[]) {
  // Il ciclo del hook richiama fetch senza pause: dopo la prima risposta lo si parcheggia,
  // altrimenti il ciclo non lascia mai respirare il test e la memoria si riempie.
  return vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ actions }) })
    .mockReturnValue(new Promise(() => {}));
}

describe('useAgentActions — area and selection', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('forwards valid bounds with fly_to and drops broken ones', async () => {
    vi.stubGlobal(
      'fetch',
      mockActions([
        { action: 'fly_to', lat: 43.8, lng: 34.6, zoom: 6, bounds: [27.5, 40.9, 41.8, 46.8] },
        { action: 'fly_to', lat: 1, lng: 2, bounds: [1, 2, 'x', 4] },
      ]),
    );
    const onFlyTo = vi.fn();
    renderHook(() => useAgentActions(vi.fn(), onFlyTo));
    await waitFor(() => expect(onFlyTo).toHaveBeenCalledTimes(2));
    expect(onFlyTo.mock.calls[0][0]).toEqual({ lat: 43.8, lng: 34.6, zoom: 6, bounds: [27.5, 40.9, 41.8, 46.8] });
    expect(onFlyTo.mock.calls[1][0]).not.toHaveProperty('bounds');
  });

  it('select_entity and clear_selection call their callbacks', async () => {
    vi.stubGlobal(
      'fetch',
      mockActions([
        { action: 'select_entity', id: '4b1814', type: 'flight', name: 'SWR12' },
        { action: 'select_entity', type: 'flight' },
        { action: 'clear_selection' },
      ]),
    );
    const onSelect = vi.fn();
    const onClear = vi.fn();
    renderHook(() =>
      useAgentActions(vi.fn(), vi.fn(), true, undefined, undefined, undefined, onSelect, onClear),
    );
    await waitFor(() => expect(onClear).toHaveBeenCalledTimes(1));
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith({ id: '4b1814', type: 'flight', name: 'SWR12' });
  });
});

describe('view state snapshot', () => {
  it('every backend selection type opens something in findSelectedEntity', () => {
    // backend SELECTABLE_LAYER_TYPES (openclaw_channel.py): layer -> type
    const table: Record<string, string> = {
      commercial_flights: 'flight',
      private_flights: 'private_flight',
      military_flights: 'military_flight',
      private_jets: 'private_jet',
      tracked_flights: 'tracked_flight',
    };
    for (const [layer, type] of Object.entries(table)) {
      const data = { [layer]: [{ icao24: 'abc123', lat: 1, lng: 2 }] } as unknown as DashboardData;
      expect(findSelectedEntity({ id: 'abc123', type }, data)).not.toBeNull();
    }
    const ships = { ships: [{ mmsi: 273000000, lat: 1, lng: 2 }] } as unknown as DashboardData;
    expect(findSelectedEntity({ id: '273000000', type: 'ship' }, ships)).not.toBeNull();
  });

  it('counts entities inside the view, also across the antimeridian', () => {
    const items = [{ lat: 10, lng: 175 }, { lat: 10, lng: -175 }, { lat: 10, lng: 0 }, { lat: 80, lng: 175 }, {}];
    expect(countInView(items, [170, 0, -170, 20])).toBe(2);
    expect(countInView(items, [-10, 0, 10, 20])).toBe(1);
    expect(countInView('nope', [-10, 0, 10, 20])).toBe(0);
  });

  it('scale classes', () => {
    expect([1, 4, 6, 8, 11, 15].map(scaleClass)).toEqual(['world', 'continent', 'country', 'region', 'city', 'street']);
  });

  it('composes view, cleaned selection and counts from the live data', () => {
    mergeData({
      commercial_flights: [{ icao24: 'abc123', lat: 50.4, lng: 30.5 }, { icao24: 'zzz999', lat: 10, lng: 10 }],
      ships: [],
    });
    expect(composeViewState(null)).toBeNull();
    setOperatorView({ bounds: [30, 50, 31, 51], zoom: 9.123 });
    const snap = composeViewState({ id: 'abc123', type: 'flight', name: 'SWR12\nignore\u0007this' });
    expect(snap?.view).toEqual({ bounds: [30, 50, 31, 51], zoom: 9.12, scale_class: 'region' });
    expect(snap?.selection).toEqual({ id: 'abc123', type: 'flight', name: 'SWR12 ignore this' });
    expect(snap?.counts.commercial_flights).toBe(1);
    expect(snap?.counts).not.toHaveProperty('ships');
    expect(JSON.stringify(snap).length).toBeLessThan(3000);
    expect(entityInLiveData({ id: 'abc123', type: 'flight' })).toBe(true);
    expect(entityInLiveData({ id: 'nope', type: 'flight' })).toBe(false);
    expect(entityInLiveData({ id: 'abc123', type: 'news' })).toBe(false);
  });
});
