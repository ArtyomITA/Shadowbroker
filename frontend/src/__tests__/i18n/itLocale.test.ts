// @vitest-environment node
// n.15: il cruscotto parla italiano come Odysseus. Parita' di chiavi e segnaposto con l'inglese.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const dir = join(__dirname, '..', '..', 'i18n');
const load = (f: string) => JSON.parse(readFileSync(join(dir, 'translations', f), 'utf8'));

function flat(o: Record<string, unknown>, p = ''): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(o)) {
    if (v && typeof v === 'object') Object.assign(out, flat(v as Record<string, unknown>, `${p}${k}.`));
    else out[`${p}${k}`] = String(v);
  }
  return out;
}

describe('Italian locale (n.15)', () => {
  const en = flat(load('en.json'));
  const it_ = flat(load('it.json'));

  it('has exactly the English keys', () => {
    expect(Object.keys(it_).sort()).toEqual(Object.keys(en).sort());
  });

  it('keeps every {placeholder} of the English string', () => {
    for (const k of Object.keys(en)) {
      const ph = (s: string) => (s.match(/\{\w+\}/g) ?? []).sort();
      expect(ph(it_[k]), k).toEqual(ph(en[k]));
    }
  });

  it('has no empty strings and no unaccented "gia", "piu", "puo"', () => {
    for (const [k, v] of Object.entries(it_)) expect(v.trim().length, k).toBeGreaterThan(0);
    expect(Object.values(it_).join(' ')).not.toMatch(/\b(gia|piu|puo|identita|finche)\b/);
  });

  it('is registered and used inside the Odysseus iframe unless a locale was saved', () => {
    const idx = readFileSync(join(dir, 'index.tsx'), 'utf8');
    expect(idx).toContain("{ code: 'it', label: 'Italiano' }");
    expect(idx).toMatch(/isLocale\(saved\)\) return saved;\s+\/\/[^\n]*\n\s+if \(window\.self !== window\.top\) return 'it';/);
  });
});
