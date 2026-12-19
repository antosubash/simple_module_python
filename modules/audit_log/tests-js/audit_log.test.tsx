import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
  router: { visit: vi.fn() },
  usePage: () => ({ props: {} }),
}));

import { router } from '@inertiajs/react';
import Browse from '../audit_log/pages/Browse';
import { BrowseEmpty } from '../audit_log/ui/components/BrowseEmpty';
import { type Change, ChangesList } from '../audit_log/ui/components/ChangesList';

configureI18n({
  locale: 'en',
  messages: {
    'audit_log.browse.no_match_title': 'No entries match these filters',
    'audit_log.browse.clear_filters': 'Clear filters',
    'audit_log.filters.tenant_label': 'Tenant',
    'audit_log.filters.tenant_platform': 'Platform',
    'audit_log.changes.no_changes': 'no changes recorded',
    'audit_log.changes.fields_set_one': '{count} field set',
    'audit_log.changes.fields_set_other': '{count} fields set',
    'audit_log.changes.show_more': '+{count} more fields',
    'audit_log.changes.show_less': 'Show less',
  },
});

const NONE = {
  entity_type: null,
  action: null,
  tenant_id: null,
  user_id: null,
  target_user_id: null,
  correlation_id: null,
  from_date: null,
  to_date: null,
};

const props: ComponentProps<typeof Browse> = {
  items: [],
  total: 0,
  page: 1,
  page_size: 50,
  entity_types: [],
  tenant_ids: [],
  platform_tenant_value: '__platform__',
  export_url: '/api/audit_log/export',
  filters: NONE,
};

const FOUR: Change[] = [
  { field: 'value', old: '', new: 'mail.example.com' },
  { field: 'source', old: 'env', new: 'db' },
  { field: 'is_active', old: true, new: false },
  { field: 'disabled_at', old: null, new: '2026-08-19' },
];

describe('audit_log UI', () => {
  it('names the platform filter sentinel in BrowseEmpty and shows real tenant ids', () => {
    const { rerender } = render(
      <BrowseEmpty
        applied={{ ...NONE, tenant_id: '__platform__' }}
        entityTypes={[]}
        platformTenantValue="__platform__"
        onClear={() => {}}
      />,
    );
    expect(screen.getByText('Tenant: Platform')).toBeInTheDocument();
    expect(screen.queryByText(/__platform__/)).not.toBeInTheDocument();
    rerender(
      <BrowseEmpty
        applied={{ ...NONE, tenant_id: 'acme' }}
        entityTypes={[]}
        platformTenantValue="__platform__"
        onClear={() => {}}
      />,
    );
    expect(screen.getByText('Tenant: acme')).toBeInTheDocument();
  });

  it('ChangesList renders empty, created, distinct null/empty diffs, and expand/collapse', () => {
    const { rerender } = render(<ChangesList action="deleted" changes={[]} />);
    expect(screen.getByText('no changes recorded')).toBeInTheDocument();

    rerender(<ChangesList action="created" changes={FOUR} />);
    expect(screen.getByText('4 fields set')).toBeInTheDocument();

    rerender(<ChangesList action="updated" changes={[FOUR[3], FOUR[0]]} />);
    expect(screen.getByText(/^null → "2026-08-19"$/)).toBeInTheDocument();
    expect(screen.getByText(/^"" → "mail.example.com"$/)).toBeInTheDocument();

    rerender(<ChangesList action="updated" changes={FOUR.slice(0, 2)} />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();

    rerender(<ChangesList action="updated" changes={FOUR} />);
    expect(screen.queryByText('is_active')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '+2 more fields' }));
    expect(screen.getByText('is_active')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show less' })).toBeInTheDocument();
  });

  it('Browse preserves target chip across Apply/export and clears it', () => {
    render(
      <Browse
        {...props}
        target_user_label="target@example.com"
        filters={{ ...NONE, target_user_id: 'target-1', user_id: 'actor-1' }}
      />,
    );
    expect(screen.getAllByText(/target@example\.com/)).toHaveLength(2);
    expect(screen.queryByText(/target-1/)).not.toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: keys.audit_log.browse.export_csv }).getAttribute('href'),
    ).toContain('target_user_id=target-1');
    fireEvent.click(screen.getByRole('button', { name: keys.audit_log.filters.apply }));
    expect(router.visit).toHaveBeenLastCalledWith(
      '/admin/audit-log/?user_id=actor-1&target_user_id=target-1',
    );
    fireEvent.click(screen.getByRole('button', { name: keys.audit_log.filters.clear_target_user }));
    expect(router.visit).toHaveBeenLastCalledWith('/admin/audit-log/?user_id=actor-1');
  });

  it('Browse mounts populated entry, export link, and disabled pagination', () => {
    render(
      <Browse
        {...props}
        total={1}
        items={[
          {
            id: 'audit-1',
            entity_type: 'Note',
            entity_id: 'note-1',
            action: 'created',
            changes: [],
            user_id: 'user-1',
            actor: 'Alice',
            actor_url: null,
            entity: {
              display: 'Meeting notes',
              url: null,
              label: 'Note',
              table_name: 'notes_note',
            },
            correlation_id: null,
            tenant_id: 'acme',
            created_at: '2026-10-01T12:00:00Z',
          },
        ]}
      />,
    );
    expect(screen.getByText('Alice')).toBeInTheDocument();
    expect(screen.getByText('Meeting notes')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: keys.audit_log.browse.export_csv })).toHaveAttribute(
      'download',
    );
    expect(screen.getByRole('button', { name: keys.ui.pagination.next })).toBeDisabled();
  });
});
