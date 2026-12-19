import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

let URL = '/admin/background-tasks/7';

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

vi.mock('@simple-module-py/i18n', () => {
  const labels: Record<string, string> = {
    'ui.sidebar.open': 'Open sidebar',
    'ui.sidebar.back': 'Back',
  };
  return {
    useT: () => ({ t: (key: string) => labels[key] ?? key }),
    keys: { ui: { sidebar: { open: 'ui.sidebar.open', back: 'ui.sidebar.back' } } },
  };
});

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

const spyMounted = vi.fn();
function SpyAction() {
  spyMounted();
  return <button type="button">Extra action</button>;
}

describe('MobileBar', () => {
  it('falls back to the app name and the hamburger before a page reports', () => {
    const onOpen = vi.fn();
    render(<PageHeadingProvider>{bar({ onOpen })}</PageHeadingProvider>);
    expect(screen.getByText('Acme Admin')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Open sidebar' }));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it('shows the page title and the user’s initials', () => {
    render(
      <PageHeadingProvider>
        <Page heading={{ title: 'Dashboard' }} />
        {bar()}
      </PageHeadingProvider>,
    );
    expect(screen.getByText('Dashboard')).toBeInTheDocument();
    expect(screen.getByText('AR')).toBeInTheDocument();
    expect(screen.queryByText('Acme Admin')).toBeNull();
  });

  it.each(['/admin/users/', '/admin/background-tasks/7'])(
    'keeps the drawer trigger beside a declared back link on %s (#1399)',
    (url) => {
      URL = url;
      const onOpen = vi.fn();
      render(
        <PageHeadingProvider>
          <Page
            heading={{ title: 'generate_thumbnail', back: '/admin/background-tasks', mono: true }}
          />
          {bar({ onOpen })}
        </PageHeadingProvider>,
      );
      expect(screen.getByRole('link', { name: 'Back' })).toHaveAttribute(
        'href',
        '/admin/background-tasks',
      );
      const trigger = screen.getByRole('button', { name: 'Open sidebar' });
      expect(trigger).toHaveClass('min-h-11', 'min-w-11');
      fireEvent.click(trigger);
      expect(onOpen).toHaveBeenCalledOnce();
      expect(screen.getByText('generate_thumbnail')).toHaveClass('font-mono');
    },
  );

  it('keeps the existing app-shell back-link behavior', () => {
    render(
      <PageHeadingProvider>
        <Page heading={{ title: 'Details', back: '/files' }} />
        {bar({ keepMenuTrigger: false })}
      </PageHeadingProvider>,
    );
    expect(screen.getByRole('link', { name: 'Back' })).toHaveAttribute('href', '/files');
    expect(screen.queryByRole('button', { name: 'Open sidebar' })).toBeNull();
  });

  it('renders the page’s mobile action instead of the avatar', () => {
    render(
      <PageHeadingProvider>
        <Page
          heading={{ title: 'Users', mobileAction: { label: '+ Add', href: '/admin/users/add' } }}
        />
        {bar()}
      </PageHeadingProvider>,
    );
    expect(screen.getByRole('link', { name: '+ Add' })).toHaveAttribute('href', '/admin/users/add');
    expect(screen.queryByText('AR')).toBeNull();
  });

  it('runs an onClick mobile action', () => {
    const onClick = vi.fn();
    render(
      <PageHeadingProvider>
        <Page heading={{ title: 'Files', mobileAction: { label: 'Upload', onClick } }} />
        {bar()}
      </PageHeadingProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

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

  it('renders topbar.actions contributions in order with mobile surface', () => {
    withMobileViewport(() => {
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
        '[--primary:var(--color-primary-400)]',
        '[--primary-foreground:var(--color-app-sidebar)]',
      );
    });
  });

  it('suppresses topbar.actions on mobile when the page declares a mobileAction', () => {
    withMobileViewport(() => {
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

  it('does not transiently mount topbar.actions before a page with mobileAction registers', () => {
    withMobileViewport(() => {
      spyMounted.mockClear();
      const registry = new ExtensionRegistry();
      registry.registerSlot(slots.topbarActions, {
        id: 'mod.spy',
        component: SpyAction,
      });
      const { rerender } = render(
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
      expect(spyMounted).not.toHaveBeenCalled();

      URL = '/admin/dashboard';
      rerender(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            <Page heading={{ title: 'Dashboard' }} />
            {bar({ currentUrl: '/admin/dashboard' })}
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(spyMounted).toHaveBeenCalledTimes(1);

      URL = '/admin/users/';
      rerender(
        <ExtensionsProvider registry={registry}>
          <PageHeadingProvider>
            <Page
              heading={{
                title: 'Users',
                mobileAction: { label: '+ Add', href: '/admin/users/add' },
              }}
            />
            {bar({ currentUrl: '/admin/users/' })}
          </PageHeadingProvider>
        </ExtensionsProvider>,
      );
      expect(spyMounted).toHaveBeenCalledTimes(1);
    });
  });

  it('mounts topbar.actions on pages that never report a heading', () => {
    withMobileViewport(() => {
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
