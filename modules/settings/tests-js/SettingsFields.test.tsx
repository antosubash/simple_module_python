import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { ExtensionRegistry, ExtensionsProvider } from '@simple-module-py/ui/extensions';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({ router: { reload: vi.fn() } }));

import { FieldInput, type FieldMeta } from '../settings/ui/components/FieldInput';
import { ModuleFieldRow } from '../settings/ui/components/ModuleFieldRow';
import { ModuleForm, type ModuleView } from '../settings/ui/components/ModuleForm';
import { clientFieldError } from '../settings/ui/components/validation-errors';

configureI18n({
  locale: 'en',
  messages: {
    'settings.modules_form.save': 'Save',
    'settings.modules_form.saved_toast': 'Settings saved',
    'settings.modules_form.invalid_json': 'Not valid JSON',
    'settings.modules_form.not_set': 'Not set (default)',
    'settings.modules_form.set_new_value': 'Set new value',
    'settings.modules_form.show_secret': 'Show secret',
    'settings.modules_form.secret_not_set': 'Not set',
    'settings.modules.heading_suffix': 'settings',
    'settings.form.cancel_button': 'Cancel',
  },
});

afterEach(() => vi.unstubAllGlobals());

const baseField: FieldMeta = {
  name: 'setting',
  type: 'string',
  value: '',
  default: '',
  description: 'Help text.',
  is_secret: false,
  requires_restart: false,
  group: null,
  env_var: 'SM_TEST_SETTING',
};
const row = (overrides: Partial<FieldMeta> = {}, error?: string) => {
  const meta = { ...baseField, ...overrides };
  return (
    <ModuleFieldRow
      field={meta}
      package="test"
      value={meta.value}
      modified={false}
      error={error}
      onChange={() => {}}
      onReset={() => {}}
    />
  );
};

describe('Field errors, bounds & aria-describedby', () => {
  test('links/clears server error & JSON hint aria-describedby, focuses 422 field, and checks bounds', async () => {
    const meta = { type: 'json' as const, value: {} };
    const { rerender } = render(row(meta));
    const jsonControl = screen.getByLabelText('Setting');
    const desc = screen.getByText('Help text.');
    fireEvent.change(jsonControl, { target: { value: '{' } });
    const hint = screen.getByText('Not valid JSON');
    rerender(row(meta, 'Rejected'));
    const err = screen.getByRole('alert');
    expect(jsonControl).toHaveAttribute('aria-invalid', 'true');
    expect(jsonControl).toHaveAttribute('aria-describedby', `${desc.id} ${err.id} ${hint.id}`);
    fireEvent.change(jsonControl, { target: { value: '{}' } });
    expect(screen.queryByText('Not valid JSON')).not.toBeInTheDocument();
    rerender(row(meta));
    expect(jsonControl).not.toHaveAttribute('aria-invalid', 'true');
    expect(jsonControl).toHaveAttribute('aria-describedby', desc.id);

    cleanup();
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: [{ loc: ['setting'], msg: 'Bad' }] }), {
          status: 422,
        }),
      ),
    );
    render(
      <ModuleForm
        module={{
          package: 'test',
          module_name: 'Test',
          env_prefix: 'SM_TEST_',
          class_name: 'TestSettings',
          fields: [
            baseField,
            {
              ...baseField,
              name: 'pool',
              type: 'int',
              input_type: 'int',
              value: 2,
              default: 2,
              min: 1,
              max: 1000,
            },
          ],
        }}
      />,
    );
    const control = screen.getByLabelText('Setting');
    fireEvent.change(control, { target: { value: 'bad' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(control).toHaveFocus());

    fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '999999' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();

    const intMeta: FieldMeta = { ...baseField, type: 'int', input_type: 'int', min: 1, max: 10 };
    expect(clientFieldError(intMeta, 1)).toBeUndefined();
    expect(clientFieldError(intMeta, 0)).toBeDefined();
    expect(clientFieldError({ ...intMeta, nullable: true }, null)).toBeUndefined();
    expect(clientFieldError({ ...intMeta, is_secret: true }, '1234')).toBeUndefined();
  });
});

describe('Descriptions, custom FieldInput & JSON fields', () => {
  test('links stable description IDs, renders backticks as code, and masks custom secret fields', () => {
    const boolean = { ...baseField, type: 'bool' as const, value: false };
    const { rerender } = render(
      <>
        {row(boolean)}
        {row({ ...baseField, name: 'Other', description: 'Uses ``name`` and `fallback`.' })}
      </>,
    );
    const sw = screen.getByRole('switch', { name: 'Setting' });
    const descId = sw.getAttribute('aria-describedby');
    rerender(
      <>
        {row({ ...boolean, db_override: true })}
        {row({ ...baseField, name: 'Other', description: 'Uses ``name`` and `fallback`.' })}
      </>,
    );
    expect(sw).toHaveAttribute('aria-describedby', descId);
    const otherDesc = document.getElementById(
      screen.getByRole('textbox', { name: 'Other' }).getAttribute('aria-describedby') ?? '',
    );
    expect(
      Array.from(otherDesc?.querySelectorAll('code') ?? []).map((el) => el.textContent),
    ).toEqual(['name', 'fallback']);

    cleanup();
    const registry = new ExtensionRegistry();
    registry.registerFieldRenderer('date', ({ field, value, onChange, id, ...props }) => (
      <input
        {...props}
        id={id}
        type="date"
        value={String(value)}
        onChange={(e) => onChange(field.name, e.target.value)}
      />
    ));
    const onChange = vi.fn();
    const dateField: FieldMeta = { ...baseField, name: 'date', description: '', control: 'date' };
    const view = render(
      <ExtensionsProvider registry={registry}>
        <FieldInput field={dateField} value="2026-11-18" id="date-field" onChange={onChange} />
        <FieldInput field={{ ...dateField, control: 'unknown' }} value="orig" onChange={() => {}} />
        <FieldInput field={{ ...dateField, is_secret: true }} value="masked" onChange={() => {}} />
      </ExtensionsProvider>,
    );
    fireEvent.change(view.container.querySelector('#date-field') as HTMLInputElement, {
      target: { value: '2026-12-01' },
    });
    expect(onChange).toHaveBeenCalledWith('date', '2026-12-01');
    expect(screen.getByRole('textbox')).toHaveValue('orig');
    expect(view.container.querySelector('input[type="password"]')).toBeInTheDocument();
  });

  test('parses JSON dicts and handles nullable int/bool in ModuleForm', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(
      <ModuleForm
        module={{
          module_name: 'BG',
          package: 'background_tasks',
          env_prefix: 'SM_BG_',
          class_name: 'BGSettings',
          fields: [
            { ...baseField, type: 'json', name: 'routes', value: {}, input_type: 'json' },
            {
              ...baseField,
              type: 'json',
              name: 'concurrency',
              value: 4,
              input_type: 'int',
              nullable: true,
            },
            {
              ...baseField,
              type: 'json',
              name: 'reject_lost',
              value: null,
              input_type: 'bool',
              nullable: true,
            },
          ],
        }}
      />,
    );
    fireEvent.change(screen.getByLabelText('Routes'), { target: { value: '{"a": 1}' } });
    fireEvent.change(screen.getByLabelText('Concurrency'), { target: { value: '' } });
    expect(screen.getByRole('combobox')).toHaveTextContent('Not set (default)');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(await (fetchMock.mock.calls[0][0] as Request).json()).toEqual({
      routes: { a: 1 },
      concurrency: null,
    });
  });
});

describe('SecretInput mask echo & failure recovery', () => {
  const secretModule: ModuleView = {
    package: 'mail',
    module_name: 'Mail',
    env_prefix: 'SM_MAIL_',
    class_name: 'MailSettings',
    fields: [
      {
        ...baseField,
        name: 'password',
        value: '••••••••',
        is_secret: true,
        description: 'Mail password',
      },
    ],
  };

  test('leaves unset secrets unmasked and preserves mask echo after save, Cancel, and Discard', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 200 })));
    render(
      <ModuleForm
        module={{ ...secretModule, fields: [{ ...secretModule.fields[0], value: '' }] }}
      />,
    );
    expect(screen.getByLabelText('Password')).toHaveValue('');
    expect(screen.getByLabelText('Password')).toHaveAttribute('placeholder', 'Not set');

    fireEvent.click(screen.getByRole('button', { name: 'Set new value' }));
    expect(screen.getByLabelText('Password')).toHaveFocus();
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'first-secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByLabelText('Password')).toHaveAttribute('readonly'));

    const mask = (screen.getByLabelText('Password') as HTMLInputElement).value;
    expect(mask).toMatch(/^•+$/);
    expect(screen.queryByDisplayValue('first-secret')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Set new value' }));
    fireEvent.click(screen.getByRole('button', { name: 'Show secret' }));
    expect(screen.getByLabelText('Password')).toHaveAttribute('type', 'text');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('Password')).toHaveValue(mask);

    fireEvent.click(screen.getByRole('button', { name: 'Set new value' }));
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'draft' } });
    fireEvent.click(screen.getByRole('button', { name: /discard/i }));
    expect(screen.getByLabelText('Password')).toHaveValue(mask);
  });

  test('disables secret controls while saving, blocks empty drafts, and unlocks draft for retry on 422', async () => {
    let resolvePending!: (response: Response) => void;
    const saveMock = vi.fn<(req: Request) => Promise<Response>>(
      () =>
        new Promise<Response>((resolve) => {
          resolvePending = resolve;
        }),
    );
    vi.stubGlobal('fetch', saveMock);
    render(<ModuleForm module={secretModule} />);
    fireEvent.click(screen.getByRole('button', { name: 'Set new value' }));
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'new-secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(saveMock).toHaveBeenCalledTimes(1));
    const cancel = screen.getByRole('button', { name: 'Cancel' });
    expect(cancel).toBeDisabled();
    expect(screen.getByLabelText('Password')).toBeDisabled();
    act(() => cancel.click());
    await act(async () => resolvePending(new Response('{}', { status: 200 })));
    expect(screen.getByLabelText('Password')).toHaveAttribute('readonly');
    expect(screen.getByLabelText('Password')).toHaveValue('••••••••••');
    expect(screen.queryByDisplayValue('new-secret')).not.toBeInTheDocument();
    expect(await saveMock.mock.calls[0][0].json()).toEqual({
      password: 'new-secret',
    });

    // Entering replacement mode without typing cannot submit or clear the stored secret.
    fireEvent.click(screen.getByRole('button', { name: 'Set new value' }));
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    cleanup();

    const retryMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: [{ loc: ['password'], msg: 'Rejected' }] }), {
          status: 422,
        }),
      )
      .mockResolvedValueOnce(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', retryMock);
    render(<ModuleForm module={secretModule} />);
    fireEvent.click(screen.getByRole('button', { name: 'Set new value' }));
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'retry-pw' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByRole('alert')).toBeVisible());
    expect(screen.getByLabelText('Password')).toHaveValue('retry-pw');
    expect(screen.getByLabelText('Password')).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByLabelText('Password')).toHaveAttribute('readonly'));
  });
});
