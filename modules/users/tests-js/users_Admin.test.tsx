import '@testing-library/jest-dom/vitest';
import { configureI18n, keys, t } from '@simple-module-py/i18n';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, describe, expect, it, test, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  visit: vi.fn(),
  reload: vi.fn(),
  url: '/admin/users/user-1',
  props: { auth: { permissions: [] } } as Record<string, unknown>,
}));

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, ...rest }: ComponentProps<'a'>) => <a {...rest}>{children}</a>,
  router: { visit: mocks.visit, reload: mocks.reload, on: vi.fn(() => vi.fn()) },
  usePage: () => ({ url: mocks.url, props: mocks.props }),
}));
vi.mock('sonner', () => ({ Toaster: () => null, toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import { useUserRowActions } from '../users/admin/components/useUserRowActions';
import de from '../users/locales/de.json';
import en from '../users/locales/en.json';
import ForgotPassword from '../users/pages/ForgotPassword';
import AddPeople from '../users/pages/Users/AddPeople';
import { DetailsCard } from '../users/pages/Users/components/DetailsCard';
import { EmailChipInput } from '../users/pages/Users/components/EmailChipInput';
import { useEditUserForm } from '../users/pages/Users/components/useEditUserForm';
import { useUserActions } from '../users/pages/Users/components/useUserActions';
import Edit from '../users/pages/Users/Edit';
import Index from '../users/pages/Users/Index';
import { adminFailureMessage } from '../users/ui/utils/failureMessage';
import { json, sent, stubFetch } from './users_fixtures';

configureI18n({ locale: 'en', messages: {} });
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('ForgotPassword & AddPeople actions', () => {
  const submitCreate = () => {
    window.history.pushState({}, '', '/admin/users/add?mode=create');
    render(<AddPeople roles={[]} mailer_delivers mailer_name="smtp" invite_expiry_days={7} />);
    fireEvent.change(document.querySelector('input[type="email"]') as HTMLElement, {
      target: { value: 'new@example.com' },
    });
    fireEvent.change(document.querySelector('input[type="password"]') as HTMLElement, {
      target: { value: 'Str0ng-Passphrase' },
    });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
  };

  it('ForgotPassword posts email; AddPeople creates user and handles 422/400/network errors', async () => {
    const fpMock = stubFetch(() => json(202, null));
    render(<ForgotPassword reset_link_lifetime_minutes={30} mailer_delivers />);
    fireEvent.change(document.getElementById('email') as HTMLElement, {
      target: { value: 'a@example.com' },
    });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    await waitFor(() => expect(document.getElementById('email')).toBeNull());
    expect(JSON.parse((await sent(fpMock)).text)).toEqual({ email: 'a@example.com' });

    cleanup();
    const createMock = stubFetch(() => json(201, {}));
    submitCreate();
    await waitFor(() => expect(mocks.visit).toHaveBeenCalledWith('/admin/users/'));
    expect(JSON.parse((await sent(createMock)).text)).toEqual({
      email: 'new@example.com',
      password: 'Str0ng-Passphrase',
      full_name: null,
      role_names: [],
    });

    cleanup();
    stubFetch(() => {
      throw new TypeError('offline');
    });
    submitCreate();
    expect(await screen.findByText(keys.users.common.error_try_again)).toBeInTheDocument();

    cleanup();
    stubFetch(() =>
      json(422, {
        detail: [
          { loc: ['body', 'email'], msg: 'Invalid email', type: 'value_error' },
          { loc: ['body', 'role_names', 0], msg: 'Bad role', type: 'value_error' },
        ],
      }),
    );
    submitCreate();
    const email = document.querySelector('input[type="email"]') as HTMLElement;
    expect(await screen.findByText('Invalid email')).toBeInTheDocument();
    expect(screen.getByText(keys.users.add_people.error_create_failed)).toBeInTheDocument();
    fireEvent.change(email, { target: { value: 'fixed@example.org' } });
    expect(email).toHaveAttribute('aria-invalid', 'false');

    cleanup();
    stubFetch(() => json(400, { detail: 'Too numeric' }, { 'X-Error-Field': 'password' }));
    submitCreate();
    const pw = document.getElementById('password') as HTMLElement;
    expect(await screen.findByRole('alert')).toHaveTextContent('Too numeric');
    fireEvent.change(pw, { target: { value: 'An0ther-Passphrase' } });
    expect(pw).toHaveAttribute('aria-invalid', 'false');

    // Non-400 responses carrying X-Error-Field must not bind to the password field (#1390).
    cleanup();
    stubFetch(() =>
      json(
        409,
        { detail: 'A user with this email already exists.' },
        { 'X-Error-Field': 'password' },
      ),
    );
    submitCreate();
    expect(await screen.findByText('A user with this email already exists.')).toBeInTheDocument();
    expect(document.getElementById('password')).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryAllByRole('alert')).toHaveLength(0);

    // Delayed 422 / 400 responses must not overwrite fields edited while the save was in flight.
    for (const [field, value, response] of [
      [
        'email',
        'fixed@example.org',
        json(422, {
          detail: [{ loc: ['body', 'email'], msg: 'Invalid email', type: 'value_error' }],
        }),
      ],
      [
        'password',
        'An0ther-Passphrase',
        json(400, { detail: 'Password cannot be all numbers' }, { 'X-Error-Field': 'password' }),
      ],
    ] as const) {
      cleanup();
      let resolveResp!: (res: Response) => void;
      const pendingMock = stubFetch(
        () =>
          new Promise<Response>((resolve) => {
            resolveResp = resolve;
          }),
      );
      submitCreate();
      await waitFor(() => expect(pendingMock).toHaveBeenCalledTimes(1));
      const target = document.getElementById(field) as HTMLElement;
      fireEvent.change(target, { target: { value } });
      await act(async () => resolveResp(response));
      expect(target).toHaveValue(value);
      expect(target).toHaveAttribute('aria-invalid', 'false');
      expect(screen.queryAllByRole('alert')).toHaveLength(0);
      expect(screen.queryByText('Password cannot be all numbers')).toBeNull();
      expect(screen.queryByText('Invalid email')).toBeNull();
      expect(screen.queryByText(keys.users.add_people.error_create_failed)).toBeNull();
    }
  });
});

describe('Admin error translation & DetailsCard 422s', () => {
  const editUser = { id: 'target', email: 'a@example.com', full_name: null, roles: [] as string[] };
  const detailsUser = {
    id: 'u1',
    email: 'alice@example.com',
    full_name: 'Alice',
    roles: [] as string[],
  };

  it('translates known admin refusals and fallbacks in en and de', async () => {
    const walk = (v: object, p = 'users', out: Record<string, string> = {}) => {
      for (const [k, c] of Object.entries(v)) {
        if (typeof c === 'string') out[`${p}.${k}`] = c;
        else walk(c, `${p}.${k}`, out);
      }
      return out;
    };
    configureI18n({ locale: 'de', messages: walk(de) });

    stubFetch(() => json(403, { detail: 'You cannot manage a more privileged account.' }));
    const { result: actions } = renderHook(() => ({
      row: useUserRowActions(),
      edit: useUserActions('target', true, false, null),
    }));
    await act(async () => actions.current.edit.disable());
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(de.admin_errors.more_privileged));

    stubFetch((req) =>
      req.method === 'PATCH'
        ? json(200, {})
        : json(403, { detail: 'You cannot assign roles you do not hold.' }),
    );
    const { result: form } = renderHook(() => useEditUserForm(editUser));
    act(() => {
      form.current.toggleRole('Admin');
      form.current.setFullName('New name');
    });
    await act(async () => form.current.save());
    expect(form.current.error).toBe(`${de.edit.error_partial} ${de.admin_errors.roles_not_held}`);

    stubFetch(() => json(400, { detail: 'internal' }));
    await act(async () => actions.current.row.setActive('target', false));
    expect(toast.error).toHaveBeenCalledWith(de.user_row.toast_status_failed);

    for (const [locale, catalog] of [
      ['en', en],
      ['de', de],
    ] as const) {
      configureI18n({ locale, messages: walk(catalog) });
      for (const [key, detail] of Object.entries(en.admin_errors)) {
        expect(adminFailureMessage({ status: 400, detail }, 'fallback', 'network', t)).toBe(
          catalog.admin_errors[key as keyof typeof en.admin_errors],
        );
      }
    }
  });

  function DetailsHarness() {
    const form = useEditUserForm(detailsUser);
    return (
      <div>
        <DetailsCard
          email={form.form.email}
          fullName={form.form.fullName}
          onEmailChange={form.setEmail}
          onFullNameChange={form.setFullName}
          roles={[{ id: 'r1', name: 'Editor' }]}
          selectedRoles={form.form.roles}
          onToggleRole={form.toggleRole}
          userId="u1"
          hasPermissionsModule={false}
          disabled={form.saving}
          error={form.error}
          fieldErrors={form.fieldErrors}
        />
        <button type="button" onClick={form.save}>
          Save
        </button>
      </div>
    );
  }

  it('DetailsCard renders 422 field errors, clears on edit, and reconciles trimmed baseline', async () => {
    configureI18n({
      locale: 'en',
      messages: {
        [keys.users.common.full_name]: 'Full name',
        [keys.users.common.email]: 'Email',
        [keys.users.edit.error_partial]: 'Details saved, but roles failed:',
      },
    });
    const fetchMock = stubFetch(() =>
      json(422, {
        detail: [
          { loc: ['body', 'email'], msg: 'bad email', type: 'value_error' },
          { loc: ['body', 'full_name'], msg: 'too long', type: 'string_too_long' },
        ],
      }),
    );
    render(<DetailsHarness />);
    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findAllByRole('alert')).toHaveLength(2);
    expect(await (fetchMock.mock.calls[0][0] as Request).clone().json()).toEqual({ full_name: '' });

    cleanup();
    const mixedMock = stubFetch((req) =>
      req.method === 'PATCH'
        ? json(200, { id: 'u1', email: 'alice@example.com', full_name: 'Trimmed Alice' })
        : json(403, { detail: 'Forbidden' }),
    );
    render(<DetailsHarness />);
    fireEvent.change(screen.getByLabelText('Full name'), {
      target: { value: '  Trimmed Alice  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Editor' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByLabelText('Full name')).toHaveValue('Trimmed Alice'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mixedMock).toHaveBeenCalledTimes(3));
    expect((mixedMock.mock.calls[2][0] as Request).method).toBe('PUT');

    cleanup();
    let resolveEdit!: (res: Response) => void;
    const staleMock = stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          resolveEdit = resolve;
        }),
    );
    render(<DetailsHarness />);
    const emailInput = screen.getByLabelText('Email');
    fireEvent.change(emailInput, { target: { value: 'bad@' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(emailInput).toBeDisabled();
    await waitFor(() => expect(staleMock).toHaveBeenCalledTimes(1));
    fireEvent.change(emailInput, { target: { value: 'fixed@example.com' } });
    await act(async () =>
      resolveEdit(
        json(422, {
          detail: [{ loc: ['body', 'email'], msg: 'invalid email', type: 'value_error' }],
        }),
      ),
    );
    await waitFor(() => expect(emailInput).not.toBeDisabled());
    expect(emailInput).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryAllByRole('alert')).toHaveLength(0);
  });
});

describe('EmailChipInput & admin a11y', () => {
  test('EmailChipInput commits/pastes/blurs and Edit/Index preserve heading hierarchy and search label', () => {
    configureI18n({
      locale: 'en',
      messages: {
        'users.invite_fields.remove_chip': 'Remove {email}',
        'users.invite_fields.counter_other': '{count} addresses · {invalid} invalid',
        'users.index.search_label': 'Search people',
      },
    });
    const onChange = vi.fn();
    const { rerender } = render(<EmailChipInput value={[]} onChange={onChange} />);
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: 'rob@example.com' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith(['rob@example.com']);
    fireEvent.paste(input, { clipboardData: { getData: () => 'a@example.com, b@example.com' } });
    expect(onChange).toHaveBeenLastCalledWith(['a@example.com', 'b@example.com']);
    fireEvent.change(input, { target: { value: 'late@example.com' } });
    fireEvent.blur(input);
    expect(onChange).toHaveBeenLastCalledWith(['late@example.com']);

    rerender(<EmailChipInput value={['rob@example.com', 'not-an-email']} onChange={onChange} />);
    expect(screen.getByText('not-an-email')).toHaveAttribute('data-valid', 'false');
    expect(screen.getByText('2 addresses · 1 invalid')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove rob@example.com' }));
    expect(onChange).toHaveBeenLastCalledWith(['not-an-email']);
    fireEvent.keyDown(input, { key: 'Backspace' });
    expect(onChange).toHaveBeenLastCalledWith(['rob@example.com']);

    cleanup();
    const user: ComponentProps<typeof Edit>['user'] = {
      id: 'user-1',
      email: 'alice@example.com',
      full_name: null,
      roles: [],
      is_active: true,
      is_verified: true,
      is_external: false,
      last_login_at: null,
      created_at: null,
      invited_at: null,
      invite_expires_at: null,
      state: 'active',
    };
    render(
      <>
        <Edit
          user={user}
          roles={[]}
          has_permissions_module
          recent_activity={[]}
          linked_sign_ins={[
            {
              id: 'l1',
              provider: 'Microsoft',
              username: null,
              subject: null,
              last_sign_in_at: null,
            },
          ]}
          has_duplicate_linked_sign_ins={false}
        />
        <Index
          users={[user]}
          roles={[]}
          query=""
          pagination={{ page: 1, per_page: 20, total: 1 }}
          aggregates={{ active: 1, unverified: 0, invited: 0 }}
          filters={{ status: 'all', role: '', verified: 'all', sort: 'email', order: 'asc' }}
        />
      </>,
    );
    expect(screen.getByRole('searchbox', { name: 'Search people' })).toBeInTheDocument();
    expect(
      screen
        .getAllByRole('heading')
        .slice(0, 6)
        .map((h) => h.tagName)
        .join(','),
    ).toBe('H1,H2,H2,H2,H2,H2');
  });
});
