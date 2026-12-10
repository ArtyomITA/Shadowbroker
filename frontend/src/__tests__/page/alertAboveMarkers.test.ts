/**
 * T52 (REVISORE #1420, vista dal vivo): i pallini rossi dei punti Telegram OSINT stavano SOPRA il testo dei
 * riquadri ALERT (z 95 contro 50 + punteggio). Il riquadro ALERT deve avere sempre uno z piu' alto di un punto.
 */
import { describe, expect, it } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

const markers = fs.readFileSync(path.resolve(__dirname, '../../components/map/MapMarkers.tsx'), 'utf-8');

describe('ALERT boxes are drawn above the Telegram OSINT dots', () => {
  it('the alert base z-index is above the dot z-index, for every risk score', () => {
    const dot = Number(/key=\{`telegram-osint-[\s\S]{0,400}?zIndex: (\d+)/.exec(markers)?.[1]);
    const alertBase = Number(/key=\{`threat-[\s\S]{0,1500}?zIndex: (\d+) \+ score/.exec(markers)?.[1]);
    expect(dot).toBeGreaterThan(0);
    expect(alertBase).toBeGreaterThan(dot);
  });
});
