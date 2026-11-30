import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { ExtensionRegistry, ExtensionsProvider } from '@simple-module-py/ui/extensions';
import { LayoutComponentsProvider } from '@simple-module-py/ui/layouts/LayoutComponentsProvider';
import type { BrandingShared } from '@simple-module-py/ui/types';
import { act, render, renderHook, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  signIn: vi.fn(),
  apiPost: vi.fn(),
}));

vi.mock('../users/ui/utils/signIn', () => ({
  signIn: (...args: unknown[]) => apiMocks.signIn(...args),
}));

vi.mock('../users/pages/api.generated', () => ({
  api: {
    POST: (...args: unknown[]) => apiMocks.apiPost(...args),
  },
}));

const pageState = vi.hoisted(() => ({
  branding: {
    appName: 'Acme',
    logoUrl: null,
    loginHeading: null as string | null,
    loginTagline: null as string | null,
  } as Partial<BrandingShared>,
}));

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { visit: vi.fn() },
  usePage: () => ({ props: { branding: pageState.branding } }),
}));

import Login from '../users/pages/Login';
import * as usersUi from '../users/ui/index';

const baseProps = {
  allow_signup: false,
  demo_signin: { accounts: [], read_only: false },
  login_redirect_url: '/dashboard',
  oauth_providers: [{ name: 'microsoft', display_name: 'IIASA' }],
  remember_me_days: 30,
};

afterEach(() => {
  pageState.branding = {
    appName: 'Acme',
    logoUrl: null,
    loginHeading: null,
    loginTagline: null,
  };
  configureI18n({ locale: 'en', messages: {} });
});

describe('users Login branding and extension hooks', () => {
  it('falls back to the default i18n aside copy when branding login copy is unset', () => {
    configureI18n({
      locale: 'en',
      messages: {
        [keys.users.login.aside_heading]: 'Default heading',
        [keys.users.login.aside_body]: 'Default tagline',
      },
    });
    render(<Login {...baseProps} />);
    expect(screen.getByText('Default heading')).toBeInTheDocument();
    expect(screen.getByText('Default tagline')).toBeInTheDocument();
  });

  it('renders branding loginHeading and loginTagline when set', () => {
    pageState.branding = {
      appName: 'GeoWiki',
      logoUrl: null,
      loginHeading: 'Map the planet together',
      loginTagline: 'Sign in with your IIASA account to classify imagery.',
    };
    render(<Login {...baseProps} />);
    expect(screen.getByText('Map the planet together')).toBeInTheDocument();
    expect(
      screen.getByText('Sign in with your IIASA account to classify imagery.'),
    ).toBeInTheDocument();
  });

  it('replaces the default aside with a host-registered LoginAside layout component', () => {
    const registry = new ExtensionRegistry();
    registry.registerLayout('LoginAside', () => (
      <section data-testid="custom-login-aside">
        <h2>Custom illustration</h2>
      </section>
    ));

    render(
      <ExtensionsProvider registry={registry}>
        <LayoutComponentsProvider>
          <Login {...baseProps} />
        </LayoutComponentsProvider>
      </ExtensionsProvider>,
    );

    expect(screen.getByTestId('custom-login-aside')).toBeInTheDocument();
    expect(screen.getByText('Custom illustration')).toBeInTheDocument();
    expect(screen.queryByText(keys.users.login.aside_heading)).toBeNull();
    // Form and native OAuth button remain intact.
    expect(document.querySelector('input[type="email"]')).toBeInTheDocument();
    expect(document.querySelector('a[href="/api/users/auth/microsoft/login"]')).toHaveAttribute(
      'data-native-link',
    );
  });

  it('exports LoginForm and useLoginState as public API from users/ui/index', () => {
    expect(typeof usersUi.LoginForm).toBe('function');
    expect(typeof usersUi.useLoginState).toBe('function');
    expect(typeof usersUi.WaitingOnYou).toBe('function');
    expect(typeof usersUi.DemoSignIn).toBe('function');
    expect(typeof usersUi.signIn).toBe('function');
  });

  it('syncs email on direct submitLogin so verification resend targets the submitted address', async () => {
    apiMocks.signIn.mockResolvedValueOnce({ status: 400, detail: 'LOGIN_USER_NOT_VERIFIED' });
    apiMocks.apiPost.mockResolvedValueOnce({
      response: new Response(null, { status: 202 }),
      data: undefined,
      error: undefined,
    });

    const { result } = renderHook(() =>
      usersUi.useLoginState({ login_redirect_url: '/dashboard', oauth_error: null }),
    );
    expect(result.current.email).toBe('');

    await act(async () => {
      result.current.submitLogin('unverified@example.com', 'secret');
      await Promise.resolve();
    });
    expect(result.current.needsVerification).toBe(true);
    expect(result.current.email).toBe('unverified@example.com');

    await act(async () => {
      result.current.handleResendVerification();
      await Promise.resolve();
    });
    expect(apiMocks.apiPost).toHaveBeenCalledWith('/api/users/auth/request-verify-token', {
      body: { email: 'unverified@example.com' },
    });
    expect(result.current.resent).toBe(true);
  });
});
