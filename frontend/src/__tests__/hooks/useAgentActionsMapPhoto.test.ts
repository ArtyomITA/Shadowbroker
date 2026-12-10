/**
 * Vergilius D7a: map_photo reaches the dashboard as a REQUEST for a picture of the map under a request number.
 * The hook only validates the number and hands it to the callback; the picture is taken and posted by lib/mapPhoto.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import * as fs from 'fs';
import * as path from 'path';

import { useAgentActions } from '@/hooks/useAgentActions';

const SRC_DIR = path.resolve(__dirname, '../../');
const readSource = (rel: string) => fs.readFileSync(path.join(SRC_DIR, rel), 'utf-8');

function mockActions(actions: unknown[]) {
  return vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ actions }) })
    .mockReturnValue(new Promise(() => {}));
}

describe('useAgentActions: map_photo', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('hands the request number to the callback and calls nothing else', async () => {
    vi.stubGlobal('fetch', mockActions([{ action: 'map_photo', source: 'map_photo', request_id: 'Ab3-_xYz12Qw' }]));
    const onMapPhoto = vi.fn();
    const onOpenCamera = vi.fn();
    const onFly = vi.fn();
    renderHook(() =>
      useAgentActions(vi.fn(), onFly, true, undefined, undefined, undefined, undefined, undefined, undefined, {
        mapPhoto: onMapPhoto,
        openCamera: onOpenCamera,
      }),
    );
    await waitFor(() => expect(onMapPhoto).toHaveBeenCalledTimes(1));
    expect(onMapPhoto).toHaveBeenCalledWith('Ab3-_xYz12Qw');
    expect(onOpenCamera).not.toHaveBeenCalled();
    expect(onFly).not.toHaveBeenCalled();
  });

  it('drops numbers that do not look like ours', async () => {
    vi.stubGlobal(
      'fetch',
      mockActions([
        { action: 'map_photo' },
        { action: 'map_photo', request_id: '' },
        { action: 'map_photo', request_id: 12345678 },
        { action: 'map_photo', request_id: 'short' },
        { action: 'map_photo', request_id: 'has space in it!' },
        { action: 'map_photo', request_id: '../../etc/passwd' },
        { action: 'map_photo', request_id: 'x'.repeat(80) },
        { action: 'map_photo', request_id: 'GoodId_12345' },
      ]),
    );
    const onMapPhoto = vi.fn();
    renderHook(() =>
      useAgentActions(vi.fn(), vi.fn(), true, undefined, undefined, undefined, undefined, undefined, undefined, {
        mapPhoto: onMapPhoto,
      }),
    );
    await waitFor(() => expect(onMapPhoto).toHaveBeenCalledTimes(1));
    expect(onMapPhoto).toHaveBeenCalledWith('GoodId_12345');
  });

  it('without the views object the action is ignored without errors', async () => {
    vi.stubGlobal('fetch', mockActions([{ action: 'map_photo', request_id: 'GoodId_12345' }]));
    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    renderHook(() => useAgentActions(vi.fn(), vi.fn(), true));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  });
});

describe('map_photo is wired from the page to the map', () => {
  it('the page answers with takeMapPhoto and the viewer registers its map only when ready', () => {
    const page = readSource('app/page.tsx');
    expect(page).toMatch(/mapPhoto: \(requestId\) => \{\s*void takeMapPhoto\(requestId\);/);
    const viewer = readSource('components/MaplibreViewer.tsx');
    expect(viewer).toMatch(/mapReady \? registerMapPhotoSource\(\(\) => mapRef\.current\?\.getMap\(\) \?\? null\) : undefined/);
  });

  it('the hook still touches no document, storage or window.open', () => {
    const hook = readSource('hooks/useAgentActions.ts');
    expect(hook).not.toMatch(/window\.open|localStorage|document\./);
    expect(hook.match(/fetch\(/g)?.length).toBe(1);
  });
});
