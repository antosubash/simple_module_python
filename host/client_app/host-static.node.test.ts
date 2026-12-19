import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { loadModuleAssets as loadScaffoldAssets } from '../../framework/cli/simple_module_cli/templates/host/client_app/module-assets';
import { loadModuleAssets } from './module-assets';

const ROOT = path.join(__dirname, '..', '..');
const roots: string[] = [];
afterEach(() => {
  for (const root of roots.splice(0)) fs.rmSync(root, { recursive: true, force: true });
});

describe('host static guards', () => {
  it('every AdminLayout page sets a <Head title> (#422)', () => {
    const files = fs
      .globSync('modules/*/*/pages/**/*.tsx', { cwd: ROOT })
      .filter((f) => !f.endsWith('.test.tsx'))
      .filter((f) =>
        /\.layout\s*=\s*\[\s*AdminLayout/.test(fs.readFileSync(path.join(ROOT, f), 'utf8')),
      );
    expect(files.length).toBeGreaterThan(5);
    const missing = files.filter(
      (f) => !/<Head\s[^>]*title=/.test(fs.readFileSync(path.join(ROOT, f), 'utf8')),
    );
    expect(missing).toEqual([]);
  });

  it('host and scaffold resolve UI-only wheel sources and legacy components', () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'smp-ui-assets-'));
    roots.push(root);
    const pkg = path.join(root, 'wheel', 'widgets');
    fs.writeFileSync(
      path.join(root, 'modules.assets.json'),
      JSON.stringify({
        Widgets: {
          package_name: 'widgets',
          package: pkg,
          ui: path.join(pkg, 'ui'),
          components: path.join(pkg, 'components'),
        },
      }),
    );
    for (const load of [loadModuleAssets, loadScaffoldAssets]) {
      const assets = load(root);
      expect(assets.fsAllow).toContain(pkg);
      expect(assets.pagesPrefixes).toContain(`${pkg.split(path.sep).join('/')}/`);
      expect(assets.optimizeEntries).toContain(path.join(pkg, '**/*.{ts,tsx}'));
    }
  });
});
