import '@testing-library/jest-dom/vitest';
import type { VisitOptions } from '@inertiajs/core';
import { router } from '@inertiajs/react';
import { configureI18n } from '@simple-module-py/i18n';
import { setCsrfToken } from '@simple-module-py/ui/lib/csrf-token';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

vi.mock('@inertiajs/react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@inertiajs/react')>()),
  Head: () => null,
  usePage: () => ({ props: { auth: { permissions: [] } } }),
}));
vi.mock('@simple-module-py/ui/components/PageShell', () => ({
  PageShell: ({ children, actions }: { children: ReactNode; actions: ReactNode }) => (
    <main>
      {actions}
      {children}
    </main>
  ),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import en from '../users/locales/en.json';
import { LinkedSignInsCard } from '../users/pages/Users/components/LinkedSignInsCard';
import Edit from '../users/pages/Users/Edit';

const links = [
  {
    id: 'link-1',
    provider: 'Microsoft',
    username: 'jane@corp.com',
    subject: 'sub',
    last_sign_in_at: null,
  },
];
const editProps = {
  user: {
    id: 'user-1',
    email: 'jane@example.com',
    full_name: 'Jane',
    roles: [],
    is_active: true,
    is_verified: true,
    is_external: false,
    last_login_at: null,
    created_at: null,
    invited_at: null,
    invite_expires_at: null,
    state: 'active' as const,
  },
  roles: [],
  has_permissions_module: false,
  recent_activity: null,
  linked_sign_ins: links,
  has_duplicate_linked_sign_ins: false,
};
const partial = ['linked_sign_ins', 'has_duplicate_linked_sign_ins'];

const dispatchBefore = (path: string, method = 'get', options: VisitOptions = {}) =>
  document.dispatchEvent(
    new CustomEvent('inertia:before', {
      cancelable: true,
      detail: {
        visit: {
          url: new URL(path, window.location.href),
          method,
          prefetch: false,
          preserveState: false,
          only: [],
          ...options,
        },
      },
    }),
  );

beforeEach(() => {
  const messages: Record<string, string> = {};
  const flatten = (v: object, p = 'users') => {
    for (const [k, c] of Object.entries(v)) {
      if (typeof c === 'string') messages[`${p}.${k}`] = c;
      else flatten(c, `${p}.${k}`);
    }
  };
  flatten(en);
  configureI18n({ locale: 'en', messages });
  setCsrfToken('session-token');
  window.history.replaceState(null, '', '/admin/users/user-1');
  vi.spyOn(window, 'confirm').mockReturnValue(false);
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe('LinkedSignInsCard', () => {
  test('renders providers, duplicate alert, and last-link warning only when one link remains', () => {
    const { rerender } = render(
      <LinkedSignInsCard
        userId="user-1"
        hasDuplicates
        links={[
          { ...links[0], last_sign_in_at: new Date().toISOString() },
          { id: 'gh-1', provider: 'GitHub', username: null, subject: null, last_sign_in_at: null },
        ]}
      />,
    );
    expect(screen.getByText('Not signed in through it yet')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(/Multiple identities/);
    fireEvent.click(screen.getAllByRole('button', { name: 'Remove' })[1]);
    expect(within(screen.getByRole('alertdialog')).queryByText(/last linked sign-in/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    rerender(<LinkedSignInsCard userId="user-1" hasDuplicates={false} links={links} />);
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    expect(screen.getByRole('alertdialog')).toHaveTextContent(/last linked sign-in/);
  });

  test('confirms DELETE with CSRF, handles Escape focus return, and moves focus after removal', async () => {
    let capturedOpts:
      | { onStart: () => void; onSuccess: () => void; onFinish: () => void }
      | undefined;
    const remove = vi.spyOn(router, 'delete').mockImplementation((_u, opts) => {
      capturedOpts = opts as unknown as typeof capturedOpts; // cast-ok: Inertia VisitOptions mock captures callbacks
    });
    const rows = [links[0], { ...links[0], id: 'link-2' }, { ...links[0], id: 'link-3' }];
    const { rerender } = render(
      <LinkedSignInsCard userId="user-1" links={rows} hasDuplicates={false} />,
    );
    const firstBtn = screen.getAllByRole('button', { name: 'Remove' })[0];
    act(() => firstBtn.focus());
    fireEvent.click(firstBtn);
    fireEvent.keyDown(screen.getByRole('alertdialog'), { key: 'Escape' });
    await waitFor(() => expect(firstBtn).toHaveFocus());
    expect(remove).not.toHaveBeenCalled();

    fireEvent.click(screen.getAllByRole('button', { name: 'Remove' })[1]);
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Remove' }),
    );
    expect(remove).toHaveBeenCalledWith(
      '/admin/users/user-1/linked-sign-ins/link-2',
      expect.objectContaining({
        headers: expect.objectContaining({ 'X-CSRF-Token': 'session-token' }),
        only: partial,
      }),
    );
    act(() => capturedOpts?.onStart());
    rerender(
      <LinkedSignInsCard userId="user-1" links={[rows[0], rows[2]]} hasDuplicates={false} />,
    );
    act(() => {
      capturedOpts?.onSuccess();
      capturedOpts?.onFinish();
    });
    expect(toast.success).toHaveBeenCalledWith('Sign-in removed');
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Remove' })[1]).toHaveFocus());
  });

  test.each([
    [403, false],
    [404, true],
  ] as const)(
    'reports error on HTTP %s and reloads only when missing (%s)',
    async (status, shouldReload) => {
      let capturedOpts:
        | { onHttpException: (r: { status: number }) => void; onFinish: () => void }
        | undefined;
      vi.spyOn(router, 'delete').mockImplementation((_u, opts) => {
        capturedOpts = opts as unknown as typeof capturedOpts; // cast-ok: Inertia VisitOptions mock captures error callbacks
      });
      const reload = vi.spyOn(router, 'reload').mockImplementation(() => {});
      render(<LinkedSignInsCard userId="user-1" links={links} hasDuplicates={false} />);
      const opener = screen.getByRole('button', { name: 'Remove' });
      fireEvent.click(opener);
      fireEvent.click(
        within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Remove' }),
      );
      act(() => {
        capturedOpts?.onHttpException({ status });
        capturedOpts?.onFinish();
      });
      expect(toast.error).toHaveBeenCalledTimes(1);
      expect(toast.error).toHaveBeenCalledWith('Could not remove sign-in');
      if (shouldReload)
        expect(reload).toHaveBeenCalledWith(expect.objectContaining({ only: partial }));
      else expect(reload).not.toHaveBeenCalled();
      await waitFor(() => expect(opener).toHaveFocus());
    },
  );
});

describe('Users Edit navigation, activity & dirty guard', () => {
  test('activity card distinguishes actor vs target links and removing final link preserves dirty edits', async () => {
    const remove = vi.fn((url, options) => dispatchBefore(String(url), 'delete', options));
    vi.spyOn(router, 'delete').mockImplementation(remove);
    const { rerender } = render(<Edit {...editProps} recent_activity={[]} />);
    expect(screen.getByRole('link', { name: 'All activity by this user →' })).toHaveAttribute(
      'href',
      '/admin/audit-log/?user_id=user-1',
    );
    expect(screen.getByRole('link', { name: 'Changes to this account →' })).toHaveAttribute(
      'href',
      '/admin/audit-log/?target_user_id=user-1',
    );

    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Unsaved name' } });
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    fireEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Remove' }),
    );
    rerender(<Edit {...editProps} linked_sign_ins={[]} />);
    const opts = remove.mock.calls[0][1];
    await act(async () => {
      await opts.onSuccess();
      opts.onFinish();
    });
    expect(screen.getByLabelText('Full name')).toHaveValue('Unsaved name');
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Linked sign-ins' })).toHaveFocus(),
    );

    rerender(
      <Edit {...editProps} user={{ ...editProps.user, id: 'user-2' }} linked_sign_ins={[]} />,
    );
    expect(screen.queryByRole('heading', { name: 'Linked sign-ins' })).not.toBeInTheDocument();
  });

  test('the user key preserves partial-reload edits and resets them only after an allowed user visit', () => {
    const { rerender } = render(<Edit {...editProps} />);
    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Unsaved name' } });
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'unsaved@example.com' } });
    expect(
      dispatchBefore('/admin/users/user-1', 'get', { only: partial, preserveState: true }),
    ).toBe(true);
    rerender(<Edit {...editProps} linked_sign_ins={[]} />);
    expect(screen.getByLabelText('Full name')).toHaveValue('Unsaved name');
    expect(screen.getByLabelText('Email')).toHaveValue('unsaved@example.com');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();

    // Cancelled user switch preserves the draft.
    router.visit('/admin/users/user-2', { preserveState: true });
    expect(window.confirm).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText('Full name')).toHaveValue('Unsaved name');

    // Approved switch resets fields even when persisted values are identical, disabling Save and clearing the guard.
    vi.mocked(window.confirm).mockReturnValue(true);
    expect(dispatchBefore('/admin/users/user-2', 'get', { preserveState: true })).toBe(true);
    expect(window.confirm).toHaveBeenCalledTimes(2);
    rerender(<Edit {...editProps} user={{ ...editProps.user, id: 'user-2' }} />);
    expect(screen.getByLabelText('Full name')).toHaveValue('Jane');
    expect(screen.getByLabelText('Email')).toHaveValue('jane@example.com');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    vi.mocked(window.confirm).mockClear();
    expect(dispatchBefore('/admin/users/')).toBe(true);
    expect(window.confirm).not.toHaveBeenCalled();
  });

  test.each([
    {
      path: '/admin/users/user-1',
      method: 'get',
      only: partial,
      preserveState: true,
      allowed: true,
    },
    {
      path: 'https://other.example/admin/users/user-1',
      method: 'get',
      only: partial,
      preserveState: true,
      allowed: false,
    },
    {
      path: 'https://other.example/admin/users/user-1/linked-sign-ins/link-1',
      method: 'delete',
      only: partial,
      preserveState: true,
      allowed: false,
    },
    {
      path: '/admin/users/user-1?different=search',
      method: 'get',
      only: partial,
      preserveState: true,
      allowed: false,
    },
    {
      path: '/admin/users/user-1/linked-sign-ins/link-1',
      method: 'delete',
      only: partial,
      preserveState: true,
      allowed: true,
    },
    {
      path: '/admin/users/user-2/linked-sign-ins/link-1',
      method: 'delete',
      only: partial,
      preserveState: true,
      allowed: false,
    },
    {
      path: '/admin/users/user-2',
      method: 'get',
      only: partial,
      preserveState: true,
      allowed: false,
    },
    {
      path: '/admin/users/user-1',
      method: 'get',
      only: ['user'],
      preserveState: true,
      allowed: false,
    },
    {
      path: '/admin/users/user-1',
      method: 'get',
      only: [],
      preserveState: true,
      allowed: false,
    },
    {
      path: '/admin/users/user-1',
      method: 'get',
      only: partial,
      preserveState: false,
      allowed: false,
    },
    {
      path: '/admin/users/user-1/linked-sign-ins/link-1/other',
      method: 'delete',
      only: partial,
      preserveState: true,
      allowed: false,
    },
  ])(
    'dirty form guard: $method $path ($only, preserveState=$preserveState) -> $allowed',
    ({ path, method, only, preserveState, allowed }) => {
      render(<Edit {...editProps} />);
      fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Unsaved name' } });
      expect(dispatchBefore(path, method, { only, preserveState })).toBe(allowed);
      expect(window.confirm).toHaveBeenCalledTimes(allowed ? 0 : 1);
    },
  );
});
