import react from '@vitejs/plugin-react';
import { configDefaults, defineConfig } from 'vitest/config';

const NODE_TESTS = [
  'scripts/**/*.test.mts',
  'packages/vite-plugin/**/*.test.ts',
  'packages/i18n/**/*.test.ts',
  '**/*.node.test.ts',
  'host/client_app/*.test.ts',
];

export default defineConfig({
  plugins: [react()],
  resolve: {
    tsconfigPaths: true,
  },
  test: {
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          globals: true,
          include: NODE_TESTS,
        },
      },
      {
        extends: true,
        test: {
          name: 'jsdom',
          environment: 'jsdom',
          setupFiles: ['./vitest.setup.ts'],
          globals: true,
          include: [
            'packages/**/*.test.ts',
            'packages/**/*.test.tsx',
            'framework/hosting/tests-js/**/*.test.ts',
            'framework/hosting/tests-js/**/*.test.tsx',
            'host/client_app/**/*.test.ts',
            'host/client_app/**/*.test.tsx',
            'modules/**/tests-js/**/*.test.ts',
            'modules/**/tests-js/**/*.test.tsx',
          ],
          exclude: [...configDefaults.exclude, ...NODE_TESTS],
        },
      },
    ],
  },
});
