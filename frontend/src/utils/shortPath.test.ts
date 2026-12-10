// @vitest-environment node
import * as fs from 'fs';
import * as path from 'path';
import { describe, expect, it } from 'vitest';
import { shortPath } from './shortPath';

describe('shortPath', () => {
  it('keeps the last two segments of a Windows path', () => {
    expect(shortPath('D:\\assistenteeee\\shadowbroker\\backend\\data\\operator_api_keys.env')).toBe(
      '…/data/operator_api_keys.env',
    );
  });

  it('keeps the last two segments of a POSIX path', () => {
    expect(shortPath('/home/adrian/shadowbroker/backend/.env.example')).toBe('…/backend/.env.example');
  });

  it('leaves a short path alone', () => {
    expect(shortPath('data/x.env')).toBe('data/x.env');
    expect(shortPath('x.env')).toBe('x.env');
  });

  it('never returns the drive letter or the user folder of a long path', () => {
    const s = shortPath('C:\\Users\\Administrator\\AppData\\sb\\keys.env');
    expect(s).not.toContain('C:');
    expect(s).not.toContain('Administrator');
  });
});

describe('SettingsPanel local key store path (n.17)', () => {
  const src = fs.readFileSync(path.resolve(__dirname, '../components/SettingsPanel.tsx'), 'utf-8');

  it('shows the shortened path unless the operator asks for the full one', () => {
    expect(src).toContain("import { shortPath } from '@/utils/shortPath'");
    expect(src).toContain('const [showFullPaths, setShowFullPaths] = useState(false)');
    expect(src).toMatch(/showFullPaths\s*\?\s*envMeta\.operator_keys_env_path/);
    expect(src).toContain("shortPath(envMeta.operator_keys_env_path || envMeta.env_path || '')");
    expect(src).toContain('showFullPaths ? envMeta.env_example_path : shortPath(envMeta.env_example_path)');
  });

  it('has a visible switch for the full paths', () => {
    expect(src).toContain("'show full paths'");
    expect(src).toContain("'hide full paths'");
  });
});
