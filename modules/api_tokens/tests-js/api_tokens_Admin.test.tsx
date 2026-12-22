import { configureI18n, keys } from '@simple-module-py/i18n';
import { setCsrfToken } from '@simple-module-py/ui/lib/api';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

const state = vi.hoisted(() => ({ props: {} as ComponentProps<typeof Admin> }));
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

import { router } from '@inertiajs/react';
import { toast } from 'sonner';
import Admin from '../api_tokens/pages/Admin';
import { sent, stubFetch, token } from './fixtures';

const SECRET = 'smpy_svc_adminsecret';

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

function setProps(over: Partial<ComponentProps<typeof Admin>> = {}) {
  state.props = {
    tokens: [SERVICE],
    scopes: ['files.read'],
    roles: ['uploader', 'reader'],
    tenant_required: false,
    max_lifetime_days: 365,
    expiry_presets: [7, 30],
    pagination: { limit: 100, offset: 0, has_more: false },
    ...over,
  };
}

describe('api_tokens Admin', () => {
  beforeEach(() => {
    setProps();
    setCsrfToken('csrf-xyz');
  });
  afterEach(() => {
    setCsrfToken(undefined);
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('lists every token with its kind and role-based owner', () => {
    render(<Admin {...state.props} />);
    expect(screen.getByText('ingest-bot')).toBeInTheDocument();
    expect(screen.getByText(keys.api_tokens.kind.service)).toBeInTheDocument();
    expect(screen.getByText('uploader')).toBeInTheDocument();
  });

  it('offers platform admins a way forward from the workspace banner', () => {
    setProps({ tenant_required: true });
    const withAuth = { ...state.props, auth: { permissions: ['tenants.platform.view'] } };
    state.props = withAuth as typeof state.props;
    render(<Admin {...state.props} />);
    expect(screen.getByText(keys.api_tokens.admin.tenant_required_description)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: keys.api_tokens.admin.open_tenants })).toHaveAttribute(
      'href',
      '/admin/tenants/',
    );
  });

  it('shows no Tenants link to a user without the platform permission', () => {
    setProps({ tenant_required: true });
    render(<Admin {...state.props} />);
    expect(screen.queryByRole('link', { name: keys.api_tokens.admin.open_tenants })).toBeNull();
  });

  it('shows the empty state when there are no tokens', () => {
    setProps({ tokens: [] });
    render(<Admin {...state.props} />);
    expect(screen.getByText(keys.api_tokens.list.empty_title)).toBeInTheDocument();
  });

  it('replaces the table with a banner and disables creation without a tenant', () => {
    setProps({ tenant_required: true });
    render(<Admin {...state.props} />);
    expect(screen.getByText(keys.api_tokens.admin.tenant_required)).toBeInTheDocument();
    expect(screen.queryByText('ingest-bot')).toBeNull();
    expect(
      screen.getByRole('button', { name: keys.api_tokens.admin.new_service_key }),
    ).toBeDisabled();
  });

  it('creates a service key with roles and reveals its secret', async () => {
    const fetchMock = stubFetch(201, { token: SECRET, item: SERVICE });
    render(<Admin {...state.props} />);
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.admin.new_service_key }));
    fireEvent.change(await screen.findByLabelText(keys.api_tokens.form.name), {
      target: { value: 'robot' },
    });
    fireEvent.click(screen.getByLabelText('files.read'));
    fireEvent.click(screen.getByLabelText('reader'));
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.form.submit }));

    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    const request = await sent(fetchMock);
    expect(request.path).toBe('/api/api_tokens/admin/service-keys');
    expect(request.headers.get('X-CSRF-Token')).toBe('csrf-xyz');
    expect(request.body).toMatchObject({ name: 'robot', roles: ['reader'] });
  });

  it('confirms before revoking via the admin endpoint, and not when cancelled', async () => {
    const fetchMock = stubFetch(200, SERVICE);
    render(<Admin {...state.props} />);
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.list.revoke }));
    fireEvent.click(await screen.findByRole('button', { name: keys.api_tokens.revoke.cancel }));
    await waitFor(() => expect(screen.queryByText(keys.api_tokens.revoke.description)).toBeNull());
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.list.revoke }));
    fireEvent.click(await screen.findByRole('button', { name: keys.api_tokens.revoke.confirm }));
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    expect((await sent(fetchMock)).path).toBe('/api/api_tokens/admin/tokens/s1/revoke');
  });

  it('toasts the generic error when revoke fails without a detail', async () => {
    stubFetch(500, {});
    render(<Admin {...state.props} />);
    fireEvent.click(screen.getByRole('button', { name: keys.api_tokens.list.revoke }));
    fireEvent.click(await screen.findByRole('button', { name: keys.api_tokens.revoke.confirm }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(keys.api_tokens.toasts.failed));
  });

  it('hides pagination when on the first page with no more tokens or when tenant_required is true', () => {
    const { rerender } = render(<Admin {...state.props} />);
    expect(screen.queryByRole('button', { name: keys.ui.pagination.previous })).toBeNull();
    expect(screen.queryByRole('button', { name: keys.ui.pagination.next })).toBeNull();

    setProps({ tenant_required: true, pagination: { limit: 10, offset: 10, has_more: true } });
    rerender(<Admin {...state.props} />);
    expect(screen.queryByRole('button', { name: keys.ui.pagination.previous })).toBeNull();
    expect(screen.queryByRole('button', { name: keys.ui.pagination.next })).toBeNull();

    setProps({ tenant_required: false, pagination: { limit: 10, offset: 0, has_more: true } });
    rerender(<Admin {...state.props} />);
    expect(screen.getByRole('button', { name: keys.ui.pagination.previous })).toBeDisabled();
    expect(screen.getByRole('button', { name: keys.ui.pagination.next })).toBeEnabled();

    setProps({ tenant_required: false, pagination: { limit: 10, offset: 10, has_more: false } });
    rerender(<Admin {...state.props} />);
    const prev = screen.getByRole('button', { name: keys.ui.pagination.previous });
    expect(prev).toBeEnabled();
    expect(screen.getByRole('button', { name: keys.ui.pagination.next })).toBeDisabled();
    fireEvent.click(prev);
    expect(vi.mocked(router.get)).toHaveBeenLastCalledWith(
      window.location.pathname,
      { limit: 10, offset: 0 },
      { preserveState: true },
    );
  });
});
