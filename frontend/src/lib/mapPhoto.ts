/**
 * Vergilius D7a: map_photo. The model asks for a picture of the map; the backend queues an action with a request
 * number; the dashboard that is VISIBLE draws one frame of the map, shrinks it (JPEG, long side 1280 px) and posts
 * it back once. Only the map canvas is in the picture: panels, cards, popups and HTML markers are not.
 */
import { API_BASE } from '@/lib/api';

/** The small part of the maplibre map that a photo needs. */
export interface PhotoMap {
  once: (type: 'render', listener: () => void) => unknown;
  triggerRepaint: () => void;
  getCanvas: () => HTMLCanvasElement;
}

export const MAP_PHOTO_MAX_EDGE = 1280;
const MAX_BYTES = 2 * 1024 * 1024; // the backend refuses more
const RENDER_WAIT_MS = 4000;
const REQUEST_ID = /^[A-Za-z0-9_-]{8,64}$/;

let getMap: (() => PhotoMap | null) | null = null;

/** The map viewer registers itself here; the returned function removes it again. */
export function registerMapPhotoSource(source: () => PhotoMap | null): () => void {
  getMap = source;
  return () => {
    if (getMap === source) getMap = null;
  };
}

/** The picture is only taken inside a render event: a WebGL canvas read outside its frame is blank. */
function nextFrame(map: PhotoMap): Promise<HTMLCanvasElement> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('the map did not draw a frame')), RENDER_WAIT_MS);
    map.once('render', () => {
      clearTimeout(timer);
      try {
        resolve(snapshot(map.getCanvas()));
      } catch (e) {
        reject(e);
      }
    });
    map.triggerRepaint();
  });
}

/** Copy the frame into a small 2D canvas right away (same task as the render event). */
function snapshot(src: HTMLCanvasElement): HTMLCanvasElement {
  const w = src.width;
  const h = src.height;
  if (!(w > 0 && h > 0)) throw new Error('the map has no size');
  const k = Math.min(1, MAP_PHOTO_MAX_EDGE / Math.max(w, h));
  const out = document.createElement('canvas');
  out.width = Math.max(1, Math.round(w * k));
  out.height = Math.max(1, Math.round(h * k));
  const ctx = out.getContext('2d');
  if (!ctx) throw new Error('no 2D canvas');
  ctx.fillStyle = '#0a0a0f'; // JPEG has no transparency
  ctx.fillRect(0, 0, out.width, out.height);
  ctx.drawImage(src, 0, 0, out.width, out.height);
  return out;
}

/** JPEG as base64 without the data: prefix; a second, lower quality only if the first is over the cap. */
export function encodeJpeg(canvas: HTMLCanvasElement): string {
  for (const quality of [0.82, 0.6]) {
    const b64 = canvas.toDataURL('image/jpeg', quality).split(',')[1] ?? '';
    if (b64 && (b64.length * 3) / 4 <= MAX_BYTES) return b64;
  }
  throw new Error('the picture is too large');
}

function post(body: Record<string, unknown>): Promise<unknown> {
  return fetch(`${API_BASE}/api/ai/map-photo`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }).catch(() => undefined); // another window may have answered first (409); nothing to do either way
}

/**
 * Answer one request. A hidden tab stays silent on purpose: an answer from it would close the request before the
 * visible window can reply. A visible tab that fails says why, so the model hears "not seen" at once.
 */
export async function takeMapPhoto(requestId: string): Promise<void> {
  if (!REQUEST_ID.test(requestId)) return;
  if (typeof document === 'undefined' || document.visibilityState !== 'visible') return;
  try {
    const map = getMap?.();
    if (!map) throw new Error('the map is not ready');
    const canvas = await nextFrame(map);
    await post({ request_id: requestId, image_base64: encodeJpeg(canvas), width: canvas.width, height: canvas.height });
  } catch (e) {
    const why = e instanceof Error && e.message ? e.message : 'the map could not be read';
    await post({ request_id: requestId, error: why.slice(0, 100) });
  }
}
