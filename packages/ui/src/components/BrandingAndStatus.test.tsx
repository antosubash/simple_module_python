import { act, cleanup, render, screen } from '@testing-library/react';
import type React from 'react';
import { afterEach, describe, expect, test, vi } from 'vitest';

const state = vi.hoisted(() => ({ branding: undefined as unknown }));
vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: { branding: state.branding } }),
  Head: ({ children }: { children?: React.ReactNode }) => <>{children}</>,
}));
vi.mock('@simple-module-py/i18n', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@simple-module-py/i18n')>()),
  useT: () => ({
    t: (k: string) =>
      ({
        'ui.offline.title': "You're offline",
        'ui.offline.description': 'Changes may not be saved.',
        'ui.offline.restored': 'Back online',
      })[k] ?? k,
  }),
}));

import { BrandingFooter } from './BrandingFooter';
import { BrandingHead } from './BrandingHead';
import { OfflineBanner } from './OfflineBanner';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Object.defineProperty(navigator, 'onLine', { value: true, configurable: true });
});

describe('BrandingFooter, BrandingHead, and OfflineBanner', () => {
  test('BrandingFooter renders default links/caption and host-configured links/logo/footerText', () => {
    const year = new Date().getFullYear();
    const { rerender } = render(<BrandingFooter appName="Acme" />);
    expect([
      screen.getByText('Acme'),
      screen.getByRole('link', { name: 'Docs' }),
      screen.getByRole('link', { name: 'GitHub' }),
      screen.getByText(`© ${year} Acme`),
    ]).toHaveLength(4);
    expect(screen.queryByText(/MIT/)).not.toBeInTheDocument();

    rerender(<BrandingFooter appName="" links={[]} footerText="   " />);
    expect(screen.getByRole('link', { name: 'Docs' })).toBeInTheDocument();
    expect(screen.getByText(`© ${year}`)).toBeInTheDocument();

    rerender(
      <BrandingFooter
        appName="Acme"
        logoUrl="/logo.png"
        footerText="© 2026 Acme Corp"
        links={[
          { label: 'Handbook', href: '/docs' },
          { label: 'Guide', href: '/docs' },
        ]}
      />,
    );
    expect(screen.getByRole('link', { name: 'Handbook' })).toHaveAttribute('href', '/docs');
    expect(screen.getByRole('link', { name: 'Guide' })).toHaveAttribute('href', '/docs');
    expect(screen.queryByRole('link', { name: 'GitHub' })).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Acme' })).toHaveAttribute('src', '/logo.png');
    expect(screen.getByText('© 2026 Acme Corp')).toBeInTheDocument();
  });

  test('BrandingHead sets CSS vars, ink, theme-color meta, and favicon, restoring on unmount', () => {
    state.branding = undefined;
    for (const p of [
      '--primary',
      '--sidebar-primary',
      '--color-primary-600',
      '--primary-foreground',
      '--sidebar-primary-foreground',
    ])
      document.documentElement.style.removeProperty(p);
    const meta = document.createElement('meta');
    meta.setAttribute('name', 'theme-color');
    meta.setAttribute('content', '#000000');
    document.head.appendChild(meta);

    state.branding = { appName: 'Acme', primaryColor: '#62B8E2', logoUrl: null, faviconUrl: null };
    const { unmount } = render(<BrandingHead />);
    const style = document.documentElement.style;
    expect([
      style.getPropertyValue('--primary'),
      style.getPropertyValue('--primary-foreground'),
      meta.getAttribute('content'),
    ]).toEqual(['#62B8E2', 'oklch(0.2 0.02 250)', '#62B8E2']);
    expect(style.getPropertyValue('--color-primary-600')).toMatch(/^oklch\(/);
    unmount();
    expect([style.getPropertyValue('--color-primary-600'), meta.getAttribute('content')]).toEqual([
      '',
      '#000000',
    ]);
    meta.remove();

    state.branding = { appName: 'Acme', primaryColor: null, logoUrl: null, faviconUrl: '/fav.ico' };
    render(<BrandingHead />);
    expect(style.getPropertyValue('--primary')).toBe('');
    expect(document.querySelector('link[rel="icon"]')).toHaveAttribute('href', '/fav.ico');
  });

  test('OfflineBanner alerts offline, confirms recovery for 3s, and re-arms on subsequent outage', () => {
    vi.useFakeTimers();
    Object.defineProperty(navigator, 'onLine', { value: true, configurable: true });
    const setOnline = (online: boolean) => {
      Object.defineProperty(navigator, 'onLine', { value: online, configurable: true });
      act(() => {
        window.dispatchEvent(new Event(online ? 'online' : 'offline'));
      });
    };
    render(<OfflineBanner />);
    expect(screen.queryByRole('alert')).toBeNull();
    setOnline(false);
    expect(screen.getByRole('alert')).toHaveTextContent("You're offline");
    setOnline(true);
    expect(screen.getByRole('status')).toHaveTextContent('Back online');
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(screen.queryByRole('status')).toBeNull();
    setOnline(false);
    expect(screen.getByRole('alert')).toHaveTextContent("You're offline");
  });
});
