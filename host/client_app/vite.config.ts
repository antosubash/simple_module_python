import path from 'node:path';
import { simpleModule } from '@simple-module-py/vite-plugin';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { visualizer } from 'rollup-plugin-visualizer';
import { defineConfig } from 'vite';
import { compressAssets } from './compress-assets.ts';
import { viteDevServer } from './vite.dev-url.ts';

const { origin: devUrl, port: devPort } = viteDevServer();
const analyzeBundle = process.env.ANALYZE === '1';

export { findNodeModulesRoot } from '@simple-module-py/vite-plugin';

// Minimum byte size for a `codeSplitting` group to emit its own chunk. See build.rolldownOptions.
const MIN_CHUNK_BYTES = 20_000;

export default defineConfig(({ command }) => ({
  plugins: [
    ...simpleModule({ root: import.meta.dirname }),
    react(),
    tailwindcss(),
    compressAssets(),
    ...(analyzeBundle
      ? [
          visualizer({
            filename: path.resolve(import.meta.dirname, '../static/dist/stats.html'),
            template: 'sunburst',
            gzipSize: true,
            brotliSize: true,
          }),
        ]
      : []),
  ],
  root: import.meta.dirname,
  // The supervisor resolves dotenv once; standalone launches and builds use Vite's loader.
  envDir: command === 'serve' && process.env.SM_DEV_SUPERVISED === '1' ? false : undefined,
  build: {
    outDir: '../static/dist',
    emptyOutDir: true,
    manifest: true,
    rolldownOptions: {
      input: path.resolve(import.meta.dirname, 'main.tsx'),
      output: {
        // Default splitting produced 40 chunks under 2 KB holding 32 KB
        // between them — 40 HTTP requests for a rounding error of code. The
        // server speaks HTTP/1.1, so the browser opens ~6 connections and
        // those 40 requests cost ~7 serial round trips; at 40 ms latency
        // that is ~280 ms of pure waiting before first paint.
        //
        // Groups smaller than this threshold fall back to Rolldown's automatic
        // chunking instead of emitting tiny dedicated chunks. Keep it well
        // under the size of a real page chunk so route-level code splitting
        // still works and pages stay lazily loaded.
        //
        // Vite 8 bundles with Rolldown, so this is `codeSplitting` rather
        // than Rollup's `experimentalMinChunkSize` (which type-errors here —
        // the option does not exist on Rolldown's OutputOptions). Rolldown
        // ignores minSize unless groups are declared.
        //
        // React and Radix UI primitives are split from the rest of vendor
        // deliberately: they change only on a dependency bump, stay well
        // under Vite's 500 kB chunk warning threshold, and remain cached
        // across normal deploys. `ui` runs at lower priority than `vendor`
        // so Rolldown's recursive dependency capture leaves third-party
        // deps in the vendor chunks instead of pulling them into `ui`.
        codeSplitting: {
          minSize: MIN_CHUNK_BYTES,
          groups: [
            {
              name: 'react-vendor',
              test: /node_modules\/(react|react-dom|scheduler)\//,
              priority: 100,
            },
            {
              name: 'radix-vendor',
              test: /node_modules\/(@?radix-ui|@floating-ui)\//,
              priority: 80,
            },
            {
              name: 'vendor',
              test: /node_modules\/(?!@simple-module-py\/)/,
              priority: 50,
            },
            {
              name: 'ui',
              test: /packages\/(ui|i18n)\/src\//,
              priority: 10,
              minShareCount: 2,
            },
          ],
        },
      },
    },
  },
  server: {
    // smpy dev supplies the same URL to Vite and the API.
    port: devPort,
    strictPort: true,
    origin: devUrl,
  },
}));
