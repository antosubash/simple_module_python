import { configureI18n, keys } from '@simple-module-py/i18n';
import { setCsrfToken } from '@simple-module-py/ui/lib/csrf-token';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

const post = vi.hoisted(() => vi.fn());
vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { get: vi.fn(), post },
  usePage: () => ({ url: '/api-tokens/device', props: {} }),
}));

import DeviceApprove from '../api_tokens/pages/DeviceApprove';
import { CreatedTokenDialog } from '../api_tokens/ui/components/CreatedTokenDialog';

const SECRET = 'smpy_pat_0123456789abcdef';
const c = keys.api_tokens.created;
const d = keys.api_tokens.device;

const baseProps = {
  code: 'ABCD-2345',
  request_info: {
    id: 'req-1',
    user_code: 'ABCD-2345',
    client_name: 'smdev',
    hostname: 'laptop',
    tenant_hint: 'acme',
    expires_at: '2026-12-01T00:00:00Z',
  },
  lookup_error: null,
  server_origin: 'https://app.example.com',
  tenants: [{ id: 't-1', slug: 'acme', name: 'Acme Corp', role: 'owner' }],
  selected_tenant_id: 't-1',
  multi_tenant: true,
  scopes: ['api_tokens.use', 'feature_flags.view'],
  default_expiry_days: 90,
  max_lifetime_days: 365,
  expiry_presets: [7, 30, 90, 365],
  outcome: null as 'approved' | 'denied' | null,
  token_name: null as string | null,
};

function stubClipboard(writeText: ReturnType<typeof vi.fn>) {
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
}

describe('api_tokens dialogs and device approve', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setCsrfToken('csrf-test-token');
    stubClipboard(vi.fn().mockResolvedValue(undefined));
  });
  afterEach(() => vi.restoreAllMocks());

  it('CreatedTokenDialog shows secret, handles copy/error, and resets copied state on reopen', async () => {
    const onClose = vi.fn();
    const { rerender } = render(<CreatedTokenDialog token={null} onClose={onClose} />);
    expect(screen.queryByText(c.title)).toBeNull();

    const writeText = vi
      .fn()
      .mockRejectedValueOnce(new Error('denied'))
      .mockResolvedValue(undefined);
    stubClipboard(writeText);
    rerender(<CreatedTokenDialog token={SECRET} onClose={onClose} />);
    expect(screen.getByText(SECRET)).toBeInTheDocument();
    expect(screen.getByText(c.warning)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: c.copy }));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('button', { name: c.copied })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: c.copy }));
    await waitFor(() => expect(screen.getByRole('button', { name: c.copied })).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: c.done }));
    expect(onClose).toHaveBeenCalledTimes(1);

    rerender(<CreatedTokenDialog token={null} onClose={onClose} />);
    rerender(<CreatedTokenDialog token={SECRET} onClose={onClose} />);
    expect(screen.getByRole('button', { name: c.copy })).toBeInTheDocument();
  });

  it('DeviceApprove renders lookup, submits approve and deny with CSRF, and shows approved outcome', () => {
    const { unmount } = render(<DeviceApprove {...baseProps} code="" request_info={null} />);
    expect(screen.getByPlaceholderText(d.code_placeholder)).toBeInTheDocument();
    unmount();

    const approveView = render(<DeviceApprove {...baseProps} />);
    fireEvent.click(screen.getByRole('button', { name: d.approve }));
    expect(post).toHaveBeenCalledWith(
      '/api-tokens/device/approve',
      expect.objectContaining({
        user_code: 'ABCD-2345',
        request_id: 'req-1',
        tenant_id: 't-1',
        scopes: ['api_tokens.use', 'feature_flags.view'],
        expires_in_days: 90,
      }),
      expect.objectContaining({ headers: { 'X-CSRF-Token': 'csrf-test-token' } }),
    );
    approveView.unmount();

    const denyView = render(<DeviceApprove {...baseProps} />);
    fireEvent.click(screen.getByRole('button', { name: d.deny }));
    expect(post).toHaveBeenLastCalledWith(
      '/api-tokens/device/deny',
      { user_code: 'ABCD-2345', request_id: 'req-1' },
      expect.objectContaining({ headers: { 'X-CSRF-Token': 'csrf-test-token' } }),
    );
    denyView.unmount();

    render(
      <DeviceApprove {...baseProps} request_info={null} outcome="approved" token_name="smdev" />,
    );
    expect(screen.getByText(d.approved_title)).toBeInTheDocument();
  });
});
