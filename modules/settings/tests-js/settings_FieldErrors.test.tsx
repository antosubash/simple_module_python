import { configureI18n } from '@simple-module-py/i18n';
import { ExtensionRegistry, ExtensionsProvider } from '@simple-module-py/ui/extensions';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import type { FieldMeta } from '../settings/ui/components/FieldInput';
import { ModuleFieldRow } from '../settings/ui/components/ModuleFieldRow';
import { ModuleForm } from '../settings/ui/components/ModuleForm';
import { clientFieldError } from '../settings/ui/components/validation-errors';

vi.mock('@inertiajs/react', () => ({ router: { reload: vi.fn() } }));
configureI18n({ locale: 'en', messages: { 'settings.modules_form.invalid_json': 'Invalid JSON' } });
const field: FieldMeta = {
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
function row(overrides: Partial<FieldMeta> = {}, error?: string) {
  const meta = { ...field, ...overrides };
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
}

test.each<Partial<FieldMeta>>([
  {},
  { type: 'int', value: 1 },
  { type: 'bool', value: true },
  { type: 'bool', nullable: true },
  { choices: ['one'], value: 'one' },
  { type: 'json', value: {} },
  { is_secret: true },
  { control: 'custom' },
])('links and announces server errors for %j', (overrides) => {
  const registry = new ExtensionRegistry();
  registry.registerFieldRenderer('custom', ({ field, value, onChange, ...props }) => (
    <input
      {...props}
      value={String(value)}
      onChange={(event) => onChange(field.name, event.target.value)}
    />
  ));
  const { rerender } = render(
    <ExtensionsProvider registry={registry}>{row(overrides)}</ExtensionsProvider>,
  );
  rerender(
    <ExtensionsProvider registry={registry}>{row(overrides, 'Out of range')}</ExtensionsProvider>,
  );
  const control = screen.getByLabelText('Setting');
  const description = screen.getByText('Help text.');
  const error = screen.getByRole('alert');
  expect(error).toHaveTextContent('Out of range');
  expect(error.id).not.toBe('');
  expect(control).toHaveAttribute('aria-describedby', `${description.id} ${error.id}`);
  expect(control).toHaveAttribute('aria-invalid', 'true');
  rerender(
    <ExtensionsProvider registry={registry}>{row(overrides, 'Out of range')}</ExtensionsProvider>,
  );
  expect(screen.getByRole('alert')).toBe(error);
  rerender(<ExtensionsProvider registry={registry}>{row(overrides)}</ExtensionsProvider>);
  expect(control).not.toHaveAttribute('aria-invalid', 'true');
  expect(control).toHaveAttribute('aria-describedby', description.id);
});

test.each([false, true])(
  'only describes mounted feedback without a description (error=%s)',
  (hasError) => {
    render(row({ description: '' }, hasError ? 'Rejected' : undefined));
    const control = screen.getByLabelText('Setting');
    const ids = control.getAttribute('aria-describedby')?.split(' ') ?? [];
    expect(ids).toHaveLength(hasError ? 1 : 0);
    for (const id of ids) expect(document.getElementById(id)).toHaveTextContent('Rejected');
  },
);

test('appends the JSON hint after description and server error, and removes it when valid', () => {
  const meta = { type: 'json', value: {} };
  const { rerender } = render(row(meta));
  const control = screen.getByLabelText('Setting');
  fireEvent.change(control, { target: { value: '{' } });
  const hint = screen.getByText('Invalid JSON');
  expect(screen.getByRole('alert')).toBe(hint);
  rerender(row(meta, 'Rejected'));
  const description = screen.getByText('Help text.');
  const error = screen.getByText('Rejected');
  expect(hint.id).not.toBe('');
  expect(control).toHaveAttribute('aria-describedby', `${description.id} ${error.id} ${hint.id}`);
  expect(hint).toBeVisible();
  expect(screen.getAllByRole('alert')).toHaveLength(1);
  expect(screen.getByRole('alert')).toBe(error);
  fireEvent.change(control, { target: { value: '{}' } });
  expect(screen.queryByText('Invalid JSON')).not.toBeInTheDocument();
  expect(control).toHaveAttribute('aria-describedby', `${description.id} ${error.id}`);
  expect(control).toHaveAttribute('aria-invalid', 'true');
});

test('a rejected save focuses the first invalid field and editing clears its error', async () => {
  const detail = [{ loc: ['setting'], msg: 'Out of range' }];
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail }), { status: 422 })),
  );
  const fields = [{ ...field, name: 'first' }, field];
  render(
    <ModuleForm
      module={{
        package: 'test',
        module_name: 'Test',
        env_prefix: 'SM_TEST_',
        class_name: 'TestSettings',
        fields,
      }}
    />,
  );
  const control = screen.getByLabelText('Setting');
  fireEvent.change(control, { target: { value: 'bad' } });
  fireEvent.click(screen.getByRole('button', { name: /save/i }));
  await waitFor(() => expect(control).toHaveAttribute('aria-invalid', 'true'));
  // Focus moves in a passive effect after the error render commits, so wait
  // for it rather than asserting in the same tick (#1183).
  await waitFor(() => expect(control).toHaveFocus());
  fireEvent.change(control, { target: { value: 'better' } });
  expect(control).not.toHaveAttribute('aria-invalid', 'true');
  expect(screen.queryByText('Out of range')).not.toBeInTheDocument();
  vi.unstubAllGlobals();
});

test('validates numeric bounds client-side and disables Save until in range', () => {
  const fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
  const poolField: FieldMeta = {
    ...field,
    name: 'db_pool_size',
    type: 'int',
    input_type: 'int',
    value: 2,
    default: 2,
    min: 1,
    max: 1000,
  };
  render(
    <ModuleForm
      module={{
        package: 'test',
        module_name: 'Test',
        env_prefix: 'SM_TEST_',
        class_name: 'TestSettings',
        fields: [poolField],
      }}
    />,
  );
  const input = screen.getByRole('spinbutton');
  expect(input).toHaveAttribute('min', '1');
  expect(input).toHaveAttribute('max', '1000');

  fireEvent.change(input, { target: { value: '999999' } });
  expect(input).toHaveAttribute('aria-invalid', 'true');
  expect(screen.getByRole('alert')).toBeInTheDocument();
  const saveBtn = screen.getByRole('button', { name: /save/i });
  expect(saveBtn).toBeDisabled();
  fireEvent.click(saveBtn);
  expect(fetchMock).not.toHaveBeenCalled();

  fireEvent.change(input, { target: { value: '10' } });
  expect(input).not.toHaveAttribute('aria-invalid', 'true');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(saveBtn).toBeEnabled();
  vi.unstubAllGlobals();
});

test('clientFieldError checks min, max, exclusive bounds, integer and nullable', () => {
  const base: FieldMeta = { ...field, type: 'int', input_type: 'int', min: 1, max: 10 };
  expect(clientFieldError(base, 1)).toBeUndefined();
  expect(clientFieldError(base, 10)).toBeUndefined();
  expect(clientFieldError(base, 0)).toBeDefined();
  expect(clientFieldError(base, 11)).toBeDefined();
  expect(clientFieldError(base, 2.5)).toBeDefined();
  expect(clientFieldError(base, null)).toBeDefined();
  expect(clientFieldError({ ...base, nullable: true }, null)).toBeUndefined();
  expect(
    clientFieldError({ ...field, type: 'float', input_type: 'float', exclusive_min: 0 }, 0),
  ).toBeDefined();
  expect(
    clientFieldError({ ...field, type: 'float', input_type: 'float', exclusive_max: 1 }, 1),
  ).toBeDefined();
  expect(clientFieldError({ ...base, nullable: true }, Number.NaN)).toBeDefined();
  expect(clientFieldError({ ...base, is_secret: true }, '1234')).toBeUndefined();
});
