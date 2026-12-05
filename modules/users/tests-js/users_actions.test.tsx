import { configureI18n, keys } from '@simple-module-py/i18n';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const visit = vi.hoisted(() => vi.fn());
const reload = vi.hoisted(() => vi.fn());
vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { visit, reload },
  usePage: () => ({ props: {} }),
}));
vi.mock('sonner', () => ({ Toaster: () => null, toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import ForgotPassword from '../users/pages/ForgotPassword';
import AddPeople from '../users/pages/Users/AddPeople';
import { json, sent, stubFetch } from './users_fixtures';

configureI18n({ locale: 'en', messages: {} });

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('users ForgotPassword', () => {
  it('posts the address as JSON and shows the confirmation', async () => {
    const mock = stubFetch(() => json(202, null));
    render(<ForgotPassword reset_link_lifetime_minutes={30} mailer_delivers />);
    fireEvent.change(document.getElementById('email') as HTMLElement, {
      target: { value: 'a@example.com' },
    });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    await waitFor(() => expect(document.getElementById('email')).toBeNull());
    const call = await sent(mock);
    expect(call.path).toBe('/api/users/auth/forgot-password');
    expect(JSON.parse(call.text)).toEqual({ email: 'a@example.com' });
  });
});

describe('users AddPeople', () => {
  const props = { roles: [], mailer_delivers: true, mailer_name: 'smtp', invite_expiry_days: 7 };

  function create() {
    window.history.pushState({}, '', '/admin/users/add?mode=create');
    render(<AddPeople {...props} />);
    fireEvent.change(document.querySelector('input[type="email"]') as HTMLElement, {
      target: { value: 'new@example.com' },
    });
    fireEvent.change(document.querySelector('input[type="password"]') as HTMLElement, {
      target: { value: 'Str0ng-Passphrase' },
    });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
  }

  it('creates a user with the documented body and returns to the list', async () => {
    const mock = stubFetch(() => json(201, {}));
    create();
    await waitFor(() => expect(visit).toHaveBeenCalledWith('/admin/users/'));
    const call = await sent(mock);
    expect(call.path).toBe('/api/users/admin');
    expect(JSON.parse(call.text)).toEqual({
      email: 'new@example.com',
      password: 'Str0ng-Passphrase',
      full_name: null,
      role_names: [],
    });
    expect(toast.success).toHaveBeenCalled();
  });

  it('shows the server detail when creation is refused', async () => {
    stubFetch(() => json(400, { detail: 'REGISTER_USER_ALREADY_EXISTS' }));
    create();
    expect(await screen.findByText('REGISTER_USER_ALREADY_EXISTS')).toBeInTheDocument();
    expect(visit).not.toHaveBeenCalled();
  });

  it('asks to try again when the request never reaches the server', async () => {
    stubFetch(() => {
      throw new TypeError('offline');
    });
    create();
    expect(await screen.findByText(keys.users.common.error_try_again)).toBeInTheDocument();
  });

  it('shows a 422 field message on its input instead of the generic line (#1383)', async () => {
    const reason = 'The domain name example.test is a special-use or reserved name.';
    stubFetch(() =>
      json(422, { detail: [{ loc: ['body', 'email'], msg: reason, type: 'value_error' }] }),
    );
    create();
    const email = document.querySelector('input[type="email"]') as HTMLElement;
    expect(await screen.findByText(reason)).toBeInTheDocument();
    expect(email).toHaveAttribute('aria-invalid', 'true');
    expect(email).toHaveAccessibleDescription(reason);
    expect(screen.queryByText(keys.users.add_people.error_create_failed)).toBeNull();
    fireEvent.change(email, { target: { value: 'new@example.org' } });
    expect(screen.queryByText(reason)).toBeNull();
    expect(email).toHaveAttribute('aria-invalid', 'false');
  });

  it('ignores a delayed 422 after switching away from and back to create mode', async () => {
    let resolveResponse: ((response: Response) => void) | undefined;
    const mock = stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          resolveResponse = resolve;
        }),
    );
    create();
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('radio', { name: keys.users.add_people.mode_invite }));
    fireEvent.click(screen.getByRole('radio', { name: keys.users.add_people.mode_create }));
    await act(async () => {
      resolveResponse?.(
        json(422, {
          detail: [{ loc: ['body', 'email'], msg: 'Invalid email', type: 'value_error' }],
        }),
      );
    });
    expect(document.getElementById('email')).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryAllByRole('alert')).toHaveLength(0);
    expect(screen.queryByText(keys.users.add_people.error_create_failed)).toBeNull();
  });

  it('keeps a form error alongside field errors for a mixed 422', async () => {
    stubFetch(() =>
      json(422, {
        detail: [
          { loc: ['body', 'email'], msg: 'Invalid email', type: 'value_error' },
          { loc: ['body', 'role_names', 0], msg: 'Invalid role', type: 'value_error' },
        ],
      }),
    );
    create();
    expect(await screen.findByText('Invalid email')).toBeInTheDocument();
    expect(screen.getByText(keys.users.add_people.error_create_failed)).toBeInTheDocument();
    fireEvent.change(document.getElementById('email') as HTMLElement, {
      target: { value: 'fixed@example.org' },
    });
    expect(screen.queryByText('Invalid email')).toBeNull();
    expect(screen.getByText(keys.users.add_people.error_create_failed)).toBeInTheDocument();
  });

  it('clears field errors when a subsequent create succeeds', async () => {
    const mock = stubFetch(() => json(201, {}));
    mock.mockResolvedValueOnce(
      json(422, {
        detail: [{ loc: ['body', 'email'], msg: 'Invalid email', type: 'value_error' }],
      }),
    );
    create();
    expect(await screen.findByText('Invalid email')).toBeInTheDocument();
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    await waitFor(() => expect(visit).toHaveBeenCalledWith('/admin/users/'));
    expect(screen.queryAllByRole('alert')).toHaveLength(0);
    expect(document.getElementById('email')).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByText(keys.users.add_people.error_create_failed)).toBeNull();
  });

  it('keeps the generic line for a 422 that names no form field', async () => {
    stubFetch(() =>
      json(422, {
        detail: [{ loc: ['body', 'role_names', 0], msg: 'bad role', type: 'value_error' }],
      }),
    );
    create();
    expect(await screen.findByText(keys.users.add_people.error_create_failed)).toBeInTheDocument();
  });

  it.each([
    ['email', 'fixed@example.org'],
    ['full_name', 'Fixed Name'],
    ['password', 'An0ther-Passphrase'],
  ])('ignores a delayed 422 for an edited %s, keeping other field errors', async (field, value) => {
    let resolveResponse: ((response: Response) => void) | undefined;
    const mock = stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          resolveResponse = resolve;
        }),
    );
    create();
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(1));
    const input = document.getElementById(field) as HTMLElement;
    fireEvent.change(input, { target: { value } });
    await act(async () => {
      resolveResponse?.(
        json(422, {
          detail: ['email', 'full_name', 'password'].map((name) => ({
            loc: ['body', name],
            msg: `Invalid ${name}`,
            type: 'value_error',
          })),
        }),
      );
    });
    expect(input).toHaveAttribute('aria-invalid', 'false');
    expect(input).not.toHaveAttribute('aria-describedby');
    expect(screen.queryByText(`Invalid ${field}`)).toBeNull();
    expect(screen.getAllByRole('alert')).toHaveLength(2);
    expect(screen.queryByText(keys.users.add_people.error_create_failed)).toBeNull();
  });

  it('does not replace a stale field error with a generic failure', async () => {
    let resolveResponse: ((response: Response) => void) | undefined;
    const mock = stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          resolveResponse = resolve;
        }),
    );
    create();
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(1));
    fireEvent.change(document.getElementById('email') as HTMLElement, {
      target: { value: 'fixed@example.org' },
    });
    await act(async () => {
      resolveResponse?.(
        json(422, {
          detail: [{ loc: ['body', 'email'], msg: 'Invalid email', type: 'value_error' }],
        }),
      );
    });
    expect(screen.queryAllByRole('alert')).toHaveLength(0);
    expect(screen.queryByText(keys.users.add_people.error_create_failed)).toBeNull();
  });
});
