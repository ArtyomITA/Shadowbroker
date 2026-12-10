// @vitest-environment node
/**
 * Vergilius D7a: the dashboard takes one frame of the map and posts it back, only when the tab is visible,
 * only inside a render event, shrunk to 1280 px on the long side, and says why when it cannot.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

import { MAP_PHOTO_MAX_EDGE, encodeJpeg, registerMapPhotoSource, takeMapPhoto } from '@/lib/mapPhoto';

const SRC_DIR = path.resolve(__dirname, '../../');

function fakeCanvas(width: number, height: number, dataUrls: string[] | Error = ['data:image/jpeg;base64,QUJD']) {
  const drawn: unknown[][] = [];
  const canvas: Record<string, unknown> = {
    width,
    height,
    getContext: () => ({ fillStyle: '', fillRect: () => undefined, drawImage: (...a: unknown[]) => drawn.push(a) }),
    toDataURL: vi.fn(() => {
      if (dataUrls instanceof Error) throw dataUrls;
      return dataUrls.length > 1 ? (dataUrls.shift() as string) : dataUrls[0];
    }),
  };
  return { canvas, drawn };
}

function fakeMap(source: HTMLCanvasElement, opts: { neverRenders?: boolean } = {}) {
  let listener: (() => void) | null = null;
  return {
    once: (_type: 'render', fn: () => void) => {
      listener = fn;
    },
    triggerRepaint: () => {
      if (!opts.neverRenders) listener?.();
    },
    getCanvas: () => source,
  };
}

let out: ReturnType<typeof fakeCanvas>;
let posted: Record<string, unknown>[];
let unregister: () => void;

function setup(visibility: string, outCanvas = fakeCanvas(1, 1)) {
  out = outCanvas;
  vi.stubGlobal('document', { visibilityState: visibility, createElement: () => out.canvas });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init: { body: string }) => {
      posted.push(JSON.parse(init.body));
      return { ok: true };
    }),
  );
}

describe('takeMapPhoto', () => {
  beforeEach(() => {
    posted = [];
  });
  afterEach(() => {
    unregister?.();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('shrinks a big frame to 1280 px on the long side and posts it under the request number', async () => {
    setup('visible');
    const src = fakeCanvas(2560, 1440).canvas as unknown as HTMLCanvasElement;
    unregister = registerMapPhotoSource(() => fakeMap(src));
    await takeMapPhoto('GoodId_12345');
    expect(posted).toEqual([{ request_id: 'GoodId_12345', image_base64: 'QUJD', width: 1280, height: 720 }]);
    expect(out.drawn[0]).toEqual([src, 0, 0, 1280, 720]);
    expect((out.canvas.toDataURL as ReturnType<typeof vi.fn>).mock.calls[0]).toEqual(['image/jpeg', 0.82]);
    expect(MAP_PHOTO_MAX_EDGE).toBe(1280);
  });

  it('keeps a small frame at its own size', async () => {
    setup('visible');
    unregister = registerMapPhotoSource(() => fakeMap(fakeCanvas(800, 600).canvas as unknown as HTMLCanvasElement));
    await takeMapPhoto('GoodId_12345');
    expect(posted[0]).toMatchObject({ width: 800, height: 600 });
  });

  it('a hidden tab stays silent so the visible window can answer', async () => {
    setup('hidden');
    unregister = registerMapPhotoSource(() => fakeMap(fakeCanvas(800, 600).canvas as unknown as HTMLCanvasElement));
    await takeMapPhoto('GoodId_12345');
    expect(posted).toEqual([]);
  });

  it('a request number that is not ours posts nothing', async () => {
    setup('visible');
    unregister = registerMapPhotoSource(() => fakeMap(fakeCanvas(800, 600).canvas as unknown as HTMLCanvasElement));
    for (const bad of ['', 'short', 'has space in it', '../../x']) await takeMapPhoto(bad);
    expect(posted).toEqual([]);
  });

  it('no map yet: says so instead of leaving the model to wait', async () => {
    setup('visible');
    unregister = registerMapPhotoSource(() => null);
    await takeMapPhoto('GoodId_12345');
    expect(posted).toEqual([{ request_id: 'GoodId_12345', error: 'the map is not ready' }]);
  });

  it('a canvas the browser refuses to read (tainted) is reported, not described', async () => {
    setup('visible', fakeCanvas(1, 1, new Error('The canvas has been tainted by cross-origin data.')));
    unregister = registerMapPhotoSource(() => fakeMap(fakeCanvas(800, 600).canvas as unknown as HTMLCanvasElement));
    await takeMapPhoto('GoodId_12345');
    expect(posted).toHaveLength(1);
    expect(posted[0].request_id).toBe('GoodId_12345');
    expect(String(posted[0].error)).toContain('tainted');
    expect(posted[0].image_base64).toBeUndefined();
  });

  it('a map that never draws a frame times out with a reason', async () => {
    vi.useFakeTimers();
    setup('visible');
    unregister = registerMapPhotoSource(() => fakeMap(fakeCanvas(800, 600).canvas as unknown as HTMLCanvasElement, { neverRenders: true }));
    const done = takeMapPhoto('GoodId_12345');
    await vi.advanceTimersByTimeAsync(4500);
    await done;
    expect(posted).toEqual([{ request_id: 'GoodId_12345', error: 'the map did not draw a frame' }]);
  });

  it('an empty frame is an error', async () => {
    setup('visible');
    unregister = registerMapPhotoSource(() => fakeMap(fakeCanvas(0, 0).canvas as unknown as HTMLCanvasElement));
    await takeMapPhoto('GoodId_12345');
    expect(posted).toEqual([{ request_id: 'GoodId_12345', error: 'the map has no size' }]);
  });
});

describe('encodeJpeg', () => {
  it('tries a lower quality when the first is over the 2 MB cap, and refuses when both are', () => {
    const big = 'data:image/jpeg;base64,' + 'A'.repeat(Math.ceil((2 * 1024 * 1024 * 4) / 3) + 8);
    const ok = fakeCanvas(10, 10, [big, 'data:image/jpeg;base64,QUJD']);
    expect(encodeJpeg(ok.canvas as unknown as HTMLCanvasElement)).toBe('QUJD');
    expect((ok.canvas.toDataURL as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[1])).toEqual([0.82, 0.6]);
    const bad = fakeCanvas(10, 10, [big, big, big]);
    expect(() => encodeJpeg(bad.canvas as unknown as HTMLCanvasElement)).toThrow('too large');
  });
});

describe('what the code does not do', () => {
  it('reads no cookie, storage or other host: one POST to our own backend', () => {
    const src = fs.readFileSync(path.join(SRC_DIR, 'lib/mapPhoto.ts'), 'utf-8');
    expect(src).not.toMatch(/localStorage|sessionStorage|document\.cookie|window\.open|XMLHttpRequest/);
    expect(src.match(/fetch\(/g)?.length).toBe(1);
    expect(src).toContain('/api/ai/map-photo');
    expect(src).toContain("document.visibilityState !== 'visible'");
  });
});
