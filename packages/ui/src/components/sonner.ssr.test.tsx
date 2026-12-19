// @vitest-environment node
import { renderToString } from 'react-dom/server';
import { expect, it } from 'vitest';
import { Toaster } from './ui/sonner';

it('renders without browser globals during SSR', () => {
  expect(typeof window).toBe('undefined');
  expect(typeof document).toBe('undefined');
  expect(() => renderToString(<Toaster />)).not.toThrow();
});
