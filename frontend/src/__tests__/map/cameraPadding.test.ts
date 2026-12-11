import { describe, it, expect } from 'vitest';
import { readFileSync } from 'fs';
import { join } from 'path';
import { hudPadding } from '@/components/map/cameraPadding';

const map = { left: 0, right: 1920, width: 1920, height: 1080 };
const leftCol = { left: 24, right: 344, height: 848 };
const rightCol = { left: 1496, right: 1896, height: 848 };

describe('hudPadding', () => {
  it('keeps the base padding when both columns are closed (off screen)', () => {
    const p = hudPadding(map, [{ left: -336, right: -16, height: 848 }, { left: 1936, right: 2336, height: 848 }], 64);
    expect(p).toEqual({ top: 64, bottom: 64, left: 64, right: 64 });
  });

  it('pads each side by the width the open column covers, plus a gap', () => {
    const p = hudPadding(map, [leftCol, rightCol], 64);
    expect(p.left).toBe(344 + 16);
    expect(p.right).toBe(1920 - 1496 + 16);
    expect(p.top).toBe(64);
  });

  it('ignores short things on the edge (toggle buttons)', () => {
    const p = hudPadding(map, [{ left: 0, right: 40, height: 60 }], 64);
    expect(p.left).toBe(64);
  });

  it('never takes more than 60% of the width, so cameraForBounds still answers', () => {
    const p = hudPadding({ ...map, width: 800, right: 800 }, [{ left: 0, right: 500, height: 900 }, { left: 300, right: 800, height: 900 }], 64);
    expect(p.left + p.right).toBeLessThanOrEqual(800 * 0.6 + 1e-9);
  });
});

describe('MaplibreViewer map_focus uses it', () => {
  const viewer = readFileSync(join(process.cwd(), 'src/components/MaplibreViewer.tsx'), 'utf8');
  it('feeds the HUD columns into cameraForBounds', () => {
    expect(viewer).toContain('hudPadding(');
    expect(viewer).toContain("'.hud-zone'");
  });
});
