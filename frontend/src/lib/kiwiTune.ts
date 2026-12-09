/**
 * Vergilius D7a: the tuning the agent asked for on a KiwiSDR receiver.
 *
 * The agent only REQUESTS a tuning (`tune_sdr`): the dashboard selects the receiver and remembers
 * frequency and mode. Nothing is opened and nothing is heard until the operator presses TUNE IN
 * (consent dialog included). The address is built here from the validated numbers, never taken
 * from the text the backend sent.
 *
 * KiwiSDR address syntax (jks-prv/KiwiSDR, openwebrx.js parse_freq_pb_mode_zoom):
 * `?f=<kHz><mode>`, e.g. `?f=7021.3cw`; modes are those of kiwi.js modes_lc.
 */

export interface SdrTune {
  freq_khz: number;
  mode: string;
}

// The modes the backend can name (radio_smeter.PASSBANDS); all of them exist in KiwiSDR.
const KIWI_MODES = new Set(['am', 'amn', 'sam', 'usb', 'lsb', 'cw', 'cwn', 'nbfm']);
// A KiwiSDR receives 0-30 MHz only (the backend refuses more: nothing to tune above).
export const KIWI_MAX_KHZ = 30000;

/** A request that looks right becomes a tune, anything else is dropped (null). */
export function parseTune(freqKhz: unknown, mode: unknown): SdrTune | null {
  if (typeof freqKhz !== 'number' || !Number.isFinite(freqKhz) || freqKhz <= 0 || freqKhz > KIWI_MAX_KHZ) return null;
  const m = typeof mode === 'string' ? mode.trim().toLowerCase() : '';
  if (!KIWI_MODES.has(m)) return null;
  return { freq_khz: freqKhz, mode: m };
}

/** The `f` value: `<kHz><mode>` with at most three decimals, no trailing zeros. */
export function kiwiTuneParam(tune: SdrTune): string {
  return `${Number(tune.freq_khz.toFixed(3))}${tune.mode}`;
}

/** What the operator reads: `7021.3 kHz CW`. */
export function tuneLabel(tune: SdrTune): string {
  return `${Number(tune.freq_khz.toFixed(3))} kHz ${tune.mode.toUpperCase()}`;
}

/** The receiver address, tuned when a tune is given, with the callsign as before (`n=`). */
export function tunedReceiverUrl(url: string, tune: SdrTune | undefined, callsign: string): string {
  const withN = (base: string) =>
    callsign ? `${base}${base.includes('?') ? '&' : '?'}n=${encodeURIComponent(callsign)}` : base;
  if (!tune) return withN(url);
  return withN(`${url}${url.includes('?') ? '&' : '?'}f=${kiwiTuneParam(tune)}`);
}
