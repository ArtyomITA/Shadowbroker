/**
 * Vergilius (scheda 60): fly_to with bounds, select_entity, clear_selection
 * reach the dashboard callbacks, and the view-state helpers.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

import { useAgentActions } from '@/hooks/useAgentActions';

function mockActions(actions: unknown[]) {
  return vi.fn().mockResolvedValue({ ok: true, json: async () => ({ actions }) });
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
});
