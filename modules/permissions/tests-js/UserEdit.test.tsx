import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('ResizeObserver', ResizeObserverStub);

configureI18n({
  locale: 'en',
  messages: {
    'permissions.user_edit.title': 'Permissions — {email}',
    'permissions.user_edit.head_title': 'Edit User',
    'permissions.user_edit.subtitle':
      '{name} · effective permissions combine role grants and direct grants',
    'permissions.user_edit.subtitle_no_name':
      'Effective permissions combine role grants and direct grants',
    'permissions.user_edit.submit_button': 'Save grants',
    'permissions.user_edit.cancel_link': 'Cancel',
    'permissions.user_edit.roles_label': 'Roles',
    'permissions.user_edit.no_roles': 'No roles assigned',
    'permissions.user_edit.unknown_roles': 'Provider roles are unknown',
    'permissions.user_edit.direct_summary': 'Direct grants',
    'permissions.user_edit.effective_summary': 'Effective',
    'permissions.user_edit.legend_direct': 'direct grant',
    'permissions.user_edit.legend_role': 'from role',
    'permissions.user_edit.group_effective': '{granted} effective / {total}',
    'permissions.user_edit.direct_badge': 'direct',
    'permissions.user_edit.via_role': 'granted by {roles}',
    'permissions.user_edit.direct_toggle_label': 'Grant {key} directly to this user',
    'permissions.filters.modules_placeholder': 'Filter modules…',
    'permissions.user_edit.empty': 'No permissions have been registered by any installed module.',
    'permissions.user_edit.no_matches': 'No permissions match this filter.',
  },
});

const mocks = vi.hoisted(() => ({ put: vi.fn() }));
vi.mock('@inertiajs/react', async () => {
  const { useState } = await import('react');
  const sorted = (value: unknown) => JSON.stringify([...(value as string[])].sort());
  return {
    Head: () => null,
    Link: ({ href, children }: { href: string; children: React.ReactNode }) => (
      <a href={href}>{children}</a>
    ),
    router: { on: () => () => {} },
    usePage: () => ({ url: '/admin/permissions/users/u1/edit', props: {} }),
    useForm: (initial: { permissions: string[] }) => {
      const [data, setDataState] = useState(initial);
      return {
        data,
        setData: (key: string, value: string[]) =>
          setDataState((current) => ({ ...current, [key]: value })),
        put: mocks.put,
        processing: false,
        isDirty: sorted(data.permissions) !== sorted(initial.permissions),
        reset: () => setDataState(initial),
      };
    },
  };
});

import UserEdit, { type Props } from '../permissions/pages/UserEdit';
import { PermissionRow } from '../permissions/ui/components/PermissionRow';

const GROUPS = [
  { name: 'Users', permissions: ['users.delete', 'users.invite', 'users.read', 'users.write'] },
  { name: 'Settings', permissions: ['settings.manage', 'settings.read'] },
];

function renderPage(overrides: Partial<Props> = {}) {
  return render(
    <UserEdit
      user={{ id: 'u1', email: 'sam@example.com', full_name: 'Sam Okafor' }}
      roles={['editor']}
      direct={['users.invite', 'settings.manage']}
      inherited={['users.read', 'users.write', 'users.invite']}
      inherited_by={{
        'users.read': ['editor'],
        'users.write': ['editor', 'admin'],
        'users.invite': ['editor'],
      }}
      groups={GROUPS}
      {...overrides}
    />,
  );
}

const keyRow = (permissionKey: string) =>
  screen.getByText(permissionKey, { selector: 'code' }).closest('label') as HTMLElement;

describe('UserEdit and PermissionRow', () => {
  test('PermissionRow keeps the key beside a label and omits blank labels', () => {
    const { rerender } = render(
      <PermissionRow
        permissionKey="records.admin.delete"
        label="Harmless read access"
        direct={false}
        viaRoles={[]}
        onToggle={() => {}}
      />,
    );
    expect(screen.getByText('Harmless read access')).toBeVisible();
    expect(
      screen.getByRole('switch', { name: 'Grant records.admin.delete directly to this user' }),
    ).toBeVisible();

    rerender(
      <PermissionRow
        permissionKey="records.faq.edit"
        label="   "
        direct={false}
        viaRoles={[]}
        onToggle={() => {}}
      />,
    );
    expect(
      screen.getByText('records.faq.edit', { selector: 'code' }).parentElement?.children,
    ).toHaveLength(1);
  });

  test('UserEdit handles unknown provider roles and missing full name', () => {
    const { rerender } = renderPage({
      roles: [],
      roles_known: false,
      inherited: [],
      inherited_by: {},
    });
    expect(screen.getByText('Provider roles are unknown')).toBeVisible();
    expect(screen.queryByText('No roles assigned')).not.toBeInTheDocument();

    rerender(
      <UserEdit
        user={{ id: 'u1', email: 'sam@example.com', full_name: null }}
        roles={[]}
        direct={[]}
        inherited={[]}
        inherited_by={{}}
        groups={GROUPS}
      />,
    );
    expect(
      screen.getByText('Effective permissions combine role grants and direct grants'),
    ).toBeVisible();
  });

  test('UserEdit badges role/direct grants, preserves order, toggles direct grant, and filters', () => {
    renderPage();
    expect(within(keyRow('users.read')).getByText('granted by editor')).toBeVisible();
    expect(within(keyRow('users.write')).getByText('granted by editor, admin')).toBeVisible();
    expect(within(keyRow('users.invite')).getByText('direct')).toBeVisible();
    expect(within(keyRow('users.invite')).getByText('granted by editor')).toBeVisible();
    expect(screen.getByText('3 effective / 4')).toBeVisible();

    const rendered = screen
      .getAllByText(/^users\./, { selector: 'code' })
      .map((n) => n.textContent);
    expect(rendered).toEqual(['users.delete', 'users.invite', 'users.read', 'users.write']);

    fireEvent.click(
      screen.getByRole('switch', { name: 'Grant users.delete directly to this user' }),
    );
    expect(within(keyRow('users.delete')).getByText('direct')).toBeVisible();
    expect(screen.getByText('4 effective / 4')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Save grants' })).toBeEnabled();

    fireEvent.change(screen.getByPlaceholderText('Filter modules…'), {
      target: { value: 'nothing-matches' },
    });
    expect(screen.getByText('No permissions match this filter.')).toBeVisible();
  });
});
