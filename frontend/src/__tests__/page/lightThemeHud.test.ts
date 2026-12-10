// @vitest-environment node
// n.12: nel tema chiaro il testo HUD senza pannello ha un alone scuro (la mappa chiara e' grigio medio).
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const src = (p: string) => readFileSync(join(__dirname, '..', '..', p), 'utf8');

describe('light theme HUD contrast (n.12)', () => {
  const css = src('app/globals.css');

  it('gives bare HUD text a dark halo only in the light theme', () => {
    expect(css).toMatch(/\[data-theme='light'\] \.hud-bare \{[^}]*drop-shadow\(/);
    expect(css).not.toMatch(/^\.hud-bare\s*\{/m);
  });

  it('keeps the muted colour readable in both cyan and matrix HUD', () => {
    expect(css).toMatch(/:not\(\[data-hud='matrix'\]\) \.hud-bare \{\s*--text-muted: rgb\(34, 211, 238\)/);
    expect(css).toMatch(/\[data-hud='matrix'\] \.hud-bare \{\s*--text-muted: #4ade80/);
  });

  it('marks the four bare HUD blocks', () => {
    const page = src('app/page.tsx');
    expect(page.match(/hud-zone hud-bare/g)?.length).toBe(2);
    expect(page).toMatch(/left-\[23rem\] z-\[201\] pointer-events-auto hud-bare/);
    expect(src('components/WorldviewLeftPanel.tsx')).toContain('mb-4 pointer-events-auto hud-bare');
  });
});
