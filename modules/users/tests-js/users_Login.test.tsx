import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { ExtensionRegistry, ExtensionsProvider } from '@simple-module-py/ui/extensions';
import { LayoutComponentsProvider } from '@simple-module-py/ui/layouts/LayoutComponentsProvider';
import { setCsrfToken } from '@simple-module-py/ui/lib/api';
import { shouldInterceptNavigation } from '@simple-module-py/ui/lib/spa-links';
import type { BrandingShared } from '@simple-module-py/ui/types';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { afterEach, describe, expect, it, test, vi } from 'vitest';

const visit = vi.hoisted(() => vi.fn());
const pageState = vi.hoisted(() => ({
  branding: {
    appName: 'Acme',
    logoUrl: null,
    loginHeading: null,
    loginTagline: null,
  } as Partial<BrandingShared>,
}));

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { visit },
  usePage: () => ({ props: { branding: pageState.branding } }),
}));

import { LoginForm } from '../users/auth_local/components/LoginForm';
import { api } from '../users/pages/api.generated';
import Login from '../users/pages/Login';
import * as usersUi from '../users/ui/index';
import { json, sent, stubFetch } from './users_fixtures';

const baseLoginProps = {
  allow_signup: false,
  demo_signin: { accounts: [], read_only: false },
  login_redirect_url: '/dashboard',
  oauth_providers: [],
  remember_me_days: 30,
};

afterEach(() => {
  setCsrfToken(undefined);
  pageState.branding = { appName: 'Acme', logoUrl: null, loginHeading: null, loginTagline: null };
  configureI18n({ locale: 'en', messages: {} });
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe('LoginForm', () => {
  const formProps = {
    email: '',
    onEmailChange: vi.fn(),
    password: '',
    onPasswordChange: vi.fn(),
    remember: false,
    onRememberChange: vi.fn(),
    rememberDays: 30,
    loading: false,
    onSubmit: vi.fn(),
    allowSignup: false,
    oauthProviders: [],
  };

  test('translates/falls back OAuth labels, skips SPA interception, and toggles alerts', () => {
    configureI18n({
      locale: 'en',
      messages: {
        'custom.login.sso': 'Staff SSO',
        [keys.users.login.continue_with]: 'Continue with {name}',
      },
    });
    const { rerender } = render(
      <LoginForm
        {...formProps}
        error="Invalid credentials"
        oauthProviders={[
          { name: 'custom', display_name: 'Fallback', label_key: 'custom.login.sso', icon: 'key' },
          { name: 'microsoft', display_name: 'IIASA', label_key: 'custom.login.missing' },
        ]}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Invalid credentials');
    const sso = screen.getByRole<HTMLAnchorElement>('link', { name: 'Continue with Staff SSO' });
    const ms = screen.getByRole<HTMLAnchorElement>('link', { name: 'Continue with IIASA' });
    expect(sso).toHaveAttribute('href', '/api/users/auth/custom/login');
    expect(sso.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    expect(ms).toHaveAttribute('data-native-link');
    expect(shouldInterceptNavigation(ms, new URL(window.location.href))).toBe(false);

    rerender(<LoginForm {...formProps} error={null} oauthProviders={[]} />);
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('users Login page & branding', () => {
  const submit = () => {
    fireEvent.change(document.querySelector('input[type="email"]') as HTMLElement, {
      target: { value: 'a@example.com' },
    });
    fireEvent.change(document.querySelector('input[type="password"]') as HTMLElement, {
      target: { value: 'secret-pw' },
    });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
  };

  it('handles dev accounts, translated/untrusted OAuth codes, and login submit responses', async () => {
    render(
      <Login
        {...baseLoginProps}
        dev_accounts={[{ label: 'Admin', email: 'admin@example.com', password: 'AdminPass1!' }]}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Admin' }));
    expect(document.querySelector('input[type="email"]')).toHaveValue('admin@example.com');
    cleanup();

    configureI18n({
      locale: 'en',
      messages: { [keys.users.login.oauth_account_not_verified]: 'Refused.' },
    });
    render(<Login {...baseLoginProps} oauth_error="account_not_verified" />);
    expect(screen.getByRole('alert')).toHaveTextContent('Refused.');
    cleanup();

    render(<Login {...baseLoginProps} oauth_error="<script>bad</script>" />);
    expect(screen.queryByRole('alert')).toBeNull();
    cleanup();

    setCsrfToken('anonymous-session-token');
    const mock = stubFetch(() => new Response(null, { status: 204 }));
    render(<Login {...baseLoginProps} />);
    submit();
    await waitFor(() => expect(visit).toHaveBeenCalledWith('/dashboard'));
    const call = await sent(mock);
    expect(call.path).toBe('/api/users/auth/login');
    expect(call.method).toBe('POST');
    expect(call.csrf).toBe('anonymous-session-token');
    expect(call.contentType).toContain('application/x-www-form-urlencoded');
    expect(call.credentials).toBe('same-origin');
    const form = new URLSearchParams(call.text);
    expect(form.get('username')).toBe('a@example.com');
    expect(form.get('password')).toBe('secret-pw');
    expect(form.get('remember')).toBe('false');

    for (const [resp, expected] of [
      [() => json(429, { detail: 'slow' }), keys.users.login.error_rate_limited],
      [
        () => json(400, { detail: 'LOGIN_BAD_CREDENTIALS' }),
        keys.users.login.error_invalid_credentials,
      ],
      [
        () => {
          throw new TypeError('offline');
        },
        keys.users.common.error_try_again,
      ],
    ] as const) {
      cleanup();
      stubFetch(resp);
      render(<Login {...baseLoginProps} />);
      submit();
      expect(await screen.findByText(expected)).toBeInTheDocument();
    }

    cleanup();
    stubFetch(() => json(400, { detail: 'LOGIN_USER_NOT_VERIFIED' }));
    render(<Login {...baseLoginProps} />);
    submit();
    await waitFor(() => expect(document.querySelector('input[type="password"]')).toBeNull());
  });

  it('supports branding copy, LoginAside extension, public exports, and useLoginState resend', async () => {
    pageState.branding = {
      appName: 'GeoWiki',
      loginHeading: 'Map together',
      loginTagline: 'Classify',
    };
    render(<Login {...baseLoginProps} />);
    expect(screen.getByText('Map together')).toBeInTheDocument();
    cleanup();

    const registry = new ExtensionRegistry();
    registry.registerLayout('LoginAside', () => (
      <section data-testid="custom-aside">Custom</section>
    ));
    render(
      <ExtensionsProvider registry={registry}>
        <LayoutComponentsProvider>
          <Login
            {...baseLoginProps}
            oauth_providers={[{ name: 'microsoft', display_name: 'IIASA' }]}
          />
        </LayoutComponentsProvider>
      </ExtensionsProvider>,
    );
    expect(screen.getByTestId('custom-aside')).toBeInTheDocument();
    expect(typeof usersUi.LoginForm).toBe('function');

    const postSpy = vi
      .spyOn(api, 'POST')
      .mockResolvedValueOnce({
        response: new Response(null, { status: 400 }),
        data: undefined,
        error: { detail: 'LOGIN_USER_NOT_VERIFIED' },
      } as never)
      .mockResolvedValueOnce({
        response: new Response(null, { status: 202 }),
        data: undefined,
        error: undefined,
      } as never);
    const { result } = renderHook(() =>
      usersUi.useLoginState({ login_redirect_url: '/dashboard', oauth_error: null }),
    );
    await act(async () => {
      result.current.submitLogin('unverified@example.com', 'secret');
      await Promise.resolve();
    });
    expect(result.current.needsVerification).toBe(true);
    await act(async () => {
      result.current.handleResendVerification();
      await Promise.resolve();
    });
    expect(postSpy).toHaveBeenCalledWith('/api/users/auth/request-verify-token', {
      body: { email: 'unverified@example.com' },
    });
    expect(result.current.resent).toBe(true);
  });
});
