import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { cleanup, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, test, vi } from 'vitest';
import { ExtensionRegistry, ExtensionsProvider } from '../extensions';
import { LayoutComponentsProvider } from '../layouts/LayoutComponentsProvider';

configureI18n({
  locale: 'en',
  messages: {
    'ui.error_page.forbidden_description':
      "Your role doesn't include the permission this page needs. Ask an admin to grant it.",
    'ui.error_page.forbidden_permission':
      "Your role doesn't include {permission}. Ask an admin to grant it.",
    'ui.error_page.not_found_description': 'That page is not here.',
  },
});

const mocks = vi.hoisted(() => ({
  page: { url: '/', props: { auth: { user: null } } } as {
    url: string;
    props: Record<string, unknown>;
  },
  useRealAppShell: false,
}));
vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, ...rest }: { children?: unknown }) => <a {...rest}>{children as never}</a>,
  router: { visit: vi.fn(), reload: vi.fn() },
  usePage: () => mocks.page,
}));
vi.mock('../layouts/AdminLayout', () => ({
  AdminLayout: ({ children }: { children?: ReactNode }) => (
    <div data-testid="admin-layout">{children}</div>
  ),
}));
vi.mock('../layouts/AuthenticatedLayout', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../layouts/AuthenticatedLayout')>();
  return {
    ...actual,
    AuthenticatedLayout: (props: { children?: ReactNode }) =>
      mocks.useRealAppShell ? (
        <actual.AuthenticatedLayout {...props} />
      ) : (
        <div data-testid="app-layout">{props.children}</div>
      ),
  };
});

const { default: ErrorPage } = await import('./ErrorPage');
const { AppShellLayout } = await import('../layouts/AuthenticatedLayout');
const { ErrorShell } = await import('./ErrorShell');

function renderError(props: Record<string, unknown>) {
  // cast-ok: Inertia attaches layout as a static property on page components
  render(
    (ErrorPage as unknown as { layout: (p: ReactNode) => ReactNode }).layout(
      <ErrorPage {...(props as never)} />,
    ),
  );
}
const HostAppShell = ({ children }: { children: ReactNode }) => (
  <div data-testid="host-app-shell">{children}</div>
);
const HostErrorShell = ({ children }: { children: ReactNode }) => (
  <div data-testid="host-error-shell">{children}</div>
);
const ADMIN_MENUS = { menus: { adminSidebar: [{ label: 'Users', url: '/admin/users/' }] } };

beforeEach(() => {
  mocks.useRealAppShell = false;
  mocks.page = { url: '/', props: { auth: { user: null } } };
});

describe('ErrorPage and LayoutComponents overrides', () => {
  test('403 renders required_permission as code beating server message, else server message or fallback', () => {
    renderError({
      status: 403,
      message: 'Permission required: settings.manage',
      required_permission: 'settings.manage',
    });
    expect(screen.getByText('settings.manage').tagName).toBe('CODE');
    expect(
      screen.getByText(/Your role doesn't include/).textContent?.replace(/\s+/g, ' '),
    ).toContain("Your role doesn't include settings.manage.");
    expect(screen.queryByText(/^Permission required:/)).not.toBeInTheDocument();
    cleanup();

    render(<ErrorPage status={403} message="Read-only." required_permission={null} />);
    expect(screen.getByText('Read-only.')).toBeInTheDocument();
    cleanup();

    render(<ErrorPage status={403} message="" required_permission={null} />);
    expect(
      screen.getByText(
        "Your role doesn't include the permission this page needs. Ask an admin to grant it.",
      ),
    ).toBeInTheDocument();
  });

  test('selects AdminLayout under /admin, AuthenticatedLayout outside /admin when signed in, else bare', () => {
    mocks.page = {
      url: '/admin/users/999999',
      props: { auth: { isAuthenticated: true }, ...ADMIN_MENUS },
    };
    renderError({ status: 404, message: '' });
    expect(screen.getByTestId('admin-layout')).toBeInTheDocument();
    cleanup();

    for (const [url, props, status] of [
      ['/admin/users/', { auth: { isAuthenticated: false }, ...ADMIN_MENUS }, 401],
      ['/administer', { auth: { isAuthenticated: true }, ...ADMIN_MENUS }, 404],
      ['/admin/users/', { auth: { isAuthenticated: true }, menus: { adminSidebar: [] } }, 403],
      ['/admin/users/', {}, 500],
    ] as const) {
      mocks.page = { url, props };
      renderError({ status, message: '' });
      expect(screen.queryByTestId('admin-layout')).not.toBeInTheDocument();
      cleanup();
    }

    mocks.page = {
      url: '/reports',
      props: { auth: { isAuthenticated: true }, menus: { sidebar: [{ label: 'Home', url: '/' }] } },
    };
    renderError({ status: 404, message: '' });
    expect(screen.getByTestId('app-layout')).toBeInTheDocument();
    cleanup();

    mocks.page = {
      url: '/does-not-exist',
      props: {
        auth: { isAuthenticated: false },
        menus: { sidebar: [{ label: 'Home', url: '/' }] },
      },
    };
    renderError({ status: 404, message: '' });
    expect(screen.queryByTestId('app-layout')).not.toBeInTheDocument();
  });

  it('uses registered AppLayout in ErrorShell and AppShellLayout, preferring ErrorLayout', () => {
    mocks.useRealAppShell = true;
    mocks.page = {
      url: '/campaigns/1',
      props: {
        auth: {
          isAuthenticated: true,
          user: { id: 'u-1', email: 'a@b.c', name: 'Alice', roles: [] },
        },
        menus: { sidebar: [], adminSidebar: [], userDropdown: [] },
      },
    };
    const reg = new ExtensionRegistry();
    reg.registerLayout('AppLayout', HostAppShell);
    const { rerender } = render(
      <ExtensionsProvider registry={reg}>
        <LayoutComponentsProvider>
          <ErrorShell>
            <span>F</span>
          </ErrorShell>
          <AppShellLayout>
            <span>P</span>
          </AppShellLayout>
        </LayoutComponentsProvider>
      </ExtensionsProvider>,
    );
    expect(screen.getAllByTestId('host-app-shell')).toHaveLength(2);
    reg.registerLayout('ErrorLayout', HostErrorShell);
    rerender(
      <ExtensionsProvider registry={reg}>
        <LayoutComponentsProvider>
          <ErrorShell>
            <span>Custom</span>
          </ErrorShell>
        </LayoutComponentsProvider>
      </ExtensionsProvider>,
    );
    expect(screen.getByTestId('host-error-shell')).toBeInTheDocument();
  });
});
