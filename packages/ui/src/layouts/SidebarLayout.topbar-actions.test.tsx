import { act, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import { renderToString } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@inertiajs/react')>()),
  usePage: () => ({
    url: '/dashboard',
    props: {
      menus: { sidebar: [{ label: 'Dashboard', url: '/dashboard', icon: 'home' }] },
      auth: { user: { name: 'Jane', email: 'jane@example.com' }, permissions: [] },
    },
  }),
  Link: ({
    href,
    children,
    ...rest
  }: { href: string; children: React.ReactNode } & Record<string, unknown>) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock('@simple-module-py/i18n', () => {
  const keys = new Proxy(
    {},
    { get: () => new Proxy({}, { get: () => new Proxy({}, { get: (_t, p) => String(p) }) }) },
  );
  return { useT: () => ({ t: (k: string) => k }), t: (k: string) => k, keys };
});

vi.mock('../components/BrandingFooter', () => ({ BrandingFooter: () => null }));
vi.mock('../components/BrandingHead', () => ({ BrandingHead: () => null }));
vi.mock('../components/BrandingBanner', () => ({ BrandingBanner: () => null }));
vi.mock('../components/DemoBanner', () => ({ DemoBanner: () => null }));
vi.mock('../components/BrandingMark', () => ({ BrandingMark: () => null }));
vi.mock('../components/CommandPalette', () => ({ CommandPalette: () => null }));
vi.mock('../components/LocaleSwitcher', () => ({
  LocaleSwitcher: () => null,
  useHasMultipleLocales: () => false,
}));
vi.mock('./SidebarUserMenu', () => ({ SidebarUserMenu: () => null }));

import { ExtensionRegistry, ExtensionsProvider, slots } from '../extensions';
import { AuthenticatedLayout } from './AuthenticatedLayout';

/** Width-aware matchMedia stub that parses `(min-width: Nrem|Npx)`. */
function stubViewportWidth(initialPx: number) {
  let width = initialPx;
  const parseMinPx = (query: string) => {
    const match = query.match(/min-width:\s*([\d.]+)(rem|px)/);
    if (!match) return Number.POSITIVE_INFINITY;
    return match[2] === 'rem' ? Number(match[1]) * 16 : Number(match[1]);
  };
  const subscribers = new Map<
    string,
    { matches: boolean; listeners: Set<(e: MediaQueryListEvent) => void> }
  >();
  vi.stubGlobal('matchMedia', (query: string) => {
    const minPx = parseMinPx(query);
    let entry = subscribers.get(query);
    if (!entry) {
      entry = { matches: width >= minPx, listeners: new Set() };
      subscribers.set(query, entry);
    }
    return {
      media: query,
      get matches() {
        return entry.matches;
      },
      addEventListener: (_type: string, cb: (e: MediaQueryListEvent) => void) =>
        entry.listeners.add(cb),
      removeEventListener: (_type: string, cb: (e: MediaQueryListEvent) => void) =>
        entry.listeners.delete(cb),
    };
  });
  return {
    setWidth(nextPx: number) {
      width = nextPx;
      for (const [query, entry] of subscribers) {
        const matches = width >= parseMinPx(query);
        if (matches === entry.matches) continue;
        entry.matches = matches;
        const event = { matches, media: query } as MediaQueryListEvent;
        for (const cb of [...entry.listeners]) cb(event);
      }
    },
  };
}

describe('SidebarLayout topbar.actions single-surface mounting', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('mounts only the active surface across the 64rem (1024px) breakpoint', () => {
    const viewport = stubViewportWidth(1024);
    const events: string[] = [];
    const registry = new ExtensionRegistry();
    registry.registerSlot(slots.topbarActions, {
      id: 'test.bell',
      component: ({ surface }) => {
        useEffect(() => {
          events.push(`mount:${surface}`);
          return () => {
            events.push(`unmount:${surface}`);
          };
        }, [surface]);
        return <button type="button" data-testid={`bell-${surface}`}>{`Bell (${surface})`}</button>;
      },
    });

    render(
      <ExtensionsProvider registry={registry}>
        <AuthenticatedLayout>page</AuthenticatedLayout>
      </ExtensionsProvider>,
    );

    expect(screen.getByTestId('bell-desktop')).toBeInTheDocument();
    expect(screen.queryByTestId('bell-mobile')).not.toBeInTheDocument();
    expect(events).toEqual(['mount:desktop']);

    act(() => viewport.setWidth(1023));

    expect(screen.queryByTestId('bell-desktop')).not.toBeInTheDocument();
    expect(screen.getByTestId('bell-mobile')).toBeInTheDocument();
    expect(events).toEqual(['mount:desktop', 'unmount:desktop', 'mount:mobile']);

    act(() => viewport.setWidth(1024));

    expect(screen.getByTestId('bell-desktop')).toBeInTheDocument();
    expect(screen.queryByTestId('bell-mobile')).not.toBeInTheDocument();
    expect(events).toEqual([
      'mount:desktop',
      'unmount:desktop',
      'mount:mobile',
      'unmount:mobile',
      'mount:desktop',
    ]);
  });

  it('mounts neither surface when matchMedia is unavailable (unknown viewport)', () => {
    vi.stubGlobal('matchMedia', undefined);
    const registry = new ExtensionRegistry();
    registry.registerSlot(slots.topbarActions, {
      id: 'test.bell',
      component: ({ surface }) => <button type="button" data-testid={`bell-${surface}`} />,
    });

    render(
      <ExtensionsProvider registry={registry}>
        <AuthenticatedLayout>page</AuthenticatedLayout>
      </ExtensionsProvider>,
    );

    expect(screen.queryByTestId('bell-desktop')).not.toBeInTheDocument();
    expect(screen.queryByTestId('bell-mobile')).not.toBeInTheDocument();
  });

  it('omits both surfaces during server rendering via the server snapshot', () => {
    const registry = new ExtensionRegistry();
    registry.registerSlot(slots.topbarActions, {
      id: 'test.bell',
      component: ({ surface }) => <button type="button" data-testid={`bell-${surface}`} />,
    });

    const html = renderToString(
      <ExtensionsProvider registry={registry}>
        <AuthenticatedLayout>page</AuthenticatedLayout>
      </ExtensionsProvider>,
    );

    expect(html).not.toContain('bell-desktop');
    expect(html).not.toContain('bell-mobile');
  });
});
