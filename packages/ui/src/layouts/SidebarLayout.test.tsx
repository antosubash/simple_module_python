import { router } from '@inertiajs/react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { renderToString } from 'react-dom/server';
import { toast } from 'sonner';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const pageState = vi.hoisted(() => ({
  url: '/admin/settings',
  menus: {
    sidebar: [{ label: 'Dashboard', url: '/dashboard', icon: 'home' }],
    adminSidebar: [{ label: 'One', url: '/admin/one', icon: 'settings' }],
  },
}));
vi.mock('@inertiajs/react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@inertiajs/react')>()),
  usePage: () => ({
    url: pageState.url,
    props: {
      menus: pageState.menus,
      auth: { user: { name: 'Admin', email: 'admin@example.test', roles: [] }, permissions: [] },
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

import { PageShell } from '../components/PageShell';
import { ExtensionRegistry, ExtensionsProvider, slots } from '../extensions';
import { AdminLayout } from './AdminLayout';
import { AuthenticatedLayout } from './AuthenticatedLayout';
import { LayoutComponentsProvider } from './LayoutComponentsProvider';
import { useDrawerA11y } from './useDrawerA11y';

function stubViewport(initialPx: number) {
  let width = initialPx;
  const minPx = (q: string) => {
    const m = q.match(/min-width:\s*([\d.]+)(rem|px)/);
    return m ? (m[2] === 'rem' ? Number(m[1]) * 16 : Number(m[1])) : Number.POSITIVE_INFINITY;
  };
  const subs = new Map<
    string,
    { matches: boolean; listeners: Set<(e: MediaQueryListEvent) => void> }
  >();
  vi.stubGlobal('matchMedia', (q: string) => {
    const e = subs.get(q) ?? { matches: width >= minPx(q), listeners: new Set() };
    subs.set(q, e);
    return {
      media: q,
      get matches() {
        return e.matches;
      },
      addEventListener: (_: string, cb: (ev: MediaQueryListEvent) => void) => e.listeners.add(cb),
      removeEventListener: (_: string, cb: (ev: MediaQueryListEvent) => void) =>
        e.listeners.delete(cb),
    };
  });
  return (nextPx: number) => {
    width = nextPx;
    for (const [q, e] of subs) {
      const m = width >= minPx(q);
      if (m !== e.matches) {
        e.matches = m;
        for (const cb of [...e.listeners]) cb({ matches: m, media: q } as MediaQueryListEvent);
      }
    }
  };
}

beforeEach(() => {
  pageState.url = '/admin/settings';
});
afterEach(() => {
  toast.dismiss();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function CustomDrawer() {
  const [open, setOpen] = useState(true);
  const close = useCallback(() => setOpen(false), []);
  const ref = useRef<HTMLElement>(null);
  useDrawerA11y(open, close, ref, { desktopQuery: '(min-width: 48rem)' });
  return (
    <aside ref={ref} data-testid="drawer" data-open={open}>
      <button type="button">inside</button>
    </aside>
  );
}

describe('SidebarLayout', () => {
  beforeEach(() => {
    // cast-ok: jsdom has no layout so focus-trap visibility needs a non-empty rect list
    vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([
      {},
    ] as unknown as DOMRectList);
  });

  it('opens modal dialog, traps focus, toggles inert on resize, and closes on backdrop/Escape/navigation', () => {
    const setWidth = stubViewport(1023);
    render(
      <AdminLayout>
        <PageShell title="Settings" back="/admin">
          page
        </PageShell>
      </AdminLayout>,
    );
    expect(document.querySelector('aside')).toHaveAttribute('inert');
    expect(document.querySelector('aside')).toHaveAttribute('aria-hidden', 'true');
    act(() => setWidth(1024));
    expect(document.querySelector('aside')).not.toHaveAttribute('inert');
    expect(document.querySelector('aside')).not.toHaveAttribute('aria-hidden', 'true');
    act(() => setWidth(1023));
    expect(document.querySelector('aside')).toHaveAttribute('aria-hidden', 'true');

    const trigger = screen.getByRole('button', { name: 'open' });
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = screen.getByRole('dialog');
    expect([
      dialog.getAttribute('aria-modal'),
      Boolean(dialog.getAttribute('aria-label')),
      dialog.contains(document.activeElement),
      trigger.getAttribute('aria-expanded'),
    ]).toEqual(['true', true, true, 'true']);
    expect(dialog).not.toHaveAttribute('aria-hidden', 'true');
    expect(trigger).toHaveAttribute('aria-controls', dialog.id);
    expect(within(dialog).getByRole('navigation')).not.toContainElement(
      screen.getByRole('link', { name: 'back_to_app' }),
    );

    const focusables = Array.from(
      dialog.querySelectorAll<HTMLElement>('a[href], button:not([disabled])'),
    );
    focusables[focusables.length - 1].focus();
    fireEvent.keyDown(focusables[focusables.length - 1], { key: 'Tab' });
    expect(document.activeElement).toBe(focusables[0]);
    fireEvent.keyDown(focusables[0], { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(focusables[focusables.length - 1]);

    fireEvent.click(screen.getAllByRole('button', { name: 'close' })[0]);
    expect([screen.queryByRole('dialog'), document.activeElement]).toEqual([null, trigger]);

    fireEvent.click(trigger);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    expect([screen.queryByRole('dialog'), document.activeElement]).toEqual([null, trigger]);
    expect(document.querySelector('aside')).toHaveAttribute('aria-hidden', 'true');

    fireEvent.click(trigger);
    act(() => {
      document.dispatchEvent(
        new CustomEvent('inertia:navigate', {
          detail: { page: { url: '/admin' }, type: 'history' },
        }),
      );
    });
    expect(screen.queryByRole('dialog')).toBeNull();

    fireEvent.click(trigger);
    const stopGuard = router.on('before', () => false);
    document.dispatchEvent(
      new CustomEvent('inertia:before', {
        cancelable: true,
        detail: { visit: { prefetch: false, only: [], except: [], reset: [] } },
      }),
    );
    stopGuard();
    act(() => {
      document.dispatchEvent(new CustomEvent('inertia:clientVisit', { detail: { replace: true } }));
    });
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    act(() => {
      document.dispatchEvent(
        new CustomEvent('inertia:clientVisit', { detail: { replace: false } }),
      );
    });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });

  it('renders chrome overrides, single toaster, skip link, and single-surface topbar.actions', async () => {
    const registry = new ExtensionRegistry();
    registry.registerLayout('Topbar', ({ currentUrl }) => <header>{currentUrl}</header>);
    registry.registerLayout('UserMenu', ({ user }) => <p>{user.email}</p>);
    const admin = render(
      <ExtensionsProvider registry={registry}>
        <LayoutComponentsProvider>
          <AdminLayout>
            <p>content</p>
          </AdminLayout>
        </LayoutComponentsProvider>
      </ExtensionsProvider>,
    );
    expect([
      screen.getByText('/admin/settings').tagName,
      screen.getByText('admin@example.test').tagName,
    ]).toEqual(['HEADER', 'P']);
    await act(async () => {
      toast.success('Layout toast probe');
    });
    expect(await screen.findByText('Layout toast probe')).toBeInTheDocument();
    expect(document.querySelectorAll('[data-sonner-toaster]')).toHaveLength(1);
    admin.unmount();

    pageState.url = '/dashboard';
    const setWidth = stubViewport(1024);
    const events: string[] = [];
    const slotReg = new ExtensionRegistry();
    slotReg.registerSlot(slots.topbarActions, {
      id: 'test.bell',
      component: ({ surface }) => {
        useEffect(() => {
          events.push(`mount:${surface}`);
          return () => {
            events.push(`unmount:${surface}`);
          };
        }, [surface]);
        return (
          <button type="button" data-testid={`bell-${surface}`}>
            {surface}
          </button>
        );
      },
    });
    const app = render(
      <ExtensionsProvider registry={slotReg}>
        <AuthenticatedLayout>
          <p>page</p>
        </AuthenticatedLayout>
      </ExtensionsProvider>,
    );
    expect(document.querySelector('a[href="#main"]')).toHaveClass('sr-only', 'focus:not-sr-only');
    expect(document.getElementById('main')?.getAttribute('tabindex')).toBe('-1');
    expect(screen.getByTestId('bell-desktop')).toBeInTheDocument();
    expect(screen.queryByTestId('bell-mobile')).not.toBeInTheDocument();
    act(() => setWidth(1023));
    expect(screen.getByTestId('bell-mobile')).toBeInTheDocument();
    expect(events).toEqual(['mount:desktop', 'unmount:desktop', 'mount:mobile']);
    app.unmount();

    vi.stubGlobal('matchMedia', undefined);
    const html = renderToString(
      <ExtensionsProvider registry={slotReg}>
        <AuthenticatedLayout>page</AuthenticatedLayout>
      </ExtensionsProvider>,
    );
    expect([html.includes('bell-desktop'), html.includes('bell-mobile')]).toEqual([false, false]);
  });

  it('does not trap focus or lock scrolling above a custom breakpoint on mount', () => {
    stubViewport(56 * 16);
    document.body.style.overflow = '';
    render(
      <>
        <button type="button">opener</button>
        <CustomDrawer />
      </>,
    );
    const opener = screen.getByRole('button', { name: 'opener' });
    opener.focus();
    expect(screen.getByTestId('drawer').dataset.open).toBe('false');
    expect(document.activeElement).toBe(opener);
    expect(document.body.style.overflow).toBe('');
    expect(fireEvent.keyDown(opener, { key: 'Escape' })).toBe(true);
  });
});
