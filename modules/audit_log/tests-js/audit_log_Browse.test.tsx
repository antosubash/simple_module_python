import { configureI18n, keys } from '@simple-module-py/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });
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

const props: ComponentProps<typeof Browse> = {
  items: [],
  total: 0,
  page: 1,
  page_size: 50,
  entity_types: [],
  tenant_ids: [],
  platform_tenant_value: '__platform__',
  export_url: '/api/audit_log/export',
  filters: {
    entity_type: null,
    action: null,
    tenant_id: null,
    user_id: null,
    target_user_id: null,
    correlation_id: null,
    from_date: null,
    to_date: null,
  },
};

describe('audit_log Browse', () => {
  it('shows the target chip and preserves it through Apply and export, then clears it', () => {
    render(
      <Browse
        {...props}
        target_user_label="target@example.com"
        filters={{ ...props.filters, target_user_id: 'target-1', user_id: 'actor-1' }}
      />,
    );
    expect(screen.getAllByText(/target@example\.com/)).toHaveLength(2);
    expect(screen.queryByText(/target-1/)).not.toBeInTheDocument();
    const exported = screen.getByRole('link', { name: keys.audit_log.browse.export_csv });
    expect(exported.getAttribute('href')).toContain('target_user_id=target-1');
    fireEvent.click(screen.getByRole('button', { name: keys.audit_log.filters.apply }));
    expect(router.visit).toHaveBeenLastCalledWith(
      '/admin/audit-log/?user_id=actor-1&target_user_id=target-1',
    );
    fireEvent.click(screen.getByRole('button', { name: keys.audit_log.filters.clear_target_user }));
    expect(router.visit).toHaveBeenLastCalledWith('/admin/audit-log/?user_id=actor-1');
  });

  it('mounts the filter form, empty state, and export link', () => {
    render(<Browse {...props} />);
    expect(screen.getByRole('heading', { name: keys.audit_log.browse.title })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: keys.audit_log.filters.apply })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: keys.audit_log.browse.export_csv })).toHaveAttribute(
      'download',
    );
    expect(screen.getByRole('button', { name: keys.ui.pagination.next })).toBeDisabled();
  });

  it('mounts a populated entry with its resolved actor and resource', () => {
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
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(
      screen.getByRole('columnheader', { name: keys.audit_log.table.tenant }),
    ).toBeInTheDocument();
  });

  it('exposes accessible labels on select filter triggers', () => {
    render(<Browse {...props} />);
    expect(
      screen.getByRole('combobox', { name: keys.audit_log.filters.entity_type_label }),
    ).toHaveAttribute('id', 'audit-entity-type');
    expect(
      screen.getByRole('combobox', { name: keys.audit_log.filters.action_label }),
    ).toHaveAttribute('id', 'audit-action');
    expect(
      screen.getByRole('combobox', { name: keys.audit_log.filters.tenant_label }),
    ).toHaveAttribute('id', 'audit-tenant');
  });

  it('hides the tenant filter and tenant column when multi_tenant is false', () => {
    render(
      <Browse
        {...props}
        multi_tenant={false}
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
    expect(
      screen.queryByRole('combobox', { name: keys.audit_log.filters.tenant_label }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('columnheader', { name: keys.audit_log.table.tenant }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText('acme')).not.toBeInTheDocument();
  });
});
