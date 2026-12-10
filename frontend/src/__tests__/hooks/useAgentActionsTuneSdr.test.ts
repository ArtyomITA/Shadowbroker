/**
 * Vergilius D7a: tune_sdr reaches the dashboard as a REQUEST for a tuning.
 *
 * The agent selects a public KiwiSDR receiver with a frequency and mode ready; nothing is opened and
 * nothing is heard until the operator presses TUNE IN (the consent dialog stays as it is).
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import * as fs from 'fs';
import * as path from 'path';

import { useAgentActions } from '@/hooks/useAgentActions';
import { kiwiTuneParam, parseTune, tuneLabel, tunedReceiverUrl } from '@/lib/kiwiTune';

const SRC_DIR = path.resolve(__dirname, '../../');
const readSource = (rel: string) => fs.readFileSync(path.join(SRC_DIR, rel), 'utf-8');

function mockActions(actions: unknown[]) {
  return vi
    .fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ actions }) })
    .mockReturnValue(new Promise(() => {}));
}

const SDR = {
  name: 'Roma 1', url: 'http://kiwi.example.org:8073', lat: 41.9, lon: 12.5,
  users: 1, users_max: 4, bands: '0-30000000', antenna: 'random wire', location: 'Roma, IT',
};

describe('useAgentActions — tune_sdr', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('hands the receiver with the validated tuning to the callback', async () => {
    vi.stubGlobal(
      'fetch',
      mockActions([{ action: 'tune_sdr', f: 'ignored', freq_khz: 7021.3, mode: 'CW', sdr: SDR }]),
    );
    const onTune = vi.fn();
    renderHook(() =>
      useAgentActions(vi.fn(), vi.fn(), true, undefined, undefined, undefined, undefined, undefined, onTune),
    );
    await waitFor(() => expect(onTune).toHaveBeenCalledTimes(1));
    expect(onTune.mock.calls[0][0]).toEqual({ ...SDR, tune: { freq_khz: 7021.3, mode: 'cw' } });
  });

  it('drops requests that do not look right, and never calls anything else', async () => {
    vi.stubGlobal(
      'fetch',
      mockActions([
        { action: 'tune_sdr', freq_khz: 7021.3, mode: 'cw' }, // no receiver
        { action: 'tune_sdr', freq_khz: 7021.3, mode: 'cw', sdr: { ...SDR, url: 'javascript:alert(1)' } },
        { action: 'tune_sdr', freq_khz: 7021.3, mode: 'cw', sdr: { ...SDR, url: 'file:///etc/passwd' } },
        { action: 'tune_sdr', freq_khz: 156800, mode: 'nbfm', sdr: SDR }, // above 30 MHz
        { action: 'tune_sdr', freq_khz: -5, mode: 'am', sdr: SDR },
        { action: 'tune_sdr', freq_khz: '7021', mode: 'am', sdr: SDR },
        { action: 'tune_sdr', freq_khz: 7021, mode: 'cw;rm', sdr: SDR },
        { action: 'tune_sdr', freq_khz: 7021, mode: 'cw', sdr: { ...SDR, lat: 'x' } },
        { action: 'tune_sdr', freq_khz: 10000, mode: 'am', sdr: SDR }, // the only good one
      ]),
    );
    const onTune = vi.fn();
    const onFly = vi.fn();
    const onSelect = vi.fn();
    renderHook(() =>
      useAgentActions(vi.fn(), onFly, true, undefined, undefined, undefined, onSelect, undefined, onTune),
    );
    await waitFor(() => expect(onTune).toHaveBeenCalledTimes(1));
    expect(onTune.mock.calls[0][0].tune).toEqual({ freq_khz: 10000, mode: 'am' });
    expect(onFly).not.toHaveBeenCalled();
    expect(onSelect).not.toHaveBeenCalled();
  });
});

describe('kiwiTune', () => {
  it('writes the address the way KiwiSDR reads it: ?f=<kHz><mode>', () => {
    expect(kiwiTuneParam({ freq_khz: 7021.3, mode: 'cw' })).toBe('7021.3cw');
    expect(kiwiTuneParam({ freq_khz: 10000, mode: 'am' })).toBe('10000am');
    expect(kiwiTuneParam({ freq_khz: 14070.123456, mode: 'cwn' })).toBe('14070.123cwn');
    expect(tuneLabel({ freq_khz: 7021.3, mode: 'cw' })).toBe('7021.3 kHz CW');
  });

  it('keeps the existing parameters and the callsign as before', () => {
    const tune = { freq_khz: 10000, mode: 'am' };
    expect(tunedReceiverUrl('http://h:8073', undefined, '')).toBe('http://h:8073');
    expect(tunedReceiverUrl('http://h:8073', undefined, 'IZ0ABC')).toBe('http://h:8073?n=IZ0ABC');
    expect(tunedReceiverUrl('http://h:8073', tune, '')).toBe('http://h:8073?f=10000am');
    expect(tunedReceiverUrl('http://h:8073', tune, 'IZ0 ABC')).toBe('http://h:8073?f=10000am&n=IZ0%20ABC');
    expect(tunedReceiverUrl('http://h:8073/?pw=1', tune, '')).toBe('http://h:8073/?pw=1&f=10000am');
  });

  it('accepts only 0-30 MHz and the modes the backend names', () => {
    expect(parseTune(30000, 'am')).toEqual({ freq_khz: 30000, mode: 'am' });
    expect(parseTune(30000.1, 'am')).toBeNull();
    for (const bad of [0, -1, NaN, Infinity, '10000', null, undefined]) expect(parseTune(bad, 'am')).toBeNull();
    for (const bad of ['', 'fm', 'cw&x=1', undefined, 5]) expect(parseTune(10000, bad)).toBeNull();
  });
});

describe('tune_sdr never opens anything by itself', () => {
  it('the dashboard only selects the receiver; the window opens from the operator click, after the consent', () => {
    const page = readSource('app/page.tsx');
    expect(page).toMatch(/\(sdr\) => setTrackedSdr\(sdr\),\s*(\{|\);)/); // D7a: the views object follows
    expect(page).not.toMatch(/window\.open/);

    const panel = readSource('components/WorldviewLeftPanel.tsx');
    expect(panel.match(/window\.open\(/g)?.length).toBe(1); // the only one: launchPopup
    expect(panel).toContain('tunedReceiverUrl(sdr.url, sdr.tune, callsign)');
    // launchPopup is reached only from openReceiver (after the consent check) and the consent dialog
    expect(panel.match(/launchPopup\(/g)?.length).toBe(2); // the two calls (the definition is `launchPopup =`)
    expect(panel).toContain("localStorage.getItem('kiwisdr_consent_v1') === '1'");
    expect(panel).toContain('TUNING REQUESTED');
    expect(panel).not.toMatch(/now listening|you are listening/i);
    // a new request on another receiver replaces the tracker (the old window closes), and the box says
    // whether the open window is on the requested tuning or on an older one
    expect(panel).toContain('key={trackedSdr.url || trackedSdr.name}');
    expect(panel).toContain('the receiver window is open on this tuning');
    expect(panel).toContain('open on another tuning: close it and press TUNE IN again');
  });

  it('the hook has no way to open a window or touch the consent', () => {
    const hook = readSource('hooks/useAgentActions.ts');
    expect(hook).not.toMatch(/window\.open|localStorage|kiwisdr_consent/);
  });
});
