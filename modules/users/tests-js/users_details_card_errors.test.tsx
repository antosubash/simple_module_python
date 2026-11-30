import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { reload: vi.fn(), on: vi.fn(() => vi.fn()) },
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { DetailsCard } from '../users/pages/Users/components/DetailsCard';
import { useEditUserForm } from '../users/pages/Users/components/useEditUserForm';
import { json, stubFetch } from './users_fixtures';

configureI18n({
  locale: 'en',
  messages: {
    [keys.users.details_card.title]: 'Details',
    [keys.users.common.full_name]: 'Full name',
    [keys.users.common.email]: 'Email',
    [keys.users.common.roles]: 'Roles',
    [keys.users.edit.error_details]: 'Failed to update details',
    [keys.users.edit.error_partial]: 'Details saved, but roles failed:',
    [keys.users.common.error_occurred]: 'An error occurred',
  },
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const TEST_USER = {
  id: 'u1',
  email: 'alice@example.com',
  full_name: 'Alice',
  roles: [] as string[],
};

function DetailsHarness() {
  const form = useEditUserForm(TEST_USER);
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

describe('Admin DetailsCard 422 inline field errors (#1337)', () => {
  it('shows inline field errors for email and full_name on 422 and clears each on edit', async () => {
    stubFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'email'],
            msg: 'value is not a valid email address',
            type: 'value_error',
          },
          {
            loc: ['body', 'full_name'],
            msg: 'String should have at most 200 characters',
            type: 'string_too_long',
          },
        ],
      }),
    );

    render(<DetailsHarness />);
    const nameInput = screen.getByLabelText('Full name');
    const emailInput = screen.getByLabelText('Email');

    expect(nameInput).toHaveAttribute('maxlength', '200');

    fireEvent.change(emailInput, { target: { value: 'user@' } });
    fireEvent.change(nameInput, { target: { value: 'a'.repeat(201) } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    const alerts = await screen.findAllByRole('alert');
    expect(alerts.map((el) => el.textContent)).toEqual([
      'String should have at most 200 characters',
      'value is not a valid email address',
    ]);
    expect(nameInput).toHaveAttribute('aria-invalid', 'true');
    expect(emailInput).toHaveAttribute('aria-invalid', 'true');
    expect(screen.queryByText('Failed to update details')).not.toBeInTheDocument();

    fireEvent.change(emailInput, { target: { value: 'bob@example.com' } });
    expect(emailInput).toHaveAttribute('aria-invalid', 'false');
    expect(nameInput).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(nameInput, { target: { value: 'Bob' } });
    expect(nameInput).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryAllByRole('alert')).toHaveLength(0);
  });

  it('sends blank full_name string rather than null so server 422 surfaces inline', async () => {
    const fetchMock = stubFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'full_name'],
            msg: 'String should have at least 1 character',
            type: 'string_too_short',
          },
        ],
      }),
    );

    render(<DetailsHarness />);
    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('String should have at least 1 character');
    const req = fetchMock.mock.calls[0]?.[0] as Request;
    expect(await req.clone().json()).toEqual({ full_name: '' });
  });

  it('ignores stale 422 field errors if the field changed while save was in flight', async () => {
    let resolveResp: ((res: Response) => void) | undefined;
    const fetchMock = stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          resolveResp = resolve;
        }),
    );

    render(<DetailsHarness />);
    const emailInput = screen.getByLabelText('Email');

    fireEvent.change(emailInput, { target: { value: 'bad@' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(emailInput).toBeDisabled();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    // Simulate a programmatic/in-flight value change before the 422 settles.
    fireEvent.change(emailInput, { target: { value: 'fixed@example.com' } });

    await act(async () => {
      resolveResp?.(
        json(422, {
          detail: [
            {
              loc: ['body', 'email'],
              msg: 'value is not a valid email address',
              type: 'value_error',
            },
          ],
        }),
      );
    });

    await waitFor(() => expect(emailInput).not.toBeDisabled());
    expect(emailInput).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryAllByRole('alert')).toHaveLength(0);
  });

  it('reconciles form and baseline with server-trimmed full_name when roles PUT fails', async () => {
    const fetchMock = stubFetch((req) =>
      req.method === 'PATCH'
        ? json(200, { id: 'u1', email: 'alice@example.com', full_name: 'Trimmed Alice' })
        : json(403, { detail: 'Forbidden' }),
    );

    render(<DetailsHarness />);
    const nameInput = screen.getByLabelText('Full name');
    fireEvent.change(nameInput, { target: { value: '  Trimmed Alice  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Editor' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(nameInput).toHaveValue('Trimmed Alice'));
    expect(await screen.findByText(/Details saved, but roles failed:/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.map((c) => (c[0] as Request).method)).toEqual(['PATCH', 'PUT']);

    // Retrying now sends only the roles PUT because details baseline is already reconciled.
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect((fetchMock.mock.calls[2]?.[0] as Request | undefined)?.method).toBe('PUT');
  });
});
