import { cleanup, render, renderHook, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { withAdminSurface } from './admin-surface';
import { useHomeUrl } from './home-url';

const page = vi.hoisted(() => ({ url: '/admin/orders/', props: {} as Record<string, unknown> }));
vi.mock('@inertiajs/react', () => ({ usePage: () => page }));

beforeEach(() => {
  page.url = '/admin/orders/';
  page.props = {};
});
afterEach(cleanup);

describe('withAdminSurface and useHomeUrl', () => {
  const Page = Object.assign(() => null, { layout: undefined as unknown });
  const surface = {
    prefix: '/admin/orders',
    layout: ({ children }: { children: ReactNode }) => (
      <section aria-label="admin">{children}</section>
    ),
  };

  it('wraps matching admin and Unicode prefixes, skips sibling/public URLs, and keeps explicit layouts', async () => {
    Page.layout = undefined;
    const load = withAdminSurface({ page: async () => ({ default: Page }) }, surface).page;
    await load();
    const layout = Page.layout as (p: ReactNode) => ReactNode;
    const view = render(layout(<div>Content</div>));
    for (const url of ['/admin/orders', '/admin/orders/1?tab=a']) {
      page.url = url;
      view.rerender(layout(<div>Content</div>));
      expect(screen.getByRole('region', { name: 'admin' })).toBeTruthy();
    }
    for (const url of ['/orders/login', '/admin/orders-extra']) {
      page.url = url;
      view.rerender(layout(<div>Content</div>));
      expect(screen.queryByRole('region', { name: 'admin' })).toBeNull();
    }

    for (const explicit of [[], null, (p: ReactNode) => p]) {
      Page.layout = explicit;
      expect(
        (await withAdminSurface({ page: async () => ({ default: Page }) }, surface).page()).default
          .layout,
      ).toBe(explicit);
    }

    const UnicodePage = Object.assign(() => null, { layout: undefined as unknown });
    await withAdminSurface(
      { page: async () => ({ default: UnicodePage }) },
      { ...surface, prefix: '/admin/café orders' },
    ).page();
    page.url = '/admin/caf%C3%A9%20orders/1?tab=a#details';
    render((UnicodePage.layout as (p: ReactNode) => ReactNode)(<div>U</div>));
    expect(screen.getAllByRole('region', { name: 'admin' }).length).toBeGreaterThan(0);
  });

  it('useHomeUrl accepts safe same-origin paths and rejects external/unsafe values', () => {
    expect(renderHook(() => useHomeUrl()).result.current).toBe('/');
    page.props = { homeUrl: '/home/' };
    expect(renderHook(() => useHomeUrl()).result.current).toBe('/home/');
    for (const unsafe of [
      'https://evil.example/',
      '//evil.example/',
      '/\\evil.example/',
      'javascript:alert(1)',
      'dashboard/',
    ]) {
      page.props = { homeUrl: unsafe };
      expect(renderHook(() => useHomeUrl()).result.current).toBe('/');
    }
  });
});
