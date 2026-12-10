/**
 * Difetto n.7 (catalogo T47): il gruppo in basso al centro (LOCATE + coordinate) e' alto due righe e largo come la barra
 * coordinate; con pointer-events-auto sul contenitore copriva i pulsanti MI e MEASURE della barra scala. Il contenitore
 * non deve prendere il clic: lo prendono solo i due figli visibili.
 */
import { describe, expect, it } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

const APP_DIR = path.resolve(__dirname, '../../app');
const read = (name: string) => fs.readFileSync(path.join(APP_DIR, name), 'utf-8');

describe('bottom centre HUD group does not swallow the clicks of the scale bar', () => {
  const page = read('page.tsx');
  const group = page.match(/className="[^"]*z-\[8100\][^"]*hud-zone"/);

  it('the container is pointer-events-none', () => {
    expect(group).not.toBeNull();
    expect(group![0]).toContain('pointer-events-none');
    expect(group![0]).not.toContain('pointer-events-auto');
  });

  it('the coordinates bar takes the clicks itself', () => {
    expect(page).toMatch(/className="pointer-events-auto bg-\[#0a0a0a\]\/90[^"]*"\s+onClick=\{cycleStyle\}/);
  });

  it('LOCATE, closed and open, takes the clicks itself', () => {
    const locate = read('LocateBar.tsx');
    expect(locate).toMatch(/className="pointer-events-auto flex items-center gap-2 bg-\[var\(--bg-primary\)\]\/80/);
    expect(locate).toContain('className="pointer-events-auto relative w-[520px]"');
  });
});
