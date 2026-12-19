// @vitest-environment node
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createLogger, createServer, type Plugin, resolveConfig } from 'vite';
import { afterEach, describe, expect, it, vi } from 'vitest';
import scaffoldConfig, {
  findNodeModulesRoot as findScaffoldRoot,
} from '../../framework/cli/simple_module_cli/templates/host/client_app/vite.config.ts';
import { viteDevServer as scaffoldDevServer } from '../../framework/cli/simple_module_cli/templates/host/client_app/vite.dev-url.ts';
import hostConfig, { findNodeModulesRoot } from './vite.config.ts';
import { viteDevServer } from './vite.dev-url.ts';

const dirs: string[] = [];
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  for (const dir of dirs.splice(0)) fs.rmSync(dir, { recursive: true, force: true });
});

function tempDir(prefix = 'smpy-vite-'): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  dirs.push(dir);
  return dir;
}

function watcherChecks() {
  let failure: string | undefined;
  const logger = createLogger();
  const logError = logger.error;
  logger.error = (message, options) => {
    if (message.includes('file watcher error:')) failure = message;
    else logError(message, options);
  };
  return {
    logger,
    async waitFor(
      server: {
        watcher: Pick<EventEmitter, 'on' | 'off'>;
        config: { server: { watch?: object | null } };
      },
      check: () => void,
    ) {
      const onError = (error: NodeJS.ErrnoException) => {
        failure = `${error.code ?? 'error'}: ${error.message}`;
      };
      server.watcher.on('error', onError);
      try {
        await vi.waitFor(
          () => {
            if (server.config.server.watch === null) failure ??= 'watching is disabled';
            if ('closed' in server.watcher && server.watcher.closed)
              failure ??= 'watcher is closed';
            if (!failure) check();
          },
          { timeout: 5000 },
        );
      } catch (error) {
        if (!failure) throw error;
      } finally {
        server.watcher.off('error', onError);
      }
      if (failure) throw new Error(`Generated i18n file watcher unavailable: ${failure}`);
    },
  };
}

describe('vite dev URL and dotenv loading', () => {
  it('resolves SM_VITE_DEV_URL ignoring removed SM_VITE_PORT for host and scaffold', () => {
    for (const resolve of [viteDevServer, scaffoldDevServer]) {
      vi.stubEnv('SM_VITE_DEV_URL', undefined);
      vi.stubEnv('SM_VITE_PORT', '5201');
      expect(resolve()).toEqual({ origin: 'http://localhost:5050', port: 5050 });
      vi.stubEnv('SM_VITE_DEV_URL', 'http://localhost:5207');
      expect(resolve()).toEqual({ origin: 'http://localhost:5207', port: 5207 });
    }
  });

  it('loads build dotenv outside supervised dev and skips during supervised serve', async () => {
    const dir = tempDir();
    fs.writeFileSync(path.join(dir, '.env.production'), 'VITE_PIPELINE_PROBE=production\n');
    fs.writeFileSync(path.join(dir, '.env.development'), 'VITE_PIPELINE_PROBE=development\n');
    for (const [command, supervised, expected] of [
      ['build', '1', 'production'],
      ['serve', undefined, 'development'],
      ['serve', '1', undefined],
    ] as const) {
      vi.stubEnv('SM_DEV_SUPERVISED', supervised);
      const options =
        typeof hostConfig === 'function'
          ? await hostConfig({ command, mode: command === 'build' ? 'production' : 'development' })
          : hostConfig;
      const resolved = await resolveConfig(
        {
          ...options,
          root: dir,
          mode: command === 'build' ? 'production' : 'development',
          configFile: false,
          plugins: [],
        },
        command,
      );
      expect(resolved.env.VITE_PIPELINE_PROBE).toBe(expected);
    }
  });
});

describe('package-manager install root', () => {
  function install(root: string, manager: string) {
    fs.mkdirSync(path.join(root, 'node_modules/vite'), { recursive: true });
    fs.writeFileSync(path.join(root, 'node_modules/vite/package.json'), '{}');
    fs.writeFileSync(path.join(root, manager), '');
  }

  it('finds hoisted and competing workspace installs identically for host and scaffold', () => {
    for (const findRoot of [findNodeModulesRoot, findScaffoldRoot]) {
      const hoisted = tempDir();
      const client = path.join(hoisted, 'host/client_app');
      fs.mkdirSync(path.join(client, 'node_modules/.vite'), { recursive: true });
      install(hoisted, 'pnpm-lock.yaml');
      expect(findRoot(client)).toBe(hoisted);

      const nested = tempDir();
      install(nested, 'package-lock.json');
      fs.writeFileSync(path.join(nested, 'node_modules/.package-lock.json'), '{}');
      const subClient = path.join(nested, 'client_app');
      install(subClient, 'yarn.lock');
      expect(findRoot(subClient)).toBe(subClient);

      const lonely = tempDir();
      fs.mkdirSync(path.join(lonely, 'node_modules/.vite'), { recursive: true });
      expect(findRoot(lonely)).toBe(lonely);
    }
  });
});

describe('generated i18n watcher and optimizer', () => {
  async function setup(config: typeof hostConfig = hostConfig) {
    const root = tempDir('smpy-vite-i18n-');
    const pkg = path.join(root, 'node_modules/@simple-module-py/i18n');
    fs.mkdirSync(path.join(pkg, 'src'), { recursive: true });
    fs.writeFileSync(path.join(pkg, 'package.json'), '{"exports":"./src/index.ts"}');
    fs.writeFileSync(path.join(pkg, 'src/index.ts'), 'export const keys = {};');
    const files = ['keys.generated.ts', 'generated-resources.ts'].map((file) =>
      path.join(pkg, 'src', file),
    );
    for (const file of files) fs.writeFileSync(file, 'export const keys = {};');
    const cacheDir = path.join(root, 'custom-cache');
    const hashFile = path.join(cacheDir, 'sm-i18n.hash');
    async function load(command: 'serve' | 'build' = 'serve', force = false) {
      const options =
        typeof config === 'function'
          ? await config({ command, mode: 'development' })
          : await config;
      const plugin = options.plugins
        ?.flat()
        .find((p) => p && 'name' in p && p.name === 'simple-module:i18n-generated') as
        | Plugin
        | undefined;
      expect(plugin).toBeDefined();
      const resolved = await resolveConfig(
        {
          root,
          cacheDir,
          configFile: false,
          envDir: false,
          plugins: [plugin],
          optimizeDeps: {
            force,
            rolldownOptions: { transform: { define: { __EXISTING_DEFINE__: 'true' } } },
          },
        },
        command,
      );
      return {
        resolved,
        plugin: resolved.plugins.find((p) => p.name === plugin?.name),
        optimizerDefines:
          resolved.environments.client.optimizeDeps.rolldownOptions?.transform?.define,
      };
    }
    return { root, pkg, files, hashFile, load };
  }

  it('reports startup, runtime, and disabled/closed watcher errors cleanly', async () => {
    const base = () => ({
      watcher: Object.assign(new EventEmitter(), { closed: false }),
      config: { server: { watch: {} as object | null } },
    });
    const startup = watcherChecks();
    startup.logger.error('file watcher error: ENOSPC: watch limit exhausted');
    await expect(startup.waitFor(base(), () => {})).rejects.toThrow(/i18n.*watcher.*ENOSPC/);

    const runtime = watcherChecks();
    const srv = base();
    await expect(
      runtime.waitFor(srv, () => {
        srv.watcher.emit('error', Object.assign(new Error('watch limit'), { code: 'ENOSPC' }));
        expect(false).toBe(true);
      }),
    ).rejects.toThrow(/i18n.*watcher.*ENOSPC/);
    expect(srv.watcher.listenerCount('error')).toBe(0);

    const disabled = base();
    disabled.config.server.watch = null;
    await expect(watcherChecks().waitFor(disabled, () => {})).rejects.toThrow(/disabled/);
    const closed = base();
    closed.watcher.closed = true;
    await expect(watcherChecks().waitFor(closed, () => {})).rejects.toThrow(/closed/);
  });

  it('updates optimizer hash on generated file change, debounces restarts, and matches scaffold plugin', async () => {
    const { files, hashFile, load } = await setup(hostConfig);
    const first = await load();
    expect(first.optimizerDefines?.__SM_I18N_HASH__).toMatch(/^"[a-f0-9]{64}"$/);
    expect(first.optimizerDefines?.__EXISTING_DEFINE__).toBe('true');
    expect((await load()).optimizerDefines).toEqual(first.optimizerDefines);
    expect((await load('serve', true)).resolved.optimizeDeps.force).toBe(true);
    expect(fs.existsSync(hashFile)).toBe(false);

    fs.writeFileSync(files[0], 'export const keys = { newKey: true };');
    const changed = await load();
    expect(changed.optimizerDefines?.__SM_I18N_HASH__).not.toBe(
      first.optimizerDefines?.__SM_I18N_HASH__,
    );

    const build = await load('build');
    expect(build.optimizerDefines).toEqual({ __EXISTING_DEFINE__: 'true' });
    expect(build.plugin).toBeUndefined();

    const watcher = Object.assign(new EventEmitter(), { add: vi.fn() });
    const restart = vi.fn().mockResolvedValue(undefined);
    const hook = first.plugin?.configureServer;
    expect(hook).toBeDefined();
    if (hook) {
      Reflect.apply(typeof hook === 'function' ? hook : hook.handler, {}, [
        { watcher, restart, config: { logger: { error: vi.fn() } } },
      ]);
      expect(watcher.add).toHaveBeenCalledWith(files);
      vi.useFakeTimers();
      for (const file of files) watcher.emit('change', file);
      expect(restart).not.toHaveBeenCalled();
      await vi.runAllTimersAsync();
      expect(restart).toHaveBeenCalledExactlyOnceWith(true);
    }

    const scaffoldOptions =
      typeof scaffoldConfig === 'function'
        ? await scaffoldConfig({ command: 'serve', mode: 'development' })
        : await scaffoldConfig;
    const hostOptions =
      typeof hostConfig === 'function'
        ? await hostConfig({ command: 'serve', mode: 'development' })
        : await hostConfig;
    expect(scaffoldOptions.optimizeDeps?.exclude ?? []).not.toContain('@simple-module-py/i18n');
    expect(hostOptions.optimizeDeps?.exclude ?? []).not.toContain('@simple-module-py/i18n');
    expect(
      scaffoldOptions.plugins
        ?.flat()
        .some((p) => p && 'name' in p && p.name === 'simple-module:i18n-generated'),
    ).toBe(true);
  });

  it('watches and re-bundles generated i18n inside node_modules without clearing cache', async () => {
    const options =
      typeof hostConfig === 'function'
        ? await hostConfig({ command: 'serve', mode: 'development' })
        : await hostConfig;
    const root = tempDir('smpy-vite-assets-');
    const repo = path.resolve(import.meta.dirname, '../..');
    const pkg = path.join(root, 'node_modules/@simple-module-py/i18n');
    fs.mkdirSync(pkg, { recursive: true });
    fs.copyFileSync(path.join(repo, 'packages/i18n/package.json'), path.join(pkg, 'package.json'));
    fs.cpSync(path.join(repo, 'packages/i18n/src'), path.join(pkg, 'src'), { recursive: true });
    for (const dep of ['react', 'i18next', 'react-i18next']) {
      fs.symlinkSync(path.join(repo, 'node_modules', dep), path.join(root, 'node_modules', dep));
    }
    const keysFile = path.join(pkg, 'src/keys.generated.ts');
    fs.writeFileSync(path.join(root, 'main.ts'), "export { keys } from '@simple-module-py/i18n';");
    const checks = watcherChecks();
    const server = await createServer({
      root,
      configFile: false,
      envDir: false,
      cacheDir: path.join(root, 'node_modules/.vite'),
      customLogger: checks.logger,
      plugins: options.plugins
        ?.flat()
        .filter((p) => p && 'name' in p && p.name === 'simple-module:i18n-generated'),
      server: { middlewareMode: true, ws: false, watch: null },
      optimizeDeps: {
        ...options.optimizeDeps,
        entries: ['main.ts'],
        include: options.optimizeDeps?.include?.filter((dep) =>
          ['react', 'i18next', 'react-i18next', '@simple-module-py/i18n'].includes(dep),
        ),
      },
    });
    try {
      const hashes: string[] = [];
      for (const key of ['before', 'after']) {
        fs.writeFileSync(keysFile, `export const keys = { ${key}: '${key}' };`);
        if (hashes.length > 0) await server.restart(true);
        const entry = await server.transformRequest('/main.ts');
        const url = entry?.code.match(/"([^"]*\/.vite\/deps\/@simple-module-py_i18n[^"]*)"/)?.[1];
        if (!url) throw new Error('i18n was not pre-bundled');
        const optimized = await server.transformRequest(url);
        expect(optimized?.code).toContain(`${key}:`);
        hashes.push(url);
      }
      expect(hashes[0]).not.toBe(hashes[1]);
    } finally {
      await server.close();
    }
    const watchServer = await createServer({
      root,
      configFile: false,
      envDir: false,
      cacheDir: path.join(root, 'node_modules/.vite-watch'),
      customLogger: checks.logger,
      plugins: options.plugins
        ?.flat()
        .filter((p) => p && 'name' in p && p.name === 'simple-module:i18n-generated'),
      server: { middlewareMode: true, ws: false },
      optimizeDeps: { noDiscovery: true, include: [] },
    });
    const restartSpy = vi.spyOn(watchServer, 'restart').mockResolvedValue();
    try {
      await checks.waitFor(watchServer, () => {
        expect(watchServer.watcher.getWatched()[path.dirname(keysFile)]).toContain(
          'keys.generated.ts',
        );
      });
      fs.writeFileSync(keysFile, 'export const keys = { changed: true };');
      await checks.waitFor(watchServer, () => {
        expect(restartSpy).toHaveBeenCalledExactlyOnceWith(true);
      });
    } finally {
      await watchServer.close();
    }
  }, 30_000);
});
