// @vitest-environment node
/**
 * Difetto n.13 (catalogo T47): etichette da 7-8 px (EST. POSITION - OSINT sotto le portaerei, cifre delle misure,
 * scritte verticali delle linguette laterali, avvisi). Sotto i 9 px non si leggono in uno screenshot ridotto.
 */
import { describe, expect, it } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

const read = (p: string) => fs.readFileSync(path.resolve(__dirname, '../..', p), 'utf-8');

describe('map and HUD labels are at least 9 px', () => {
  it('carrier "EST. POSITION" label is 10 px', () => {
    const m = read('components/map/MapMarkers.tsx');
    expect(m).toMatch(/fontSize: '10px', letterSpacing: '1px' \}\}>\s*EST\. POSITION/);
    expect(m).not.toMatch(/fontSize: '[5-8]px'/);
  });

  it.each([
    'components/map/layers/MeasurementLayers.tsx',
    'app/page.tsx',
    'components/PredictionsPanel.tsx',
    'components/GtTopAlertsStrip.tsx',
  ])('%s has no text-[5..8px]', (p) => {
    expect(read(p)).not.toMatch(/text-\[[5-8]px\]/);
  });
});
