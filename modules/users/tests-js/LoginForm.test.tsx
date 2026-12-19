import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { shouldInterceptNavigation } from '@simple-module-py/ui/lib/spa-links';
import { render, screen } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';

import { LoginForm } from '../users/auth_local/components/LoginForm';

const baseProps = {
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

describe('LoginForm', () => {
  test('falls back to the display name when a custom provider translation is missing', () => {
    configureI18n({
      locale: 'en',
      messages: { [keys.users.login.continue_with]: 'Continue with {name}' },
    });
    render(
      <LoginForm
        {...baseProps}
        error={null}
        oauthProviders={[
          { name: 'custom', display_name: 'Staff SSO', label_key: 'custom.login.missing' },
        ]}
      />,
    );
    expect(screen.getByRole('link', { name: 'Continue with Staff SSO' })).toHaveAttribute(
      'href',
      '/api/users/auth/custom/login',
    );
    configureI18n({ locale: 'en', messages: {} });
  });

  test('translates custom provider labels and keeps the registered login URL', () => {
    configureI18n({
      locale: 'en',
      messages: {
        'custom.login.sso': 'Staff SSO',
        [keys.users.login.continue_with]: 'Continue with {name}',
      },
    });
    const { rerender } = render(
      <LoginForm
        {...baseProps}
        error={null}
        oauthProviders={[
          { name: 'custom', display_name: 'Fallback', label_key: 'custom.login.sso', icon: 'key' },
          { name: 'github', display_name: 'GitHub' },
        ]}
      />,
    );
    const custom = screen.getByRole('link', { name: 'Continue with Staff SSO' });
    expect(custom).toHaveAttribute('href', '/api/users/auth/custom/login');
    expect(custom.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    expect(screen.getByRole('link', { name: 'Continue with GitHub' })).toHaveAttribute(
      'href',
      '/api/users/auth/github/login',
    );
    rerender(<LoginForm {...baseProps} error={null} oauthProviders={[]} />);
    expect(screen.queryByRole('link', { name: 'Continue with Staff SSO' })).toBeNull();
    configureI18n({ locale: 'en', messages: {} });
  });

  test('announces a sign-in error as an alert', () => {
    render(<LoginForm {...baseProps} error="Invalid credentials" />);
    expect(screen.getByRole('alert')).toHaveTextContent('Invalid credentials');
  });

  test('spaces the email, password and remember-me rows like the register form', () => {
    const { container } = render(<LoginForm {...baseProps} error={null} />);
    expect(container.querySelector('form')).toHaveClass('space-y-4');
    expect(container.querySelector('#remember')?.parentElement).toHaveClass('pt-1');
  });

  test('associates the remember-me checkbox with an explicit label id and accessible name', () => {
    configureI18n({
      locale: 'en',
      messages: { [keys.users.login.remember_me]: 'Keep me signed in for {days} days' },
    });
    render(<LoginForm {...baseProps} error={null} />);
    const checkbox = screen.getByRole('checkbox', { name: 'Keep me signed in for 30 days' });
    expect(checkbox).toHaveAttribute('id', 'remember');
    expect(checkbox).toHaveAttribute('aria-labelledby', 'remember-label');
    const label = document.getElementById('remember-label');
    expect(label).toHaveAttribute('for', 'remember');
    expect(label).toHaveClass('min-h-11');
    configureI18n({ locale: 'en', messages: {} });
  });

  test('renders no alert without an error', () => {
    render(<LoginForm {...baseProps} error={null} />);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test('marks OAuth provider links with data-native-link so SPA interception skips them', () => {
    configureI18n({
      locale: 'en',
      messages: { [keys.users.login.continue_with]: 'Continue with {name}' },
    });
    render(
      <LoginForm
        {...baseProps}
        error={null}
        oauthProviders={[
          { name: 'microsoft', display_name: 'IIASA' },
          { name: 'github', display_name: 'GitHub' },
        ]}
      />,
    );
    const msLink = screen.getByRole('link', { name: 'Continue with IIASA' }) as HTMLAnchorElement;
    const ghLink = screen.getByRole('link', { name: 'Continue with GitHub' }) as HTMLAnchorElement;
    expect(msLink).toHaveAttribute('href', '/api/users/auth/microsoft/login');
    expect(msLink).toHaveAttribute('data-native-link');
    expect(ghLink).toHaveAttribute('href', '/api/users/auth/github/login');
    expect(ghLink).toHaveAttribute('data-native-link');
    const currentUrl = new URL(window.location.href);
    expect(shouldInterceptNavigation(msLink, currentUrl)).toBe(false);
    expect(shouldInterceptNavigation(ghLink, currentUrl)).toBe(false);
    configureI18n({ locale: 'en', messages: {} });
  });
});
