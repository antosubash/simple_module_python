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
    'permissions.browse.title': 'Permissions',
    'permissions.browse.roles_heading': 'Roles',
    'permissions.browse.users_heading': 'Users',
    'permissions.browse.edit_link': 'Edit',
    'permissions.browse.external_roles': 'Roles are managed by your identity provider.',
    'permissions.edit.title': 'Edit role: {role}',
    'permissions.edit.head_title': 'Edit Role',
    'permissions.edit.empty': 'No permissions have been registered by any installed module.',
    'permissions.edit.no_matches': 'No permissions match this filter.',
    'permissions.edit.submit_button': 'Save role',
    'permissions.edit.reset_button': 'Reset',
    'permissions.edit.cancel_link': 'Cancel',
    'permissions.edit.filter_placeholder': 'Filter modules or permissions…',
    'permissions.edit.granted_only': 'Granted only',
    'permissions.edit.granted_summary': '{granted} of {total} granted',
    'permissions.edit.toggle_group_label': 'Toggle every {group} permission',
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
    usePage: () => ({ url: '/admin/permissions/roles/r1/edit', props: {} }),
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

import Browse from '../permissions/pages/Browse';
import RoleEdit from '../permissions/pages/RoleEdit';

const GROUPS = [
  { name: 'Users', permissions: ['users.delete', 'users.invite', 'users.read', 'users.write'] },
  { name: 'Files', permissions: ['file_storage.delete', 'file_storage.upload'] },
  { name: 'Settings', permissions: ['settings.manage', 'settings.read'] },
];

function renderRoleEdit() {
  return render(
    <RoleEdit
      role={{ id: 'r1', name: 'editor', description: 'Content editor' }}
      assigned={['users.read', 'users.write', 'file_storage.upload']}
      groups={GROUPS}
    />,
  );
}

const keyRow = (permissionKey: string) =>
  screen.getByText(permissionKey, { selector: 'code' }).closest('label') as HTMLElement;

describe('permissions Browse and RoleEdit', () => {
  test('Browse links external roles to mappings without local assignment controls', () => {
    render(
      <Browse
        roles={[
          { id: 'role-id', name: 'editor', label: 'Content editor', description: null, count: 2 },
        ]}
        users={[{ id: 'user-id', email: 'idp@test', full_name: null, count: 1 }]}
        query=""
        roles_editable={false}
      />,
    );
    expect(screen.getByText('Content editor')).toBeVisible();
    expect(screen.getByText('Roles are managed by your identity provider.')).toBeVisible();
    expect(
      screen.getAllByRole('link', { name: 'Edit' }).map((l) => l.getAttribute('href')),
    ).toEqual(['/admin/permissions/roles/role-id/edit', '/admin/permissions/users/user-id/edit']);
    expect(
      screen.queryByRole('link', { name: /assign|create|users admin/i }),
    ).not.toBeInTheDocument();
  });

  test('RoleEdit renders source labels literally, caps length, and keeps keys visible', () => {
    const spoof = 'x'.repeat(200);
    render(
      <RoleEdit
        role={{ id: 'r1', name: 'editor', description: null }}
        assigned={[]}
        groups={[
          {
            name: 'records',
            permissions: ['records.admin.delete', 'records.faq.edit'],
            labels: {
              'records.admin.delete': '<b>View faq</b> records.faq.edit',
              'records.faq.edit': spoof,
            },
          },
        ]}
      />,
    );
    expect(screen.getByText('records.admin.delete', { selector: 'code' })).toBeVisible();
    expect(screen.getByText('<b>View faq</b> records.faq.edit')).toBeVisible();
    expect(screen.queryByText(spoof)).toBeNull();
    expect(screen.getByText(`${'x'.repeat(80)}…`)).toBeVisible();
  });

  test('RoleEdit filters by key/module, handles granted-only, and distinguishes empty vs no-match', () => {
    const { unmount } = renderRoleEdit();
    expect(screen.getByRole('heading', { name: 'Files file_storage' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Users' })).toBeVisible();

    const filter = screen.getByPlaceholderText('Filter modules or permissions…');
    fireEvent.change(filter, { target: { value: 'files' } });
    expect(screen.getByText('file_storage.upload', { selector: 'code' })).toBeVisible();
    expect(screen.queryByText('users.read', { selector: 'code' })).not.toBeInTheDocument();

    fireEvent.change(filter, { target: { value: 'nothing-matches' } });
    expect(screen.getByText('No permissions match this filter.')).toBeVisible();

    fireEvent.change(filter, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Granted only' }));
    expect(screen.getByText('users.read', { selector: 'code' })).toBeVisible();
    expect(screen.queryByText('Settings')).not.toBeInTheDocument();
    unmount();

    render(
      <RoleEdit role={{ id: 'r1', name: 'editor', description: null }} assigned={[]} groups={[]} />,
    );
    expect(
      screen.getByText('No permissions have been registered by any installed module.'),
    ).toBeVisible();
  });

  test('RoleEdit tri-state module checkbox, row switch, Save and Reset follow dirty state', () => {
    renderRoleEdit();
    expect(screen.getByRole('button', { name: 'Save role' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Reset' })).toBeDisabled();

    const partial = screen.getByRole('checkbox', { name: 'Toggle every Users permission' });
    expect(partial).toHaveAttribute('data-state', 'indeterminate');
    fireEvent.click(partial);
    expect(screen.getByRole('checkbox', { name: 'Toggle every Users permission' })).toHaveAttribute(
      'data-state',
      'checked',
    );
    expect(screen.getByRole('button', { name: 'Save role' })).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    expect(screen.getByRole('button', { name: 'Save role' })).toBeDisabled();

    const off = within(keyRow('users.delete')).getByRole('switch');
    expect(off).toHaveAttribute('data-state', 'unchecked');
    fireEvent.click(off);
    expect(within(keyRow('users.delete')).getByRole('switch')).toHaveAttribute(
      'data-state',
      'checked',
    );
  });
});
