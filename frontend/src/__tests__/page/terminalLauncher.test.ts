// @vitest-environment node
// n.16: la finestra di avvio del terminale Infonet finiva con "... Run" (nome dello script perso nella traduzione)
// e non aveva un tetto di altezza per gli schermi bassi.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const src = readFileSync(join(__dirname, '..', '..', 'components/TopRightControls.tsx'), 'utf8');
const en = JSON.parse(readFileSync(join(__dirname, '..', '..', 'i18n/translations/en.json'), 'utf8'));

describe('Infonet terminal launcher (n.16)', () => {
  it('names the kill scripts and ends the cleanup sentence', () => {
    expect(en.terminal.cleanupDetail.endsWith('Run')).toBe(true);
    expect(src).toContain('killwormhole.bat');
    expect(src).toContain('killwormhole.sh');
    expect(src).toContain("t('terminal.cleanupFromRoot')");
  });

  it('keeps the dialog inside a short window', () => {
    expect(src).toMatch(/max-w-\[640px\] max-h-\[calc\(100vh-2rem\)\] overflow-y-auto break-words/);
  });
});
