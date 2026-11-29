// @vitest-environment node
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { build, resolveConfig } from 'vite';
import { afterEach, expect, it } from 'vitest';
import { simpleModule } from './index';

const dirs: string[] = [];
afterEach(() => {
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { recursive: true, force: true });
});

it.each([true, false])(
  'resolves every wheel domain area (pages manifest: %s)',
  async (withPages) => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'smpy-resolve-'));
    dirs.push(root);
    const wheel = path.join(root, 'external/widget');
    fs.mkdirSync(wheel, { recursive: true });
    if (withPages) {
      fs.writeFileSync(
        path.join(root, 'modules.manifest.json'),
        JSON.stringify({ Widget: `${wheel}/pages/` }),
      );
    }
    fs.writeFileSync(
      path.join(root, 'modules.assets.json'),
      JSON.stringify({
        Widget: {
          package_name: 'widget',
          package: `${wheel}/../widget/`,
          npm_name: '@example/widget',
          ui: `${wheel}/ui`,
          components: `${wheel}/components`,
        },
      }),
    );
    for (const dependency of ['host-dep', '@simple-module-py/ui', '@simple-module-py/i18n']) {
      const directory = path.join(root, 'node_modules', dependency);
      fs.mkdirSync(directory, { recursive: true });
      fs.writeFileSync(
        path.join(directory, 'package.json'),
        JSON.stringify({ name: dependency, exports: './index.js' }),
      );
      fs.writeFileSync(path.join(directory, 'index.js'), 'export const value = 1;');
    }
    const config = await resolveConfig(
      { root, configFile: false, envDir: false, plugins: simpleModule({ root }) },
      'build',
    );
    const resolver = config.plugins.find(
      (p) => p.name === 'simple-module:resolve-module-bare-imports',
    );
    const hook = resolver?.resolveId;
    if (!hook) throw new Error('missing module resolver');
    const resolve = config.createResolver();
    const invoke = (source: string, importer: string) =>
      Reflect.apply(
        typeof hook === 'function' ? hook : hook.handler,
        { resolve: (source: string, importer: string) => resolve(source, importer) },
        [source, importer],
      );
    for (const area of ['pages', 'ui', 'components', 'editor/widgets', 'catalog']) {
      for (const dependency of ['host-dep', '@simple-module-py/ui', '@simple-module-py/i18n']) {
        expect(await invoke(dependency, `${wheel}/${area}/Widget.tsx?version=1`)).toBe(
          path.join(root, 'node_modules', dependency, 'index.js'),
        );
      }
    }
    for (const source of ['./relative', '/absolute', '\0virtual', 'virtual:test']) {
      expect(await invoke(source, `${wheel}/pages/Widget.tsx`)).toBeNull();
    }
    fs.mkdirSync(path.join(root, 'layout'), { recursive: true });
    const appShell = path.join(root, 'layout', 'AppShell.tsx');
    fs.writeFileSync(appShell, 'export const AppShell = () => null;');
    expect(await invoke('#host/layout/AppShell', `${wheel}/pages/Widget.tsx`)).toBe(appShell);
    expect(await invoke('host-dep', `${wheel}_extra/editor/Widget.tsx`)).toBeNull();
    expect(await invoke('missing-dep', `${wheel}/pages/Widget.tsx`)).toBeNull();
  },
);

it('bundles a wheel module page that imports a host component via #host/*', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'smpy-build-host-'));
  dirs.push(root);
  const wheel = path.join(root, 'external/widget');
  fs.mkdirSync(path.join(wheel, 'pages'), { recursive: true });
  fs.mkdirSync(path.join(root, 'layout'), { recursive: true });
  fs.writeFileSync(
    path.join(root, 'layout/AppShell.ts'),
    'export const shellMarker = "HOST_SHELL_BUNDLE_OK";\n',
  );
  fs.writeFileSync(
    path.join(wheel, 'pages/Browse.ts'),
    'import { shellMarker } from "#host/layout/AppShell";\nexport const out = shellMarker;\n',
  );
  fs.writeFileSync(
    path.join(root, 'entry.ts'),
    `export { out } from ${JSON.stringify(path.join(wheel, 'pages/Browse.ts'))};\n`,
  );
  fs.writeFileSync(
    path.join(root, 'modules.manifest.json'),
    JSON.stringify({ Widget: `${wheel}/pages/` }),
  );
  fs.writeFileSync(
    path.join(root, 'modules.assets.json'),
    JSON.stringify({ Widget: { package_name: 'widget', package: wheel } }),
  );

  const output = await build({
    root,
    configFile: false,
    envDir: false,
    logLevel: 'silent',
    plugins: simpleModule({ root }),
    build: {
      write: false,
      minify: false,
      lib: { entry: path.join(root, 'entry.ts'), formats: ['es'] },
    },
  });
  const chunks = Array.isArray(output) ? output : [output];
  const code = chunks
    .flatMap((item) => ('output' in item ? item.output : []))
    .map((chunk) => ('code' in chunk ? chunk.code : ''))
    .join('\n');
  expect(code).toContain('HOST_SHELL_BUNDLE_OK');
});
