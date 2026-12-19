import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

import { type AuditEntryRef, EntityCell } from '../audit_log/ui/components/EntryCells';

function entry(overrides: Partial<AuditEntryRef> = {}): AuditEntryRef {
  return {
    entity_type: 'RolePermission',
    entity_id: "('admin', 'settings.create')",
    user_id: null,
    actor: null,
    actor_url: null,
    entity: {
      url: null,
      label: 'Role permission',
      display: 'admin · settings.create',
      table_name: 'permissions_role_permission',
      composite_pk: true,
    },
    ...overrides,
  };
}

describe('EntityCell', () => {
  it('omits CopyableId and preserves title for a named composite primary key', () => {
    render(<EntityCell entry={entry()} />);

    const display = screen.getByText('admin · settings.create');
    expect(display).toBeInTheDocument();
    expect(display).toHaveAttribute('title', "('admin', 'settings.create')");
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByText(/\('admin'/)).not.toBeInTheDocument();
  });

  it('keeps CopyableId for an unnamed composite primary key', () => {
    render(
      <EntityCell
        entry={entry({
          entity: {
            url: null,
            label: 'Role permission',
            display: "('admin', 'settings.create')",
            table_name: 'permissions_role_permission',
            composite_pk: true,
          },
        })}
      />,
    );

    expect(screen.getByRole('button')).toBeInTheDocument();
  });

  it('keeps CopyableId beside a named single-key entity without a url', () => {
    render(
      <EntityCell
        entry={entry({
          entity_type: 'Note',
          entity_id: '12345678-1234-1234-1234-1234567890ab',
          entity: {
            url: null,
            label: 'Note',
            display: 'Meeting notes',
            table_name: 'notes_note',
          },
        })}
      />,
    );

    expect(screen.getByText('Meeting notes')).toBeInTheDocument();
    expect(screen.getByText('12345678…')).toBeInTheDocument();
    expect(screen.getByRole('button')).toBeInTheDocument();
  });

  it('keeps CopyableId for a parenthesized scalar primary key even with commas', () => {
    render(
      <EntityCell
        entry={entry({
          entity_type: 'Widget',
          entity_id: '(legacy, archived)',
          entity: {
            url: null,
            label: 'Widget',
            display: 'Legacy widget',
            table_name: 'widgets_widget',
            composite_pk: false,
          },
        })}
      />,
    );

    expect(screen.getByText('Legacy widget')).toBeInTheDocument();
    expect(screen.getByText('(legacy,…')).toBeInTheDocument();
    expect(screen.getByRole('button')).toBeInTheDocument();
  });
});
