import { configureI18n, keys } from '@simple-module-py/i18n';
import { setCsrfToken } from '@simple-module-py/ui/lib/api';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

const state = vi.hoisted(() => ({ props: {} as Record<string, unknown> }));
const reload = vi.hoisted(() => vi.fn());

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { reload, visit: vi.fn(), get: vi.fn(), post: vi.fn() },
  usePage: () => ({ props: state.props }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import Admin from '../api_tokens/pages/Admin';
import Index from '../api_tokens/pages/Index';
import { sent, stubFetch, token } from './fixtures';

const SECRET = 'smpy_pat_topsecretvalue';
const SVC_SECRET = 'smpy_svc_adminsecret';
const SERVICE = token({
  id: 's1',
  kind: 'service',
  name: 'ingest-bot',
  prefix: 'smpy_zz99',
  roles: ['uploader'],
  owner_user_id: null,
  owner_email: null,
  tenant_id: 'acme',
});

const f = keys.api_tokens.form;
const rv = keys.api_tokens.revoke;
const ra = keys.api_tokens.revoke_all;

function indexProps(
  over: Partial<ComponentProps<typeof Index>> = {},
): ComponentProps<typeof Index> {
  const props: ComponentProps<typeof Index> = {
    tokens: [token()],
    scopes: ['files.read', 'files.write'],
    max_lifetime_days: 365,
    expiry_presets: [7, 30, 90],
    pagination: { limit: 100, offset: 0, has_more: false },
    ...over,
  };
  state.props = props;
  return props;
}

function adminProps(
  over: Partial<ComponentProps<typeof Admin>> = {},
): ComponentProps<typeof Admin> {
  const props: ComponentProps<typeof Admin> = {
    tokens: [SERVICE],
    scopes: ['files.read'],
    roles: ['uploader', 'reader'],
    tenant_required: false,
    max_lifetime_days: 365,
    expiry_presets: [7, 30],
    pagination: { limit: 100, offset: 0, has_more: false },
    ...over,
  };
  state.props = props;
  return props;
}

async function createToken() {
  fireEvent.click(screen.getByRole('button', { name: f.new_token }));
  fireEvent.change(await screen.findByLabelText(f.name), { target: { value: 'deploy' } });
  fireEvent.click(screen.getByLabelText('files.read'));
  fireEvent.click(screen.getByRole('button', { name: f.submit }));
}

describe('api_tokens pages', () => {
  beforeEach(() => setCsrfToken('csrf-abc'));
  afterEach(() => {
    setCsrfToken(undefined);
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('Index disables actions appropriately for empty, scopeless, expired, and paginated lists', () => {
    const { rerender } = render(<Index {...indexProps({ tokens: [] })} />);
    expect(screen.getByText(keys.api_tokens.list.empty_title)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: ra.button })).toBeDisabled();

    rerender(<Index {...indexProps({ scopes: [] })} />);
    expect(screen.getByRole('button', { name: f.new_token })).toBeDisabled();

    rerender(
      <Index
        {...indexProps({
          tokens: [token({ id: 'r', revoked_at: '2026-02-01T00:00:00Z' })],
          pagination: { limit: 1, offset: 0, has_more: true },
        })}
      />,
    );
    expect(screen.queryByRole('button', { name: keys.api_tokens.list.revoke })).toBeNull();
    expect(screen.getByRole('button', { name: ra.button })).toBeEnabled();
  });

  it('Index creates a token with CSRF, reveals the secret once, and forgets it on dismiss/remount', async () => {
    const fetchMock = stubFetch(201, { token: SECRET, item: token({ id: 't2' }) });
    const first = render(<Index {...indexProps()} />);
    await createToken();

    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    const request = await sent(fetchMock);
    expect(request.path).toBe('/api/api_tokens/tokens/');
    expect(request.headers.get('X-CSRF-Token')).toBe('csrf-abc');
    expect(request.body).toMatchObject({
      name: 'deploy',
      scopes: ['files.read'],
      expires_in_days: 30,
    });
    expect(reload).toHaveBeenCalledWith({ only: ['tokens', 'pagination'] });

    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.created.done }));
    await waitFor(() => expect(screen.queryByText(SECRET)).toBeNull());
    first.unmount();

    render(
      <Index {...indexProps({ tokens: [token(), token({ id: 't2', prefix: 'smpy_cd34' })] })} />,
    );
    expect(screen.getByText('smpy_cd34…')).toBeInTheDocument();
    expect(document.body.textContent).not.toContain(SECRET);
  });

  it('Index does not bring the secret back after navigating away without dismissing', async () => {
    stubFetch(201, { token: SECRET, item: token({ id: 't2' }) });
    const first = render(<Index {...indexProps()} />);
    await createToken();
    await screen.findByText(SECRET);
    first.unmount();

    render(<Index {...indexProps()} />);
    expect(document.body.textContent).not.toContain(SECRET);
    expect(screen.queryByText(keys.api_tokens.created.title)).toBeNull();
  });

  it('Index surfaces create/revoke failures and confirms revoke & revoke-all', async () => {
    stubFetch(400, { detail: 'Name already in use' });
    const failedCreate = render(<Index {...indexProps()} />);
    await createToken();
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Name already in use'));
    expect(reload).not.toHaveBeenCalled();
    failedCreate.unmount();

    render(<Index {...indexProps()} />);
    const fetchMock = stubFetch(200, { revoked: 3 });
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.list.revoke }));
    fireEvent.click(await screen.findByRole('button', { name: rv.cancel }));
    await waitFor(() => expect(screen.queryByText(rv.description)).toBeNull());
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.list.revoke }));
    fireEvent.click(await screen.findByRole('button', { name: rv.confirm }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(keys.api_tokens.toasts.revoked));
    expect((await sent(fetchMock)).path).toBe('/api/api_tokens/tokens/t1/revoke');

    const bulkMock = stubFetch(200, { revoked: 3 });
    fireEvent.click(screen.getByRole('button', { name: ra.button }));
    fireEvent.click(await screen.findByRole('button', { name: ra.confirm }));
    await waitFor(() => expect(bulkMock.mock.calls.length).toBe(1));
    expect((await sent(bulkMock)).path).toBe('/api/api_tokens/tokens/revoke-all');
  });

  it('Admin handles tenant_required, creates service keys with CSRF, and confirms revoke', async () => {
    const { rerender } = render(<Admin {...adminProps({ tenant_required: true })} />);
    expect(screen.getByText(keys.api_tokens.admin.tenant_required)).toBeInTheDocument();
    expect(screen.queryByText('ingest-bot')).toBeNull();
    expect(
      screen.getByRole('button', { name: keys.api_tokens.admin.new_service_key }),
    ).toBeDisabled();

    const fetchMock = stubFetch(201, { token: SVC_SECRET, item: SERVICE });
    rerender(<Admin {...adminProps()} />);
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.admin.new_service_key }));
    fireEvent.change(await screen.findByLabelText(f.name), { target: { value: 'robot' } });
    fireEvent.click(screen.getByLabelText('files.read'));
    fireEvent.click(screen.getByLabelText('reader'));
    fireEvent.click(screen.getByRole('button', { name: f.submit }));
    expect(await screen.findByText(SVC_SECRET)).toBeInTheDocument();
    const request = await sent(fetchMock);
    expect(request.path).toBe('/api/api_tokens/admin/service-keys');
    expect(request.headers.get('X-CSRF-Token')).toBe('csrf-abc');
    expect(request.body).toMatchObject({ name: 'robot', roles: ['reader'] });

    stubFetch(500, {});
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.created.done }));
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.list.revoke }));
    fireEvent.click(await screen.findByRole('button', { name: rv.confirm }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(keys.api_tokens.toasts.failed));
  });
});
