import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ExtensionRegistry, ExtensionsProvider } from '../extensions';
import { AppShellLayout } from '../layouts/AuthenticatedLayout';
import { LayoutComponentsProvider } from '../layouts/LayoutComponentsProvider';
import { ErrorShell } from './ErrorShell';

const mockPage = {
  url: '/campaigns/1',
  props: {
    auth: { isAuthenticated: true, user: { id: 'u-1', email: 'a@b.c', name: 'Alice', roles: [] } },
    menus: { sidebar: [], adminSidebar: [], userDropdown: [] },
  },
};

vi.mock('@inertiajs/react', () => ({
  usePage: () => mockPage,
}));

function HostAppShell({ children }: { children: ReactNode }) {
  return <div data-testid="host-app-shell">{children}</div>;
}

function HostErrorShell({ children }: { children: ReactNode }) {
  return <div data-testid="host-error-shell">{children}</div>;
}

describe('LayoutComponents AppLayout and ErrorLayout overrides (#1253, #1232)', () => {
  beforeEach(() => {
    mockPage.url = '/campaigns/1';
  });

  it('uses registered AppLayout in ErrorShell outside /admin and in AppShellLayout', () => {
    const registry = new ExtensionRegistry();
    registry.registerLayout('AppLayout', HostAppShell);

    render(
      <ExtensionsProvider registry={registry}>
        <LayoutComponentsProvider>
          <ErrorShell>
            <span>Forbidden body</span>
          </ErrorShell>
          <AppShellLayout>
            <span>Profile body</span>
          </AppShellLayout>
        </LayoutComponentsProvider>
      </ExtensionsProvider>,
    );

    expect(screen.getAllByTestId('host-app-shell')).toHaveLength(2);
    expect(screen.getByText('Forbidden body')).toBeInTheDocument();
    expect(screen.getByText('Profile body')).toBeInTheDocument();
  });

  it('uses registered ErrorLayout in ErrorShell when provided', () => {
    const registry = new ExtensionRegistry();
    registry.registerLayout('AppLayout', HostAppShell);
    registry.registerLayout('ErrorLayout', HostErrorShell);

    render(
      <ExtensionsProvider registry={registry}>
        <LayoutComponentsProvider>
          <ErrorShell>
            <span>Custom error body</span>
          </ErrorShell>
        </LayoutComponentsProvider>
      </ExtensionsProvider>,
    );

    expect(screen.getByTestId('host-error-shell')).toBeInTheDocument();
    expect(screen.getByText('Custom error body')).toBeInTheDocument();
  });
});
