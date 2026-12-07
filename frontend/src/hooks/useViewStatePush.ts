/**
 * Vergilius (scheda 60): push "what the operator is looking at" to the backend
 * so the model can read it with get_view_state.
 *
 * Sent after the map settles, the selection changes or the layers change
 * (debounce 2 s, at least 5 s between two posts), plus a heartbeat every 60 s
 * while the page is visible, so an old snapshot (stale on the backend after
 * 120 s) really means the map is closed or hidden.
 */
import { useEffect, useRef } from 'react';
import { API_BASE } from '@/lib/api';
import { composeViewState, OPERATOR_VIEW_EVENT } from '@/lib/viewStateSnapshot';
import type { SelectedEntity } from '@/types/dashboard';

const DEBOUNCE_MS = 2_000;
const MIN_INTERVAL_MS = 5_000;
const HEARTBEAT_MS = 60_000;

export function useViewStatePush(selected: SelectedEntity | null, layersKey: unknown, enabled = true) {
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const lastSentRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleRef = useRef<() => void>(() => {});

  useEffect(() => {
    if (!enabled) return;
    const send = () => {
      timerRef.current = null;
      const wait = lastSentRef.current + MIN_INTERVAL_MS - Date.now();
      if (wait > 0) {
        timerRef.current = setTimeout(send, wait);
        return;
      }
      const snapshot = composeViewState(selectedRef.current);
      if (!snapshot) return;
      lastSentRef.current = Date.now();
      fetch(`${API_BASE}/api/ai/view-state`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(snapshot),
      }).catch(() => {});
    };
    const schedule = () => {
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(send, DEBOUNCE_MS);
    };
    scheduleRef.current = schedule;
    const heartbeat = setInterval(() => {
      if (typeof document === 'undefined' || document.visibilityState === 'visible') schedule();
    }, HEARTBEAT_MS);
    window.addEventListener(OPERATOR_VIEW_EVENT, schedule);
    document.addEventListener('visibilitychange', schedule);
    schedule();
    return () => {
      window.removeEventListener(OPERATOR_VIEW_EVENT, schedule);
      document.removeEventListener('visibilitychange', schedule);
      clearInterval(heartbeat);
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = null;
      scheduleRef.current = () => {};
    };
  }, [enabled]);

  useEffect(() => {
    scheduleRef.current();
  }, [selected, layersKey]);
}
