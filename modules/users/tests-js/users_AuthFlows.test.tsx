import '@testing-library/jest-dom/vitest';
import { configureI18n, keys, updateI18n } from '@simple-module-py/i18n';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  router: { visit: vi.fn() },
  usePage: () => ({ props: { branding: { appName: 'Acme', logoUrl: null } } }),
}));

import Register from '../users/pages/Register';
import ResetPassword from '../users/pages/ResetPassword';
import VerifyEmail from '../users/pages/VerifyEmail';
import { json, sent, stubFetch } from './users_fixtures';

const r = keys.users.register;
const regMessages = {
  [r.bullet_close]: 'Registration may be closed',
  [r.bullet_verification]: 'Verify your email',
  [r.bullet_no_verification]: 'Sign in right away',
  [r.success_title]: 'Check your inbox',
  [r.success_ready_title]: 'Account created',
  [keys.users.common.error_try_again]: 'Please try again.',
  [keys.users.reset_password.error_failed]: 'The reset link may have expired.',
  [keys.users.reset_password.saved_title]: 'Password saved',
  [keys.users.reset_password.submit]: 'Save password',
  [keys.users.verify_email.expired_title]: 'Link expired',
  [keys.users.verify_email.already_title]: 'Already verified',
  [keys.users.verify_email.success_title]: 'Email verified',
  [keys.users.verify_email.incomplete_title]: 'Link incomplete',
};

configureI18n({ locale: 'en', messages: regMessages });

afterEach(() => {
  act(() => updateI18n({ locale: 'en', messages: regMessages }));
  vi.unstubAllGlobals();
});

describe('Register', () => {
  const submitRegister = () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(null, { status: 201 })),
    );
    fireEvent.change(document.getElementById('email') as HTMLElement, {
      target: { value: 'new@example.com' },
    });
    const [pw, confirm] = Array.from(document.querySelectorAll('input[type="password"]'));
    fireEvent.change(pw, { target: { value: 'Str0ng-Passphrase' } });
    fireEvent.change(confirm, { target: { value: 'Str0ng-Passphrase' } });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
  };

  it('omits empty host notes and adapts aside & success state to require_verification', async () => {
    render(<Register require_verification />);
    expect(screen.getByText('Registration may be closed')).toBeInTheDocument();
    expect(screen.getByText('Verify your email')).toBeInTheDocument();
    submitRegister();
    await waitFor(() => expect(screen.getByText('Check your inbox')).toBeInTheDocument());

    cleanup();
    act(() => updateI18n({ locale: 'en', messages: { ...regMessages, [r.bullet_close]: '  ' } }));
    render(<Register require_verification={false} />);
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    expect(screen.getByText('Sign in right away')).toBeInTheDocument();
    submitRegister();
    await waitFor(() => expect(screen.getByText('Account created')).toBeInTheDocument());
  });
});

describe('ResetPassword', () => {
  const renderReset = () =>
    render(
      <ResetPassword
        token="same-token"
        email={null}
        expired={false}
        reset_link_lifetime_minutes={60}
      />,
    );
  const submitReset = (pw: string) => {
    for (const id of ['password', 'confirm']) {
      fireEvent.change(document.getElementById(id) as HTMLElement, { target: { value: pw } });
    }
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
  };

  it('shows password policy reasons and retries with the same token', async () => {
    const fetch = stubFetch(() =>
      json(400, { detail: { code: 'RESET_PASSWORD_INVALID_PASSWORD', reason: 'Too short' } }),
    );
    renderReset();
    submitReset('short');
    expect(await screen.findByText('Too short')).toBeInTheDocument();
    expect(screen.queryByText('The reset link may have expired.')).toBeNull();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save password' })).toBeEnabled(),
    );

    fetch.mockImplementation(async () => json(200, null));
    submitReset('CompliantPass1!');
    expect(await screen.findByRole('heading', { name: 'Password saved' })).toBeInTheDocument();
    expect(JSON.parse((await sent(fetch, 1)).text)).toEqual({
      token: 'same-token',
      password: 'CompliantPass1!',
    });
  });

  it('falls back safely on malformed/500 details, preserves bad-token, and separates network errors', async () => {
    for (const [status, detail] of [
      [400, { code: 'RESET_PASSWORD_INVALID_PASSWORD', reason: '   ' }],
      [500, { detail: { code: 'RESET_PASSWORD_INVALID_PASSWORD', reason: 'Do not display' } }],
    ] as const) {
      cleanup();
      stubFetch(() => json(status, { detail }));
      renderReset();
      submitReset('short');
      expect(await screen.findByText('The reset link may have expired.')).toBeInTheDocument();
      expect(screen.queryByText('Do not display')).toBeNull();
    }

    cleanup();
    stubFetch(() => json(400, { detail: 'RESET_PASSWORD_BAD_TOKEN' }));
    renderReset();
    submitReset('CompliantPass1!');
    expect(await screen.findByText('RESET_PASSWORD_BAD_TOKEN')).toBeInTheDocument();

    cleanup();
    stubFetch(() => Promise.reject(new TypeError('Offline')));
    renderReset();
    submitReset('CompliantPass1!');
    expect(await screen.findByText('Please try again.')).toBeInTheDocument();
  });
});

describe('VerifyEmail', () => {
  it('classifies HTTP/network errors separately from expired, already-verified, valid, and missing tokens', async () => {
    for (const resp of [
      () => json(500, { detail: 'Unexpected failure' }),
      () => json(400, { detail: 'Unexpected failure' }),
      () => Promise.reject(new TypeError('Offline')),
    ]) {
      cleanup();
      stubFetch(resp);
      render(<VerifyEmail token="t" email="user@example.com" verification_lifetime_days={3} />);
      expect(await screen.findByText('Please try again.')).toBeInTheDocument();
      expect(screen.queryByText('Link expired')).toBeNull();
    }

    for (const [status, detail, title] of [
      [400, 'VERIFY_USER_BAD_TOKEN', 'Link expired'],
      [400, 'VERIFY_USER_ALREADY_VERIFIED', 'Already verified'],
      [204, null, 'Email verified'],
    ] as const) {
      cleanup();
      stubFetch(() => (status === 204 ? new Response(null, { status }) : json(status, { detail })));
      render(<VerifyEmail token="t" email="user@example.com" verification_lifetime_days={3} />);
      expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument();
    }

    cleanup();
    const fetch = stubFetch(() => json(500, null));
    render(<VerifyEmail token="" email="user@example.com" verification_lifetime_days={3} />);
    expect(screen.getByRole('heading', { name: 'Link incomplete' })).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });
});
