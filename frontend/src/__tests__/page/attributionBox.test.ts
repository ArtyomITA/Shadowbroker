// @vitest-environment node
/**
 * Difetto n.11 (catalogo T47): a 1366 px il riquadro di attribuzione (largo al massimo 250 px) andava a capo in
 * 6-7 righe e arrivava sopra NODE / TERMINAL / UPDATES. Ora si allarga fino a 720 px (2 righe) dove c'e' posto;
 * sotto i 900 px vale il pulsante "i" standard di MapLibre.
 */
import { describe, expect, it } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

const css = fs.readFileSync(path.resolve(__dirname, '../../app/globals.css'), 'utf-8');

describe('attribution box (globals.css)', () => {
  it('can grow to 720 px so the text stays on two lines', () => {
    expect(css).toMatch(/\.maplibregl-ctrl-attrib \{[^}]*max-width: clamp\(150px, calc\(100vw - 630px\), 720px\)/);
  });

  it('is forced open (always readable) only from 900 px up', () => {
    const m = css.match(/@media \(min-width: 900px\) \{([^@]*?)\n\}/);
    expect(m).not.toBeNull();
    expect(m![1]).toContain('.maplibregl-ctrl-attrib {');
    expect(m![1]).toContain('display: block !important');
    expect(m![1]).toContain('.maplibregl-ctrl-attrib-inner {');
    expect(m![1]).toContain('display: inline !important');
  });

  it('does not force the open state outside the media query', () => {
    const outside = css.replace(/@media \(min-width: 900px\) \{[^@]*?\n\}/, '');
    expect(outside).not.toMatch(/\.maplibregl-ctrl-attrib-inner \{\s*display: inline !important/);
  });

  it('keeps the licence text visible (never display:none on the attribution)', () => {
    expect(css).not.toMatch(/\.maplibregl-ctrl-attrib[^{]*\{[^}]*display:\s*none/);
  });
});
