// @vitest-environment node
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { build, type Manifest, resolveConfig } from 'vite';
import { afterEach, expect, it } from 'vitest';
import { simpleModule } from './index';

const dirs: string[] = [];
afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { recursive: true, force: true });
});

it.each([
  ['build', undefined, false, '/static/dist/'],
  ['serve', undefined, false, '/'],
  ['serve', undefined, true, '/static/dist/'],
  ['build', '/cdn/', false, '/cdn/'],
  ['build', '/', false, '/'],
  ['build', '', false, './'],
  ['build', './', false, './'],
  ['serve', '/custom/', false, '/custom/'],
  ['serve', '/custom/', true, '/custom/'],
] as const)(
  'resolves %s base %s (preview: %s) to %s',
  async (command, base, isPreview, expected) => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'smpy-base-'));
    dirs.push(root);
    fs.mkdirSync(path.join(root, 'i18n'));
    for (const name of ['keys.generated.ts', 'generated-resources.ts']) {
      fs.writeFileSync(path.join(root, 'i18n', name), 'export default {};');
    }
    const config = await resolveConfig(
      { root, base, configFile: false, envDir: false, plugins: simpleModule({ root }) },
      command,
      'production',
      'production',
      isPreview,
    );
    expect(config.base).toBe(expected);
  },
);

it('prefixes bundled font and preload URLs while keeping manifest paths relative', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'smpy-build-'));
  dirs.push(root);
  fs.writeFileSync(path.join(root, 'main.tsx'), "import './style.css'; import('./lazy');");
  fs.writeFileSync(path.join(root, 'lazy.ts'), "import './lazy.css'; console.log('lazy');");
  fs.writeFileSync(path.join(root, 'lazy.css'), '.lazy { color: red; }');
  fs.writeFileSync(path.join(root, 'style.css'), '@font-face { src: url(./font.woff2); }');
  fs.writeFileSync(path.join(root, 'font.woff2'), 'fixture-font');
  await build({
    root,
    configFile: false,
    envDir: false,
    logLevel: 'silent',
    plugins: simpleModule({ root }),
    build: { manifest: true, assetsInlineLimit: 0, rolldownOptions: { input: 'main.tsx' } },
  });
  const outDir = path.join(root, 'dist');
  const manifest: Manifest = JSON.parse(
    fs.readFileSync(path.join(outDir, '.vite/manifest.json'), 'utf8'),
  );
  for (const chunk of Object.values(manifest)) {
    for (const file of [chunk.file, ...(chunk.css ?? []), ...(chunk.assets ?? [])]) {
      expect(file).toMatch(/^assets\//);
      expect(fs.existsSync(path.join(outDir, file))).toBe(true);
    }
  }
  const entry = manifest['main.tsx'];
  expect(fs.readFileSync(path.join(outDir, entry.css?.[0] ?? ''), 'utf8')).toMatch(
    /url\(\/?static\/dist\/assets\/font-[^)]+\.woff2\)/,
  );
  expect(fs.readFileSync(path.join(outDir, entry.file), 'utf8')).toContain('/static/dist/');
});

it('configures a consuming app from generated manifests and hashes app-owned keys', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'smpy-plugin-'));
  dirs.push(root);
  const pkg = path.join(root, 'wheel/widget');
  fs.mkdirSync(path.join(pkg, 'pages'), { recursive: true });
  fs.writeFileSync(
    path.join(root, 'modules.manifest.json'),
    JSON.stringify({ Widget: `${pkg}/pages/` }),
  );
  fs.writeFileSync(
    path.join(root, 'modules.assets.json'),
    JSON.stringify({
      Widget: {
        package_name: 'widget',
        package: `${pkg}/../widget/`,
        npm_name: '@example/widget',
        ui: `${pkg}/ui`,
      },
    }),
  );
  fs.mkdirSync(path.join(root, 'i18n'));
  for (const name of ['keys.generated.ts', 'generated-resources.ts']) {
    fs.writeFileSync(path.join(root, 'i18n', name), 'export default {};');
  }
  const config = await resolveConfig(
    { root, configFile: false, envDir: false, plugins: simpleModule({ root }) },
    'serve',
  );
  expect(config.resolve.alias).toContainEqual({ find: '@example/widget', replacement: pkg });
  expect(config.resolve.alias).toContainEqual({ find: '#host', replacement: root });
  expect(config.server.fs.allow).toContain(pkg);
  expect(config.server.fs.allow).toContain(root);
  expect(config.optimizeDeps.entries).toContain(`${pkg}/pages/**/*.tsx`);
  expect(config.resolve.dedupe).toContain('@inertiajs/react');
  expect(config.optimizeDeps.rolldownOptions?.resolve?.modules).toEqual([
    'node_modules',
    path.join(root, 'node_modules'),
  ]);
  expect(config.optimizeDeps.rolldownOptions?.transform?.define?.__SM_I18N_HASH__).toMatch(
    /^"[a-f0-9]{64}"$/,
  );
});

it('preserves an explicit app #host alias instead of shadowing it', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'smpy-plugin-host-alias-'));
  dirs.push(root);
  const customHostSrc = path.join(root, 'src');
  const config = await resolveConfig(
    {
      root,
      configFile: false,
      envDir: false,
      resolve: { alias: { '#host': customHostSrc } },
      plugins: simpleModule({ root }),
    },
    'build',
  );
  const hostAliases = config.resolve.alias.filter((entry) => entry.find === '#host');
  expect(hostAliases).toEqual([{ find: '#host', replacement: customHostSrc }]);

  const regexAlias = { find: /^#host\/layout\//, replacement: `${customHostSrc}/` };
  const regexConfig = await resolveConfig(
    {
      root,
      configFile: false,
      envDir: false,
      resolve: { alias: [regexAlias] },
      plugins: simpleModule({ root }),
    },
    'build',
  );
  const regexIdx = regexConfig.resolve.alias.findIndex((entry) => entry.find === regexAlias.find);
  const defaultIdx = regexConfig.resolve.alias.findIndex((entry) => entry.find === '#host');
  expect(regexIdx).toBeGreaterThanOrEqual(0);
  expect(defaultIdx).toBeGreaterThan(regexIdx);
});
