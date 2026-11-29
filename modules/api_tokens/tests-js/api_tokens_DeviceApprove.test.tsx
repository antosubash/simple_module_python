import { configureI18n, keys } from '@simple-module-py/i18n';
import { setCsrfToken } from '@simple-module-py/ui/lib/csrf-token';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

configureI18n({ locale: 'en', messages: {} });

const post = vi.hoisted(() => vi.fn());
const get = vi.hoisted(() => vi.fn());

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { get, post },
  usePage: () => ({ url: '/api-tokens/device', props: {} }),
}));

import DeviceApprove from '../api_tokens/pages/DeviceApprove';

const d = keys.api_tokens.device;

const baseProps = {
  code: '',
  request_info: null,
  lookup_error: null,
  server_origin: 'https://app.example.com',
  tenants: [
    { id: 't-1', slug: 'acme', name: 'Acme Corp', role: 'owner' },
    { id: 't-2', slug: 'beta', name: 'Beta Inc', role: 'member' },
  ],
  selected_tenant_id: 't-1',
  multi_tenant: true,
  scopes: ['api_tokens.use', 'feature_flags.view'],
  default_expiry_days: 90,
  max_lifetime_days: 365,
  expiry_presets: [7, 30, 90, 365],
  outcome: null as 'approved' | 'denied' | null,
  token_name: null as string | null,
};

describe('ApiTokens/DeviceApprove', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setCsrfToken('csrf-test-token');
  });

  it('renders code lookup form when no request is loaded', () => {
    render(<DeviceApprove {...baseProps} />);
    expect(screen.getByPlaceholderText(d.code_placeholder)).toBeInTheDocument();
  });

  it('renders approval form with preselected scopes and submits approve', () => {
    render(
      <DeviceApprove
        {...baseProps}
        code="ABCD-2345"
        request_info={{
          id: 'req-1',
          user_code: 'ABCD-2345',
          client_name: 'smdev',
          hostname: 'laptop',
          tenant_hint: 'acme',
          expires_at: '2026-12-01T00:00:00Z',
        }}
      />,
    );

    expect(screen.getByText('ABCD-2345')).toBeInTheDocument();
    expect(screen.getByText('smdev')).toBeInTheDocument();
    expect(screen.getByText('laptop')).toBeInTheDocument();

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
      expect.objectContaining({
        headers: { 'X-CSRF-Token': 'csrf-test-token' },
      }),
    );
  });

  it('submits deny with the session CSRF header', () => {
    render(
      <DeviceApprove
        {...baseProps}
        code="ABCD-2345"
        request_info={{
          id: 'req-1',
          user_code: 'ABCD-2345',
          client_name: 'smdev',
          hostname: 'laptop',
          tenant_hint: 'acme',
          expires_at: '2026-12-01T00:00:00Z',
        }}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: d.deny }));
    expect(post).toHaveBeenCalledWith(
      '/api-tokens/device/deny',
      { user_code: 'ABCD-2345', request_id: 'req-1' },
      expect.objectContaining({
        headers: { 'X-CSRF-Token': 'csrf-test-token' },
      }),
    );
  });

  it('renders approved confirmation state', () => {
    render(
      <DeviceApprove
        {...baseProps}
        code="ABCD-2345"
        outcome="approved"
        token_name="smdev on laptop"
      />,
    );
    expect(screen.getByText(d.approved_title)).toBeInTheDocument();
  });
});
