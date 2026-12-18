import path from 'node:path';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { simpleModule } from '@simple-module-py/vite-plugin';
import { viteDevServer } from './vite.dev-url.ts';

export { findNodeModulesRoot } from '@simple-module-py/vite-plugin';

const { origin: devUrl, port: devPort } = viteDevServer();

// Minimum byte size for an `advancedChunks` group to emit its own chunk.
const MIN_CHUNK_BYTES = 20_000;

export default defineConfig(({ command }) => ({
  plugins: [...simpleModule({ root: import.meta.dirname }), react(), tailwindcss()],
  root: import.meta.dirname,
  // The supervisor resolves dotenv once; standalone launches and builds use Vite's loader.
  envDir: command === 'serve' && process.env.SM_DEV_SUPERVISED === '1' ? false : undefined,
  build: {
    outDir: '../static/dist',
    manifest: true,
    rollupOptions: {
      input: path.resolve(import.meta.dirname, 'main.tsx'),
      output: {
        // Vite 8 bundles with Rolldown; `advancedChunks` separates stable vendor
        // groups and skips emitting groups smaller than `minSize`.
        advancedChunks: {
          minSize: MIN_CHUNK_BYTES,
          groups: [
            {
              name: 'react-vendor',
              test: /node_modules\/(react|react-dom|scheduler)\//,
              priority: 100,
            },
            {
              name: 'ui',
              test: /node_modules\/@simple-module-py\/ui\//,
              priority: 75,
              minShareCount: 2,
            },
            { name: 'vendor', test: /node_modules\//, priority: 50 },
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
