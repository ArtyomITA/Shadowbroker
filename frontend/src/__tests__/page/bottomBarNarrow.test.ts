/**
 * Difetto n.14 (catalogo T47): nella finestra stretta la barra COORDINATES / LOCATION / STYLE / SOLAR spezzava le
 * parole ("ADS-" / "B 8.6K"). Ora il testo non va a capo, la barra non supera la finestra e sotto i 1100 px le
 * sezioni passano su due righe (senza le righette di separazione).
 */
import { describe, expect, it } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

const page = fs.readFileSync(path.resolve(__dirname, '../../app/page.tsx'), 'utf-8');
const bar = page.match(/className="(pointer-events-auto bg-\[#0a0a0a\]\/90 border border-cyan-900\/40 px-6 py-2[^"]*)"/);

describe('bottom coordinates bar in a narrow window', () => {
  it('does not break words and does not exceed the window', () => {
    expect(bar).not.toBeNull();
    expect(bar![1]).toContain('whitespace-nowrap');
    expect(bar![1]).toContain('max-w-[calc(100vw-1.5rem)]');
  });

  it('wraps by whole sections below 1100 px', () => {
    expect(bar![1]).toContain('max-[1100px]:flex-wrap');
    expect(bar![1]).toContain('max-[1100px]:justify-center');
  });

  it('hides the four separators when the bar wraps', () => {
    const i = page.indexOf(bar![0]);
    const seg = page.slice(i, page.indexOf('{/* Feed Health */}', i));
    expect(seg.match(/w-px h-6 bg-\[var\(--border-primary\)\] max-\[1100px\]:hidden/g)?.length).toBe(4);
  });
});
