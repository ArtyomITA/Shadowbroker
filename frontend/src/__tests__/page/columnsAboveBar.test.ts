/**
 * Difetto n.9 (catalogo T47): la colonna di sinistra (e quella di destra) scendeva fino a bottom-9, sotto la barra in
 * basso (LOCATE + coordinate, z-[8100], a bottom-11): l'ultimo pannello veniva tagliato e nulla diceva che la colonna
 * scorre. Ora, sotto i 2000 px di larghezza, le colonne finiscono sopra la barra e sfumano in fondo (scroll-fade-y).
 */
import { describe, expect, it } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

const SRC = path.resolve(__dirname, '../..');
const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), 'utf-8');

describe('HUD columns stay above the bottom bar and show that they scroll', () => {
  const page = read('app/page.tsx');
  const columns = [...page.matchAll(/className="(absolute (?:left|right)-6 top-24 [^"]*hud-zone)"/g)].map((m) => m[1]);

  it('finds the two columns', () => {
    expect(columns.length).toBe(2);
  });

  it.each([0, 1])('column %i ends above the bar and fades out at the bottom', (i) => {
    expect(columns[i]).toContain('bottom-[8.5rem]');
    expect(columns[i]).toContain('min-[2000px]:bottom-9');
    expect(columns[i]).toContain('scroll-fade-y');
    expect(columns[i]).toMatch(/\bpb-7\b/);
  });

  it('the fade class exists and the DATA LAYERS inner list uses it', () => {
    expect(read('app/globals.css')).toMatch(/\.scroll-fade-y\s*\{[^}]*mask-image: linear-gradient\(to bottom/);
    expect(read('components/WorldviewLeftPanel.tsx')).toContain('styled-scrollbar scroll-fade-y max-h-[52vh]');
  });
});
