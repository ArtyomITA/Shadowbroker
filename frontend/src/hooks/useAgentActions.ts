/**
 * useAgentActions — receives display actions pushed by the agent.
 *
 * Every browser view owns a replay cursor. A long poll removes the old 700ms
 * latency/rate-limit loop while ensuring iframe and pop-out both receive the
 * same actions. The backend still supports destructive polling for old clients.
 *
 * Vergilius additions:
 *   - `set_layers`  turn layers on/off, or show ONLY the ones named. This is
 *     what makes "hide everything except what I'm talking about" possible; the
 *     toggles live in React state, so nothing outside the browser could reach
 *     them before.
 *   - `highlight`   drop transient markers on specific entities.
 *   - `fly_to` may carry `bounds` [w, s, e, n]: frame an area (map_focus with
 *     radius_km/bounds) instead of a guessed zoom.
 *   - `select_entity` / `clear_selection`  open or close the card of an
 *     aircraft or ship the backend has already resolved in the live data.
 *   - `tune_sdr`  (D7a) select a public KiwiSDR receiver in the SDR TRACKER with a
 *     frequency and mode ready. It only REQUESTS the tuning: nothing is opened and
 *     nothing is heard until the operator presses TUNE IN (consent included).
 *   - `open_camera`  (D7a) open a public camera in the same fullscreen window a click on the map opens.
 *     The picture for the model travels in the command answer, not here.
 *   - `map_photo`    (D7a) take a picture of the map (only a visible window answers) and post it back.
 *   - The request stays open for up to 20 seconds and returns immediately when
 *     an action arrives, so delivery no longer waits for a timer tick.
 */

import { useEffect, useRef, useCallback } from 'react';
import { API_BASE } from '@/lib/api';
import { parseTune } from '@/lib/kiwiTune';
import type { ArticleReference } from '@/lib/newsArticles';
import type { KiwiSDR } from '@/types/dashboard';

export interface HighlightPoint {
  id?: string;
  lat: number;
  lng: number;
  label?: string;
}

interface AgentAction {
  seq?: number;
  action: string;
  source?: string;
  lat?: number;
  lng?: number;
  sentinel2?: Record<string, unknown>;
  preset?: string;
  caption?: string | null;
  ts?: number;
  // fly_to extras
  zoom?: number;
  bounds?: [number, number, number, number];
  aoi_id?: string;
  // set_layers
  on?: string[];
  off?: string[];
  solo?: boolean;
  reset?: boolean;
  // highlight
  points?: HighlightPoint[];
  ttl_seconds?: number;
  // open_article (port 7598af7)
  article?: ArticleReference;
  // select_entity: id/type are our selection types (findSelectedEntity)
  id?: string;
  type?: string;
  name?: string;
  // tune_sdr (D7a): the receiver from the public directory and the requested tuning
  sdr?: Partial<KiwiSDR>;
  freq_khz?: number;
  mode?: string;
  // open_camera (D7a): what the camera window needs (the id is `id`, the name is `name`)
  source_agency?: string;
  media_url?: string;
  media_type?: string;
  // map_photo (D7a): the number the picture is posted back under
  request_id?: string;
}

/** The camera the agent opened; the shape the fullscreen camera window already reads from a clicked camera. */
export interface AgentCamera {
  id: string;
  name: string;
  source_agency: string;
  media_url: string;
  media_type: string;
}

/** Views the agent can ask for besides the map moves: one object so the positional list stops growing. */
export interface AgentViewCallbacks {
  openCamera?: (camera: AgentCamera) => void;
  /** map_photo: take a picture of the map and post it back under this request number. */
  mapPhoto?: (requestId: string) => void;
}

export interface AgentEntitySelection {
  id: string;
  type: string;
  name?: string;
}

function validBounds(value: unknown): value is [number, number, number, number] {
  return Array.isArray(value) && value.length === 4 && value.every((v) => typeof v === 'number' && Number.isFinite(v));
}

/** The receiver the agent named, with the requested tuning; null when anything does not look right. */
function tunedSdr(action: AgentAction): KiwiSDR | null {
  const sdr = action.sdr;
  const tune = parseTune(action.freq_khz, action.mode);
  if (!sdr || typeof sdr !== 'object' || !tune) return null;
  if (typeof sdr.lat !== 'number' || typeof sdr.lon !== 'number' || !Number.isFinite(sdr.lat) || !Number.isFinite(sdr.lon)) return null;
  if (typeof sdr.name !== 'string' || typeof sdr.url !== 'string' || !/^https?:\/\//i.test(sdr.url)) return null;
  return { ...sdr, lat: sdr.lat, lon: sdr.lon, name: sdr.name, url: sdr.url, tune };
}

/** The camera the agent named; null when anything does not look right (the address must be http or https). */
function openedCamera(action: AgentAction): AgentCamera | null {
  const { id, name, source_agency: agency, media_url: url, media_type: type } = action;
  if (typeof id !== 'string' || !id || typeof url !== 'string' || !/^https?:\/\//i.test(url)) return null;
  return {
    id,
    name: typeof name === 'string' ? name : '',
    source_agency: typeof agency === 'string' ? agency : '',
    media_url: url,
    media_type: typeof type === 'string' && type ? type : 'image',
  };
}

const LONG_POLL_MS = 20_000;
const RETRY_MS = 750;
// Vergilius (focus a vista appena nata): the embedded map is opened BY the
// very command it should obey, so it is born after that command was pushed.
// On its first call it asks for the view commands of the last minute and a
// half (only the newest of each kind) instead of starting deaf to the past.
const REPLAY_RECENT_S = 90;

/**
 * @param onShowImage — agent wants to display satellite imagery for a point.
 * @param onFlyTo — agent wants to centre the map without opening imagery.
 * @param onSetLayers — agent wants to change which layers are visible.
 *   `solo` means "these and nothing else"; `reset` restores the operator's own
 *   selection from before the agent touched it.
 * @param onHighlight — agent wants to mark specific entities. An empty array
 *   clears the marks.
 * @param onOpenArticle — agent wants to open the dossier of a news item that is
 *   already in the feed (never an arbitrary URL).
 * @param onSelectEntity — agent wants to open the card of an aircraft or ship.
 * @param onClearSelection — agent wants to close the open card.
 * @param onTuneSdr — agent asks for a receiver tuned on a frequency (the SDR TRACKER shows it;
 *   the operator presses TUNE IN to listen). `sdr.tune` carries the validated tuning.
 * @param views — D7a views: `openCamera` opens a public camera window.
 */
export function useAgentActions(
  onShowImage: (coords: { lat: number; lng: number }) => void,
  onFlyTo?: (coords: { lat: number; lng: number; zoom?: number; bounds?: [number, number, number, number] }) => void,
  enabled = true,
  onSetLayers?: (change: { on: string[]; off: string[]; solo: boolean; reset: boolean }) => void,
  onHighlight?: (points: HighlightPoint[], ttlSeconds: number) => void,
  onOpenArticle?: (article: ArticleReference) => void,
  onSelectEntity?: (entity: AgentEntitySelection) => void,
  onClearSelection?: () => void,
  onTuneSdr?: (sdr: KiwiSDR) => void,
  views?: AgentViewCallbacks,
) {
  const onShowImageRef = useRef(onShowImage);
  onShowImageRef.current = onShowImage;
  const onFlyToRef = useRef(onFlyTo);
  onFlyToRef.current = onFlyTo;
  const onSetLayersRef = useRef(onSetLayers);
  onSetLayersRef.current = onSetLayers;
  const onHighlightRef = useRef(onHighlight);
  onHighlightRef.current = onHighlight;
  const onOpenArticleRef = useRef(onOpenArticle);
  onOpenArticleRef.current = onOpenArticle;
  const onSelectEntityRef = useRef(onSelectEntity);
  onSelectEntityRef.current = onSelectEntity;
  const onClearSelectionRef = useRef(onClearSelection);
  onClearSelectionRef.current = onClearSelection;
  const onTuneSdrRef = useRef(onTuneSdr);
  onTuneSdrRef.current = onTuneSdr;
  const viewsRef = useRef(views);
  viewsRef.current = views;

  const cursorRef = useRef(-1);

  const applyActions = useCallback((actions: AgentAction[]) => {
    for (const action of actions) {
      if (action.action === 'show_image' && action.lat != null && action.lng != null) {
        onShowImageRef.current({ lat: action.lat, lng: action.lng });
      } else if (
        action.action === 'fly_to' &&
        action.lat != null &&
        action.lng != null
      ) {
        onFlyToRef.current?.({
          lat: action.lat,
          lng: action.lng,
          zoom: action.zoom,
          ...(validBounds(action.bounds) ? { bounds: action.bounds } : {}),
        });
      } else if (action.action === 'set_layers') {
        onSetLayersRef.current?.({
          on: action.on ?? [],
          off: action.off ?? [],
          solo: action.solo ?? false,
          reset: action.reset ?? false,
        });
      } else if (action.action === 'highlight') {
        onHighlightRef.current?.(action.points ?? [], action.ttl_seconds ?? 120);
      } else if (action.action === 'open_article' && action.article && typeof action.article === 'object') {
        onOpenArticleRef.current?.(action.article);
      } else if (action.action === 'select_entity' && action.id && action.type) {
        onSelectEntityRef.current?.({ id: String(action.id), type: String(action.type), name: action.name });
      } else if (action.action === 'clear_selection') {
        onClearSelectionRef.current?.();
      } else if (action.action === 'tune_sdr') {
        const sdr = tunedSdr(action);
        if (sdr) onTuneSdrRef.current?.(sdr);
      } else if (action.action === 'open_camera') {
        const camera = openedCamera(action);
        if (camera) viewsRef.current?.openCamera?.(camera);
      } else if (action.action === 'map_photo') {
        if (typeof action.request_id === 'string' && /^[A-Za-z0-9_-]{8,64}$/.test(action.request_id)) {
          viewsRef.current?.mapPhoto?.(action.request_id);
        }
      }
    }
  }, []);

  const poll = useCallback(async (signal: AbortSignal) => {
    try {
      const params = new URLSearchParams({
        after: String(cursorRef.current),
        wait_ms: String(LONG_POLL_MS),
      });
      // Vergilius (focus a vista appena nata): solo la PRIMA chiamata.
      if (cursorRef.current < 0) params.set('replay_recent', String(REPLAY_RECENT_S));
      const res = await fetch(`${API_BASE}/api/ai/agent-actions?${params}`, {
        signal,
        cache: 'no-store',
      });
      if (!res.ok) return false;
      const data = await res.json();
      const actions: AgentAction[] = data.actions || [];
      if (typeof data.cursor === 'number') cursorRef.current = data.cursor;
      applyActions(actions);
      return true;
    } catch (cause) {
      if (signal.aborted) return true;
      return false;
    }
  }, [applyActions]);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const loop = async () => {
      if (controller.signal.aborted) return;
      const ok = await poll(controller.signal);
      if (controller.signal.aborted) return;
      if (ok) void loop();
      else retryTimer = setTimeout(() => void loop(), RETRY_MS);
    };
    void loop();
    return () => {
      controller.abort();
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [enabled, poll]);
}
