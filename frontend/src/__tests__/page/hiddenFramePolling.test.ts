// @vitest-environment node
// n.3: chiuso il pannello, Odysseus lascia l'iframe con display:none (document.hidden resta falso):
// il polling dei dati continuava a vuoto. Un frame che non disegna conta come scheda nascosta.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const src = readFileSync(join(__dirname, '..', '..', 'hooks/useDataPolling.ts'), 'utf8').replace(/\r\n/g, '\n');

describe('polling stops when the frame does not paint (n.3)', () => {
  it('uses one hidden path for visibilitychange and for an idle frame', () => {
    expect(src).toContain('const applyHidden = (hidden: boolean) => {');
    expect(src).toContain('const onVisibilityChange = () => applyHidden(document.hidden || frameIdle);');
    expect(src).toContain('applyHidden(idle || document.hidden)');
  });

  it('probes with requestAnimationFrame, never stacks probes, and resumes on the first frame', () => {
    expect(src).toContain('if (!probePending) {');
    expect(src).toMatch(/requestAnimationFrame\(\(\) => \{\n\s+probePending = false;\n\s+lastPaint = performance\.now\(\);\n\s+setFrameIdle\(false\);/);
    expect(src).toContain('if (performance.now() - lastPaint > 4000) setFrameIdle(true);');
  });

  it('clears the watchdog on unmount', () => {
    expect(src).toContain('if (frameWatch !== null) window.clearInterval(frameWatch);');
  });
});
