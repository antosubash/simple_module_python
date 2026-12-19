import '@testing-library/jest-dom/vitest';
import type { PendingVisit } from '@inertiajs/core';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  before: undefined as undefined | ((event: { detail: { visit: PendingVisit } }) => boolean),
  navigate: undefined as undefined | ((event: { detail: { page: { url: string } } }) => void),
  reload: vi.fn(),
  replace: vi.fn(),
}));

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  router: {
    reload: mocks.reload,
    replace: mocks.replace,
    on: (name: 'before' | 'navigate', handler: never) => {
      mocks[name] = handler;
      return () => {
        mocks[name] = undefined;
      };
    },
  },
}));
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({ AdminLayout: () => null }));

import ModulesEdit from '../settings/pages/ModulesEdit';
import type { FieldMeta } from '../settings/ui/components/FieldInput';
import { FieldSource } from '../settings/ui/components/FieldSource';
import { ModuleForm, type ModuleView } from '../settings/ui/components/ModuleForm';
import { TestConnectionButton } from '../settings/ui/components/TestConnectionButton';

const field = (overrides: Partial<FieldMeta> & { name: string }): FieldMeta => ({
  type: 'string',
  value: '',
  default: '',
  description: '',
  is_secret: false,
  requires_restart: false,
  group: null,
  env_var: `SM_TEST_${overrides.name.toUpperCase()}`,
  env_set: false,
  env_readable: false,
  db_override: false,
  choices: null,
  ...overrides,
});
const moduleView = (pkg: string, fields?: FieldMeta[]): ModuleView => ({
  package: pkg,
  module_name: pkg,
  env_prefix: `SM_${pkg.toUpperCase()}_`,
  class_name: 'Settings',
  fields: fields ?? [field({ name: 'sender', value: `${pkg} original`, db_override: true })],
});
const modules = [moduleView('users'), moduleView('mail')];
const visit = (overrides: Partial<PendingVisit> = {}): PendingVisit =>
  ({
    url: new URL(window.location.href),
    method: 'get',
    only: ['modules'],
    preserveState: true,
    ...overrides,
  }) as PendingVisit;

configureI18n({
  locale: 'en',
  messages: {
    'settings.modules.search_placeholder': 'Search modules',
    'settings.modules.no_results': 'No matching modules',
    'settings.modules.source_default': 'Default',
    'settings.modules.source_db_ignored_for_env': 'Stored · environment wins',
    'settings.modules.secret_write_only': 'Write-only',
    'settings.modules.default_value': 'Default: {value}',
    'settings.modules_form.save': 'Save',
    'settings.modules_form.discard': 'Discard',
    'settings.modules_form.reset_to_default': 'Revert',
    'settings.modules_form.revert_field': 'Revert {field}',
    'settings.modules_form.discard_changes': 'Discard changes',
    'settings.modules_form.leave_warning': 'You have unsaved changes. Discard them?',
    'settings.form.cancel_button': 'Cancel',
    'mail.settings_form.title': 'Mail',
    'mail.settings_form.groups.smtp_account': 'SMTP account',
    'mail.settings_form.fields.smtp_host.label': 'SMTP server',
    'mail.settings_form.fields.smtp_host.help': 'Host name.',
    'mail.settings_form.fields.backend.choices.console': 'Console (log only)',
  },
});

beforeEach(() => {
  window.history.replaceState({}, '', '/admin/settings/');
  mocks.before = undefined;
  mocks.navigate = undefined;
  mocks.replace.mockImplementation(({ url }: { url: string }) =>
    window.history.replaceState({}, '', url),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  window.sessionStorage.clear();
});

describe('Editor navigation & dirty leave guards', () => {
  test('syncs URL module param on load, switch, back/forward, and unknown fallback preserving query/hash', () => {
    window.history.replaceState({}, '', '/admin/settings/?module=disabled&filter=active#fields');
    const { unmount } = render(
      <ModulesEdit modules={[...modules, { ...moduleView('disabled'), fields: [] }]} />,
    );
    expect(screen.getByLabelText('Sender')).toHaveValue('users original');
    expect(window.location.search).toBe('?module=users&filter=active');
    expect(window.location.hash).toBe('#fields');
    fireEvent.click(screen.getByRole('button', { name: /Mail/ }));
    expect(window.location.search).toBe('?module=mail&filter=active');
    unmount();

    render(<ModulesEdit modules={modules} />);
    act(() => mocks.navigate?.({ detail: { page: { url: '/admin/settings/?module=missing' } } }));
    expect(screen.getByLabelText('Sender')).toHaveValue('users original');
    expect(window.location.search).toBe('?module=users');
  });

  test('search keeps active module on no-match; discard dialog & phone picker guard unsaved edits', async () => {
    Element.prototype.scrollIntoView ??= () => {};
    Element.prototype.hasPointerCapture ??= () => false;
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    render(<ModulesEdit modules={modules} />);

    fireEvent.change(screen.getByLabelText('Sender'), { target: { value: 'draft' } });
    fireEvent.change(screen.getByPlaceholderText('Search modules'), { target: { value: '(' } });
    expect(screen.getByRole('button', { name: /Users/ })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('status')).toHaveTextContent('No matching modules');
    fireEvent.change(screen.getByPlaceholderText('Search modules'), { target: { value: '' } });

    const unload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);
    expect(mocks.before?.({ detail: { visit: visit({}) } })).toBe(true);
    expect(mocks.before?.({ detail: { visit: visit({ only: [] }) } })).toBe(false);
    expect(confirm).toHaveBeenCalledWith('You have unsaved changes. Discard them?');

    const mail = screen.getByRole('button', { name: /Mail/ });
    mail.focus();
    fireEvent.click(mail);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(mail).toHaveFocus());
    fireEvent.click(mail);
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
    expect(screen.getByLabelText('Sender')).toHaveValue('mail original');
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toHaveFocus());
  });

  test('blocks rapid duplicate saves and clears leave guard after retry succeeds', async () => {
    let resolve!: (response: Response) => void;
    const slowMock = vi.fn(
      () =>
        new Promise<Response>((done) => {
          resolve = done;
        }),
    );
    vi.stubGlobal('fetch', slowMock);
    render(<ModulesEdit modules={modules} />);
    const input = screen.getByLabelText('Sender');
    fireEvent.change(input, { target: { value: 'first' } });
    const save = screen.getByRole('button', { name: 'Save' });
    act(() => {
      for (let i = 0; i < 4; i++) save.click();
    });
    await waitFor(() => expect(slowMock).toHaveBeenCalledTimes(1));
    expect(save).toBeDisabled();
    await act(async () => resolve(new Response('{}', { status: 200 })));

    cleanup();
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockRejectedValueOnce(new TypeError('Offline'))
        .mockResolvedValueOnce(new Response('{}', { status: 200 })),
    );
    render(<ModulesEdit modules={modules} />);
    fireEvent.change(screen.getByLabelText('Sender'), { target: { value: 'draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByRole('alert')).toBeVisible());
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mocks.before).toBeUndefined());
  });
});

describe('ModuleForm revert, Translated editor & TestConnectionButton', () => {
  test('reverting one field preserves other drafts; failed revert focuses field without reload', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const { rerender } = render(
      <ModuleForm
        module={moduleView('users', [
          field({ name: 'smtp_host', value: 'override', db_override: true }),
          field({ name: 'sender', value: 'original' }),
        ])}
      />,
    );
    fireEvent.change(screen.getByLabelText('Sender'), { target: { value: 'draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Revert SMTP host' }));
    await waitFor(() => expect(mocks.reload).toHaveBeenCalled());
    rerender(
      <ModuleForm
        module={moduleView('users', [
          field({ name: 'smtp_host', value: 'default' }),
          field({ name: 'sender', value: 'original' }),
        ])}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(await (fetchMock.mock.calls[1][0] as Request).json()).toEqual({ sender: 'draft' });

    cleanup();
    mocks.reload.mockClear();
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: [{ loc: ['body', 'pw'], msg: 'Required' }] }), {
            status: 422,
          }),
      ),
    );
    render(
      <ModuleForm
        module={moduleView('users', [field({ name: 'pw', value: 'x', db_override: true })])}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Revert Pw' }));
    expect(await screen.findByText('Required')).toBeVisible();
    await waitFor(() => expect(screen.getByLabelText('Pw')).toHaveFocus());
    expect(mocks.reload).not.toHaveBeenCalled();
  });

  test('renders translated labels, choice defaults, Discard focus restore, and FieldSource badges', () => {
    render(
      <ModuleForm
        module={moduleView('mail', [
          field({
            name: 'smtp_host',
            value: 'saved.example',
            default: 'saved.example',
            group: 'SMTP account',
          }),
          field({
            name: 'backend',
            value: 'smtp',
            default: 'console',
            choices: ['console', 'smtp'],
          }),
        ])}
      />,
    );
    expect(screen.getByRole('heading', { level: 3, name: 'SMTP account' })).toBeVisible();
    expect(screen.getByLabelText('SMTP server')).toHaveAccessibleDescription('Host name.');
    expect(screen.getByText('Default: Console (log only)')).toBeVisible();
    fireEvent.change(screen.getByLabelText('SMTP server'), { target: { value: 'draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(screen.getByLabelText('SMTP server')).toHaveValue('saved.example');
    expect(screen.getByRole('heading', { level: 2, name: 'Mail' })).toHaveFocus();

    for (const [overrides, badge] of [
      [{}, 'Default'],
      [
        { env_set: true, env_source_var: 'SM_MAIL_SMTP_HOST', db_override: true },
        'Stored · environment wins',
      ],
      [{ is_secret: true }, 'Write-only'],
    ] as const) {
      cleanup();
      render(
        <FieldSource
          field={field({ name: 'smtp_host', ...overrides })}
          label="SMTP server"
          value=""
          modified={false}
          onReset={() => {}}
        />,
      );
      expect(screen.getByText(badge)).toBeVisible();
    }
    expect(screen.queryByRole('button', { name: /Revert/ })).not.toBeInTheDocument();
  });

  test('TestConnectionButton ignores stale pkg results and rejects invalid payloads', async () => {
    const click = () =>
      fireEvent.click(
        screen.getByRole('button', { name: keys.settings.modules.test_connection_generic }),
      );
    let finish!: (response: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            finish = resolve;
          }),
      ),
    );
    const { rerender } = render(<TestConnectionButton pkg="users" checks={['a.b', 'c.d']} />);
    click();
    rerender(<TestConnectionButton pkg="mail" checks={['a.b', 'c.d']} />);
    rerender(<TestConnectionButton pkg="users" checks={['a.b', 'c.d']} />);
    await act(async () =>
      finish(
        new Response(
          JSON.stringify({ checks: [{ name: 'a.b', status: 'healthy', detail: 'stale' }] }),
          { status: 200 },
        ),
      ),
    );
    expect(screen.queryByText('stale')).not.toBeInTheDocument();

    cleanup();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ checks: [] }), { status: 200 })),
    );
    render(<TestConnectionButton pkg="users" checks={['a.b', 'c.d']} />);
    click();
    expect(await screen.findByText(keys.settings.modules.test_failed)).toBeVisible();
    expect(
      JSON.parse(window.sessionStorage.getItem('sm.settings.last-test.users') ?? '{}').ok,
    ).toBe(false);
  });
});
