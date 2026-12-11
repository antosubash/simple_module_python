import { act, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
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

function stubViewport(initialDesktop: boolean) {
  let matches = initialDesktop;
  const listeners = new Set<(e: MediaQueryListEvent) => void>();
  const media = {
    get matches() {
      return matches;
    },
    addEventListener: (_type: string, cb: (e: MediaQueryListEvent) => void) => listeners.add(cb),
    removeEventListener: (_type: string, cb: (e: MediaQueryListEvent) => void) =>
      listeners.delete(cb),
  };
  vi.stubGlobal('matchMedia', () => media);
  return {
    setDesktop(next: boolean) {
      matches = next;
      const event = { matches: next } as MediaQueryListEvent;
      for (const cb of listeners) cb(event);
    },
  };
}

describe('SidebarLayout topbar.actions single-surface mounting', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('mounts only the active surface and cleans up across desktop/mobile transitions', () => {
    const viewport = stubViewport(true);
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

    act(() => viewport.setDesktop(false));

    expect(screen.queryByTestId('bell-desktop')).not.toBeInTheDocument();
    expect(screen.getByTestId('bell-mobile')).toBeInTheDocument();
    expect(events).toEqual(['mount:desktop', 'unmount:desktop', 'mount:mobile']);

    act(() => viewport.setDesktop(true));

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
});
