/**
 * Finestre di primo avvio (n.18): MISSION BRIEFING, STARTUP CACHE e registro delle novita' comparivano una dopo
 * l'altra, a pagina intera, ognuna da chiudere. Ora ne compare UNA per caricamento della pagina, nell'ordine
 * onboarding, avviso cache, novita'. Chiudere una non la riapre; le altre non sono perse (la loro chiave di
 * "gia' vista" resta libera) e compaiono al caricamento successivo.
 */
export type FirstRunModal = 'onboarding' | 'warmup' | 'changelog' | null;

export interface FirstRunState {
  incorporato: boolean;
  showOnboarding: boolean;
  showWarmupNotice: boolean;
  showChangelog: boolean;
  /** una finestra di primo avvio e' gia' stata chiusa in questo caricamento */
  dismissedOne: boolean;
}

export function pickFirstRunModal(s: FirstRunState): FirstRunModal {
  if (s.incorporato) return null;
  if (s.showOnboarding) return 'onboarding';
  if (s.dismissedOne) return null;
  if (s.showWarmupNotice) return 'warmup';
  if (s.showChangelog) return 'changelog';
  return null;
}
