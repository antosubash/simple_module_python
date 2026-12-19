import '@testing-library/jest-dom/vitest';
import { router } from '@inertiajs/react';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { setCsrfToken } from '@simple-module-py/ui/lib/api';
import { failure } from '@simple-module-py/ui/lib/api-result';
import { cleanup, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, test, vi } from 'vitest';
import Members from '../tenants/pages/Members';
import { InviteForm } from '../tenants/ui/components/InviteForm';
import { MembershipList } from '../tenants/ui/components/MembershipList';
import { useTenantErrors } from '../tenants/ui/hooks/useTenantErrors';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  usePage: () => ({ url: '/tenants/members' }),
  router: { get: vi.fn() },
}));

configureI18n({
  locale: 'en',
  messages: {
    'ui.pagination.next': 'Next',
    'ui.pagination.previous': 'Previous',
    'ui.pagination.showing': 'Showing {from}–{to} of {total}',
    'tenants.members.remove_button': 'Remove',
    'tenants.members.remove_confirm_confirm': 'Confirm removal',
    'tenants.members.invite_email_label': 'Email',
    'tenants.members.invite_submit': 'Send invitation',
    'tenants.members.invite_email_invalid': 'Enter a valid email address.',
    'tenants.members.invite_link_copy': 'Copy link',
    'tenants.members.invite_emailed': 'Invitation emailed to {email}',
    'tenants.members.invite_share_link': 'Not emailed — share this link',
    'tenants.index.switch_button': 'Switch',
    'tenants.index.toast_switch_failed': 'Could not switch',
    'tenants.errors.generic': 'Something went wrong',
    'tenants.errors.slug_taken': 'Slug taken',
    'tenants.errors.validation_failed': 'Check the form',
    'tenants.errors.plan_limit': 'Seat limit reached ({limit})',
  },
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  setCsrfToken(null);
});

const membersProps = {
  tenant: { id: 'org', slug: 'org', name: 'Org' },
  my_role: 'owner' as const,
  my_user_id: 'owner',
  can_manage: true,
  members: [{ user_id: 'member', email: 'member@x.io', role: 'member' as const, joined_at: null }],
  invitations: [],
  seats: { used: 60, limit: null },
  pagination: { page: 2, per_page: 25, total: 60 },
};

describe('tenants members, invites, and API client', () => {
  test('useTenantErrors maps API codes, validation, plan limits, and offline fallback', () => {
    const { describe: text } = renderHook(() => useTenantErrors()).result.current;
    expect(text(failure(409, { detail: 'slug_taken' }))).toBe('Slug taken');
    expect(text(failure(422, { detail: [] }))).toBe('Check the form');
    expect(text(failure(402, { detail: 'plan_limit', limit: 5 }))).toBe('Seat limit reached (5)');
    expect(text(failure(500, '<html>'))).toBe('Something went wrong');
    expect(text(failure(0, null), 'Could not switch')).toBe('Could not switch');
  });

  test('switching posts to the generated route with CSRF token', async () => {
    setCsrfToken('tok');
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('{}', { status: 200 }));
    const onSwitched = vi.fn();
    render(
      <MembershipList
        memberships={[
          {
            id: 'abc',
            slug: 'acme',
            name: 'Acme',
            status: 'active',
            role: 'member',
            created_at: null,
          },
        ]}
        activeId={null}
        onSwitched={onSwitched}
      />,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Switch' }));
    const request = fetchMock.mock.calls[0][0] as Request;
    expect(new URL(request.url).pathname).toBe('/api/tenants/abc/switch');
    expect(request.headers.get('X-CSRF-Token')).toBe('tok');
    expect(onSwitched).toHaveBeenCalledOnce();
  });

  test('Members pagination and role mutation preserve server page size', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }),
        ),
    );
    render(<Members {...membersProps} />);
    expect(screen.getByText('Showing 26–50 of 60')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(router.get).toHaveBeenCalledWith(
      '/tenants/members',
      { page: 3, per_page: 25 },
      { preserveState: true, preserveScroll: true },
    );
    await userEvent.selectOptions(screen.getAllByRole('combobox')[0], 'admin');
    expect(router.get).toHaveBeenLastCalledWith(
      '/tenants/members',
      { page: 2, per_page: 25 },
      { preserveState: true, preserveScroll: true },
    );
  });

  test('InviteForm validates locally, keeps share link for un-emailed invites, and distinguishes 409', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'already_member' }), { status: 409 }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            accept_url: '/tenants/invitations/accept?token=secret',
            email: 'friend@example.com',
            emailed: false,
          }),
          { status: 201 },
        ),
      );
    const onInvited = vi.fn();
    render(<InviteForm onInvited={onInvited} />);
    const input = screen.getByLabelText('Email');

    await userEvent.type(input, 'notanemail');
    await userEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    expect(screen.getByText('Enter a valid email address.')).toBeInTheDocument();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(fetchMock).not.toHaveBeenCalled();

    await userEvent.clear(input);
    await userEvent.type(input, 'friend@example.com');
    expect(input).not.toHaveAttribute('aria-invalid');
    await userEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    await screen.findByText(keys.tenants.errors.already_member);
    expect(input).not.toHaveAttribute('aria-invalid');

    await userEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    expect(await screen.findByText('Not emailed — share this link')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy link' })).toBeInTheDocument();
    expect(onInvited).toHaveBeenCalledOnce();
  });
});
