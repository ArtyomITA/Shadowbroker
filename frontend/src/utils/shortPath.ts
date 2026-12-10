/**
 * Mostra di un percorso locale solo gli ultimi segmenti ("…/data/operator_api_keys.env"): il percorso intero
 * (lettera del disco, cartelle, nome utente) si vede nelle schermate e nelle immagini (n.17).
 * L'operatore lo rivede intero con "show full paths" nelle Impostazioni.
 */
export function shortPath(p: string, keep = 2): string {
  const parts = p.split(/[\\/]+/).filter(Boolean);
  if (parts.length <= keep) return p;
  return `…/${parts.slice(-keep).join('/')}`;
}
