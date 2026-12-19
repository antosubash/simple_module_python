import { fireEvent, render, screen } from '@testing-library/react';
import { useEffect, useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

let URL = '/admin/dashboard';

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ url: URL, props: {} }),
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

vi.mock('@simple-module-py/i18n', () => ({
  useT: () => ({ t: (key: string) => key }),
  keys: { ui: { sidebar: { open: 'ui.sidebar.open', back: 'ui.sidebar.back' } } },
}));

import {
  type Heading,
  PageHeadingProvider,
  useReportPageHeading,
} from '../components/page-heading';
import { Button } from '../components/ui/button';
import { ExtensionRegistry, ExtensionsProvider, slots } from '../extensions';
import { MobileBar } from './MobileBar';
import { DEFAULT_SIDEBAR_THEME } from './sidebar-theme';

const THEME = { ...DEFAULT_SIDEBAR_THEME, mobileTitleLabel: 'SimpleModule' };
const USER = { name: 'Ada Rowe', email: 'ada@example.com', roles: ['admin'] };

function Page({ heading }: { heading: Omit<Heading, 'url'> }) {
  useReportPageHeading(heading);
  return null;
}

function bar(extra: Partial<React.ComponentProps<typeof MobileBar>> = {}) {
  return (
    <MobileBar
      theme={THEME}
      appName="Acme Admin"
      currentUrl={URL}
      user={USER}
      onOpen={() => {}}
      sidebarOpen={false}
      sidebarId="test-sidebar"
      keepMenuTrigger
      {...extra}
    />
  );
}

function withMobileViewport(run: () => void) {
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  try {
    run();
  } finally {
    vi.unstubAllGlobals();
  }
}

const spyMounted = vi.fn();
function SpyAction() {
  useEffect(() => {
    spyMounted();
  }, []);
  const [count, setCount] = useState(0);
  return (
    <button type="button" onClick={() => setCount((n) => n + 1)}>
      {`Count ${count}`}
    </button>
  );
}

describe('MobileBar topbar.actions', () => {
  it('renders topbar.actions contributions in order with dark-surface contrast tokens', () => {
    withMobileViewport(() => {
      URL = '/admin/dashboard';
      const registry = new ExtensionRegistry();
      registry.registerSlot(slots.topbarActions, {
        id: 'mod_b.late',
        order: 20,
        component: ({ surface }) => <Button variant="ghost">{`late:${surface}`}</Button>,
      });
      registry.registerSlot(slots.topbarActions, {
        id: 'mod_a.early',
        order: 5,
        component: ({ surface }) => <button type="button">{`early:${surface}`}</button>,
      });
      render(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            <Page heading={{ title: 'Dashboard' }} />
            {bar()}
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      const early = screen.getByRole('button', { name: 'early:mobile' });
      const late = screen.getByRole('button', { name: 'late:mobile' });
      const avatar = screen.getByText('AR');
      expect(early.compareDocumentPosition(late) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(late.compareDocumentPosition(avatar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(late.parentElement).toHaveClass(
        'text-app-sidebar-text',
        '[--background:var(--color-app-sidebar)]',
        '[--foreground:var(--color-app-sidebar-text)]',
        '[--accent:var(--color-app-sidebar-hover)]',
        '[--accent-foreground:var(--color-app-sidebar-text)]',
        '[--border:var(--color-dark-border)]',
        '[--color-border:var(--color-dark-border)]',
        '[--input:var(--color-dark-border-hover)]',
        '[--primary:var(--color-primary-400)]',
        '[--primary-foreground:var(--color-app-sidebar)]',
      );
    });
  });

  it('suppresses topbar.actions on mobile when the page declares a mobileAction', () => {
    withMobileViewport(() => {
      URL = '/admin/users/';
      const registry = new ExtensionRegistry();
      registry.registerSlot(slots.topbarActions, {
        id: 'mod.action',
        component: () => <button type="button">Extra action</button>,
      });
      render(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            <Page
              heading={{
                title: 'Users',
                mobileAction: { label: '+ Add', href: '/admin/users/add' },
              }}
            />
            {bar()}
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(screen.getByRole('link', { name: '+ Add' })).toHaveAttribute(
        'href',
        '/admin/users/add',
      );
      expect(screen.queryByRole('button', { name: 'Extra action' })).not.toBeInTheDocument();
    });
  });

  it('avoids transient mounts on mobileAction pages and preserves state across actionless URLs', () => {
    withMobileViewport(() => {
      spyMounted.mockClear();
      URL = '/admin/users/';
      const registry = new ExtensionRegistry();
      registry.registerSlot(slots.topbarActions, {
        id: 'mod.spy',
        component: SpyAction,
      });
      const { rerender } = render(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            {bar()}
            <Page
              heading={{
                title: 'Users',
                mobileAction: { label: '+ Add', href: '/admin/users/add' },
              }}
            />
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(spyMounted).not.toHaveBeenCalled();

      URL = '/admin/permissions/?q=a';
      rerender(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            {bar({ currentUrl: URL })}
            <Page heading={{ title: 'Permissions' }} />
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(spyMounted).toHaveBeenCalledTimes(1);
      fireEvent.click(screen.getByRole('button', { name: 'Count 0' }));
      expect(screen.getByRole('button', { name: 'Count 1' })).toBeInTheDocument();

      // Query-only URL change on an actionless page must not remount or reset state.
      URL = '/admin/permissions/?q=ab';
      rerender(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            {bar({ currentUrl: URL })}
            <Page heading={{ title: 'Permissions' }} />
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(spyMounted).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: 'Count 1' })).toBeInTheDocument();

      // Navigating to a page with mobileAction unmounts topbar.actions without remounting it.
      URL = '/admin/users/';
      rerender(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            {bar({ currentUrl: URL })}
            <Page
              heading={{
                title: 'Users',
                mobileAction: { label: '+ Add', href: '/admin/users/add' },
              }}
            />
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(spyMounted).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole('button', { name: /Count/ })).not.toBeInTheDocument();
    });
  });

  it('mounts topbar.actions on pages that never report a heading', () => {
    withMobileViewport(() => {
      URL = '/plain';
      const registry = new ExtensionRegistry();
      registry.registerSlot(slots.topbarActions, {
        id: 'mod.plain',
        component: ({ surface }) => <button type="button">{`plain:${surface}`}</button>,
      });
      render(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>{bar()}</PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(screen.getByRole('button', { name: 'plain:mobile' })).toBeInTheDocument();
    });
  });
});
