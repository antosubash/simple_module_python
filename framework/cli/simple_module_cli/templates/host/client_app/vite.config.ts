import path from 'node:path';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { simpleModule } from '@simple-module-py/vite-plugin';
import { viteDevServer } from './vite.dev-url.ts';

export { findNodeModulesRoot } from '@simple-module-py/vite-plugin';

const { origin: devUrl, port: devPort } = viteDevServer();

// Minimum byte size for a `codeSplitting` group to emit its own chunk.
const MIN_CHUNK_BYTES = 20_000;

export default defineConfig(({ command }) => ({
  plugins: [...simpleModule({ root: import.meta.dirname }), react(), tailwindcss()],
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
        // Vite 8 bundles with Rolldown; `codeSplitting` separates stable vendor
        // groups and skips emitting groups smaller than `minSize`. `ui` stays at
        // lower priority than `vendor` so Rolldown's recursive dependency capture
        // keeps third-party deps in vendor chunks rather than inflating `ui`.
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
              test: /node_modules\/@simple-module-py\/(ui|i18n)\//,
              priority: 10,
              minShareCount: 2,
            },
          ],
        },
      },
    },
  },
  server: {
    port: devPort,
    strictPort: true,
    origin: devUrl,
  },
}));
