/**
 * Vergilius D7a: open_camera opens the public camera in the same fullscreen window a click on the map opens.
 *
 * The picture for the model travels in the command answer, not through this hook: the hook only validates the
 * action and hands the camera to the callback.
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

const CAM = {
  action: 'open_camera', id: 'cam-1', name: 'Via Roma 1', source_agency: 'Comune',
  media_url: 'https://cam.example.org/a.jpg', media_type: 'image',
};

function mount(onOpenCamera: ReturnType<typeof vi.fn>, others: ReturnType<typeof vi.fn>[] = []) {
  const [onFly = vi.fn(), onSelect = vi.fn(), onTune = vi.fn()] = others;
  renderHook(() =>
    useAgentActions(vi.fn(), onFly, true, undefined, undefined, undefined, onSelect, undefined, onTune, {
      openCamera: onOpenCamera,
    }),
  );
}

describe('useAgentActions — open_camera', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('hands the camera, as the camera window reads it, to the callback', async () => {
    vi.stubGlobal('fetch', mockActions([CAM]));
    const onOpen = vi.fn();
    mount(onOpen);
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(onOpen.mock.calls[0][0]).toEqual({
      id: 'cam-1', name: 'Via Roma 1', source_agency: 'Comune',
      media_url: 'https://cam.example.org/a.jpg', media_type: 'image',
    });
  });

  it('drops requests that do not look right and calls nothing else', async () => {
    vi.stubGlobal(
      'fetch',
      mockActions([
        { ...CAM, id: '' },
        { ...CAM, id: 7 },
        { ...CAM, media_url: 'javascript:alert(1)' },
        { ...CAM, media_url: 'file:///etc/passwd' },
        { ...CAM, media_url: undefined },
        { ...CAM, id: 'cam-ok', name: 5, source_agency: null, media_type: '' }, // the only good one: odd extras are cleaned
      ]),
    );
    const onOpen = vi.fn();
    const others = [vi.fn(), vi.fn(), vi.fn()];
    mount(onOpen, others);
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(onOpen.mock.calls[0][0]).toEqual({
      id: 'cam-ok', name: '', source_agency: '', media_url: 'https://cam.example.org/a.jpg', media_type: 'image',
    });
    for (const other of others) expect(other).not.toHaveBeenCalled();
  });

  it('without the views object the action is ignored without errors', async () => {
    vi.stubGlobal('fetch', mockActions([CAM]));
    const fetchMock = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    renderHook(() => useAgentActions(vi.fn(), vi.fn(), true));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  });
});

describe('open_camera reaches the same window as a click', () => {
  it('the dashboard sets a cctv selection with the props the window reads, and nothing is fetched by the page', () => {
    const page = readSource('app/page.tsx');
    expect(page).toMatch(/openCamera: \(cam\) =>\s*setSelectedEntity\(\{\s*id: cam\.id,\s*type: 'cctv'/);
    expect(page).toContain('source_agency: cam.source_agency, media_url: cam.media_url, media_type: cam.media_type');
    const viewer = readSource('components/MaplibreViewer.tsx');
    expect(viewer).toContain("selectedEntity?.type === 'cctv'");
    expect(viewer).toContain('props.source_agency');
  });

  it('the hook opens nothing by itself and fetches nothing but the action list', () => {
    const hook = readSource('hooks/useAgentActions.ts');
    expect(hook).not.toMatch(/window\.open|localStorage|document\./);
    expect(hook.match(/fetch\(/g)?.length).toBe(1);
  });
});
