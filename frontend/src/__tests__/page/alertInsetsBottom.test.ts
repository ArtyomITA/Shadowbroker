/**
 * T52 n.10 (misura dal vivo a 683 px): i riquadri ALERT finivano sopra il gruppo in basso perche' lo spazio libero
 * contava due righe fisse (132 px), ma a finestra stretta il gruppo va a capo e diventa piu' alto. Ora l'altezza
 * viene misurata sul gruppo vero (ResizeObserver) e passata alla mappa come margine in basso.
 */
import { describe, expect, it } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

const page = fs.readFileSync(path.resolve(__dirname, '../../app/page.tsx'), 'utf-8');

describe('the ALERT free rectangle follows the measured height of the bottom group', () => {
  it('the bottom group carries the measuring ref', () => {
    const open = page.indexOf('ref={bottomGroupRef}');
    expect(open).toBeGreaterThan(0);
    expect(page.slice(open, open + 2000)).toContain('z-[8100]');
  });

  it('the ref measures offsetHeight (not the rect, the group slides in) and observes resizes', () => {
    const fn = page.slice(page.indexOf('const bottomGroupRef'), page.indexOf('const alertInsets'));
    expect(fn).toContain('new ResizeObserver(');
    expect(fn).toContain('el.offsetHeight');
    expect(fn).toContain('.disconnect()');
  });

  it('alertInsets uses the measured value, not a fixed 132', () => {
    const memo = page.slice(page.indexOf('const alertInsets'), page.indexOf('const alertInsets') + 400);
    expect(memo).toContain('bottom: bottomInset');
    expect(memo).not.toContain('bottom: 132');
  });
});
