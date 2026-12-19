import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ reload: vi.fn(), replace: vi.fn() }));
vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, ...rest }: { children?: unknown }) => <a {...rest}>{children as never}</a>,
  router: { reload: mocks.reload, replace: mocks.replace, on: () => () => {} },
}));
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({ AdminLayout: () => null }));

import ModulesEdit from '../settings/pages/ModulesEdit';
import type { FieldMeta } from '../settings/ui/components/FieldInput';
import { FormLevelError } from '../settings/ui/components/FormLevelError';
import { ModuleFieldRow } from '../settings/ui/components/ModuleFieldRow';
import { ModuleForm, type ModuleView } from '../settings/ui/components/ModuleForm';
import { type ScopeCounts, ScopeTabs } from '../settings/ui/components/ScopeTabs';

function field(overrides: Partial<FieldMeta> & { name: string }): FieldMeta {
  return {
    type: 'string',
    value: '',
    default: '',
    description: '',
    is_secret: false,
    requires_restart: false,
    group: null,
    env_var: `SM_USERS_${overrides.name.toUpperCase()}`,
    env_set: false,
    env_readable: false,
    db_override: false,
    choices: null,
    ...overrides,
  };
}

const moduleView = (fields: FieldMeta[]): ModuleView => ({
  module_name: 'Users',
  package: 'users',
  env_prefix: 'SM_USERS_',
  class_name: 'UsersSettings',
  fields,
});
const retentionDays = field({ name: 'retention_days', type: 'int', value: 14, default: 14 });

beforeEach(() => {
  configureI18n({
    locale: 'en',
    messages: {
      'settings.modules_form.saved_toast': 'Settings saved',
      'settings.modules_form.save': 'Save',
      'settings.modules_form.reset_to_default': 'Revert',
      'settings.modules_form.revert_field': 'Revert {field}',
      'settings.modules_form.set_new_value': 'Set new value',
      'settings.modules_form.requires_restart': 'Requires restart',
      'settings.modules.heading_suffix': 'settings',
      'settings.modules.source_db': 'overridden in DB',
      'settings.modules.secret_write_only': 'write-only · never returned',
      'settings.modules.unsaved_count_one': '{count} unsaved',
      'settings.modules.unsaved_count_other': '{count} unsaved',
      'settings.modules.test_connection': 'Test {name} connection',
      'settings.modules.test_connection_generic': 'Test connection',
      'settings.modules.title': 'Module Settings',
      'settings.modules.empty_title': 'No modules with settings',
      'settings.browse.scope_filter_label': 'Filter overrides by scope',
      'settings.browse.scope_all': 'All',
      'settings.scopes.system': 'system',
      'settings.scopes.tenant': 'tenant',
      'settings.scopes.user': 'user',
    },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  window.sessionStorage.clear();
});

describe('ModuleForm save, errors, revert, controls & restart hint', () => {
  test('saves via PUT, counts dirty fields, locks env_set fields, and routes nested/form 422s', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(
      <ModuleForm
        module={moduleView([
          retentionDays,
          field({ name: 'smtp_host', value: 'mail', env_set: true }),
        ])}
      />,
    );
    expect(screen.getByLabelText('SMTP host')).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Retention days'), { target: { value: '30' } });
    expect(screen.getByText('1 unsaved')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Settings saved'));
    const [req] = fetchMock.mock.calls[0] as [Request];
    expect(req.method).toBe('PUT');
    expect(await req.json()).toEqual({ retention_days: 30 });

    for (const loc of [['body', 'retention_days', 1], ['value']] as const) {
      cleanup();
      vi.stubGlobal(
        'fetch',
        vi.fn(
          async () =>
            new Response(JSON.stringify({ detail: [{ loc, msg: 'item rejected', type: 'x' }] }), {
              status: 422,
            }),
        ),
      );
      render(<ModuleForm module={moduleView([retentionDays])} />);
      fireEvent.change(screen.getByLabelText('Retention days'), { target: { value: '30' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('item rejected'));
    }
  });

  test('offers Revert for DB overrides (even equal to default), hides for env-only, and DELETEs on click', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(
      <ModuleForm
        module={moduleView([
          field({ name: 'smtp_host', value: 'localhost', default: 'localhost', db_override: true }),
          field({
            name: 'env_host',
            value: 'mail',
            default: 'localhost',
            env_set: true,
            env_readable: true,
          }),
        ])}
      />,
    );
    expect(screen.queryByRole('button', { name: 'Revert Env host' })).not.toBeInTheDocument();
    expect(screen.getByText('overridden in DB')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Revert SMTP host' }));
    await waitFor(() => expect(mocks.reload).toHaveBeenCalled());
    expect((fetchMock.mock.calls[0] as [Request])[0].method).toBe('DELETE');
  });

  test('renders switch/select/secret controls, test-connection button, and restart hint on edit', () => {
    render(
      <ModuleForm
        module={moduleView([
          field({ name: 'allow_signup', type: 'bool', value: true }),
          field({
            name: 'mailer',
            value: 'smtp',
            default: 'console',
            choices: ['console', 'smtp'],
          }),
          field({ name: 'smtp_password', value: '••••••••', is_secret: true }),
          field({ name: 'tenant_header', requires_restart: true }),
        ])}
        checks={['users.mailer']}
      />,
    );
    expect(screen.getByRole('switch')).toBeChecked();
    expect(screen.getByRole('combobox')).toHaveTextContent('smtp');
    expect(screen.getByLabelText('SMTP password')).toHaveAttribute('readonly');
    expect(screen.getByRole('button', { name: /Test Users connection/ })).toBeVisible();
    expect(screen.queryByText('Requires restart')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Tenant header'), { target: { value: 'X-Tenant' } });
    expect(screen.getByText('Requires restart')).toBeVisible();

    cleanup();
    render(<ModuleForm module={moduleView([retentionDays])} checks={['a', 'b']} />);
    expect(screen.getByRole('button', { name: /Test connection/ })).toBeVisible();
  });
});

describe('FormLevelError, bool description, ModulesEdit & ScopeTabs', () => {
  test('FormLevelError strips Value error prefix; bool ModuleFieldRow keeps description under label', () => {
    const { rerender, container } = render(
      <FormLevelError errors={{ general: 'Value error, bad scope' }} className="mt-2" />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent(/^bad scope$/);
    rerender(<FormLevelError errors={{ key: 'required' }} />);
    expect(container).toBeEmptyDOMElement();

    const warning = 'Turning this on lets managers reach internal addresses.';
    render(
      <ModuleFieldRow
        field={field({
          name: 'allow_internal',
          type: 'bool',
          value: true,
          db_override: true,
          description: warning,
        })}
        package="events"
        value={true}
        modified={false}
        onChange={() => {}}
        onReset={() => {}}
      />,
    );
    expect(screen.getAllByText(warning)).toHaveLength(1);
    expect(screen.getByText('Allow internal').parentElement).toContainElement(
      screen.getByText(warning),
    );
  });

  test('ModulesEdit keeps single h1, skips empty modules without manage_url; ScopeTabs reports tallies', () => {
    render(
      <ModulesEdit
        modules={[
          { package: 'alpha', module_name: 'Alpha', manage_url: null, fields: [] } as never,
          {
            package: 'beta',
            module_name: 'Beta',
            manage_url: null,
            fields: [{ name: 'x', db_override: false }],
          } as never,
          { package: 'branding', module_name: 'Branding', manage_url: '/x/', fields: [] } as never,
        ]}
      />,
    );
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.queryByText('alpha')).not.toBeInTheDocument();
    expect(screen.getAllByText('Branding').length).toBeGreaterThan(0);
    cleanup();

    const onChange = vi.fn();
    const counts: ScopeCounts = { all: 42, system: 28, tenant: 9, user: 5 };
    const { rerender } = render(<ScopeTabs value="tenant" counts={counts} onChange={onChange} />);
    expect(screen.getByRole('radiogroup', { name: 'Filter overrides by scope' })).toBeVisible();
    expect(screen.getByRole('radio', { name: /^tenant\s*9$/ })).toBeChecked();
    fireEvent.click(screen.getByRole('radio', { name: /^user\s*5$/ }));
    expect(onChange).toHaveBeenCalledWith('user');

    rerender(
      <ScopeTabs value="all" counts={{ all: 1, system: 1 } as ScopeCounts} onChange={onChange} />,
    );
    expect(screen.getByRole('radio', { name: /^user\s*0$/ })).toBeInTheDocument();
  });
});
