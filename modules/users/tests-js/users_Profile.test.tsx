import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, test, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  router: { visit: vi.fn() },
  usePage: () => ({ props: { i18n: { locale: 'en', supportedLocales: ['en', 'de'] } } }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import { PasswordCard } from '../users/auth_local/components/PasswordCard';
import { ProfileDetailsCard } from '../users/auth_local/components/ProfileDetailsCard';
import { SessionsCard } from '../users/auth_local/components/SessionsCard';
import Profile from '../users/pages/Profile';
import { AccountCard } from '../users/pages/Users/components/AccountCard';
import { DangerZone } from '../users/pages/Users/components/DangerZone';
import { json, stubFetch } from './users_fixtures';

beforeEach(() => {
  configureI18n({
    locale: 'en',
    messages: {
      'users.metadata_card.locked_until': 'Locked until',
      'users.account_status.unlock_button': 'Unlock',
      'users.profile.toast_signed_out_failed': 'Could not sign out the other sessions',
      'users.profile.toast_password_failed': 'Could not change your password',
      'users.profile.sign_out_everywhere': 'Sign out everywhere',
      'users.profile.sign_out_confirm_action': 'Sign out',
      'users.profile.full_name_hint': 'Up to {max} characters.',
      'users.profile.toast_updated': 'Profile updated',
      [keys.users.profile.title]: 'Your profile',
      [keys.users.profile.details_title]: 'Details',
      [keys.users.profile.password_title]: 'Password',
      [keys.users.profile.sessions_title]: 'Sessions',
      [keys.users.profile.preferences_title]: 'Preferences',
    },
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const accountBase = {
  email: 'alice@example.com',
  isExternal: false,
  createdAt: '2026-01-01T00:00:00Z',
  disabledAt: null,
  isActive: true,
  isVerified: true,
  savingStatus: false,
  savingVerify: false,
  onDisable: () => {},
  onEnable: () => {},
  onMarkVerified: () => {},
  onCopyResetLink: () => {},
};

describe('AccountCard lockout & dialog focus restoration', () => {
  test('shows Unlock only when locked, invokes callback, and disables while saving', () => {
    const onUnlock = vi.fn();
    const { rerender } = render(
      <AccountCard {...accountBase} lockedUntil="2026-10-19T12:30:00Z" onUnlock={onUnlock} />,
    );
    expect(screen.getByText('Locked until')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }));
    expect(onUnlock).toHaveBeenCalledTimes(1);

    rerender(<AccountCard {...accountBase} lockedUntil="2026-10-19T12:30:00Z" savingStatus />);
    expect(screen.getByRole('button', { name: 'Unlock' })).toBeDisabled();
    rerender(<AccountCard {...accountBase} lockedUntil={null} />);
    expect(screen.queryByRole('button', { name: 'Unlock' })).not.toBeInTheDocument();
  });

  test.each(['delete', 'disable', 'reset'] as const)(
    '%s dialog restores opener focus on Cancel and Escape',
    async (action) => {
      const user = userEvent.setup();
      render(
        action === 'delete' ? (
          <DangerZone userId="target" email="alice@example.com" isSelf={false} />
        ) : (
          <AccountCard {...accountBase} lockedUntil={null} />
        ),
      );
      const opener = screen.getByRole('button', {
        name:
          action === 'delete'
            ? keys.users.danger_zone.delete_button
            : action === 'disable'
              ? keys.users.account_status.disable_button
              : keys.users.account_status.copy_reset_link,
      });
      for (const dismiss of ['cancel', 'escape']) {
        await user.click(opener);
        expect(screen.getByRole('alertdialog')).toBeInTheDocument();
        if (dismiss === 'cancel')
          await user.click(screen.getByRole('button', { name: keys.users.common.cancel }));
        else await user.keyboard('{Escape}');
        await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
        await waitFor(() => expect(opener).toHaveFocus());
      }
    },
  );
});

describe('Profile page & cards', () => {
  it('renders h1 followed by h2 card headings without skipping levels', () => {
    render(
      <Profile
        user={{
          id: 'u1',
          email: 'alice@example.com',
          full_name: 'Alice',
          is_external: false,
          last_login_at: null,
        }}
      />,
    );
    const headings = screen.getAllByRole('heading');
    expect(headings.map((el) => Number(el.tagName.slice(1)))).toEqual([1, 2, 2, 2, 2]);
    expect(headings.map((el) => el.textContent)).toEqual([
      'Your profile',
      'Details',
      'Password',
      'Sessions',
      'Preferences',
    ]);
  });

  it('SessionsCard & PasswordCard display translated errors when refused', async () => {
    stubFetch(() => json(401, { detail: 'Unauthorized' }));
    render(<SessionsCard lastLoginAt={null} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sign out everywhere' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not sign out the other sessions',
    );
    expect(toast.error).toHaveBeenCalledWith('Could not sign out the other sessions');

    cleanup();
    stubFetch(() => json(401, {}));
    render(<PasswordCard />);
    for (const input of document.querySelectorAll('input'))
      fireEvent.change(input, { target: { value: 'BrandNewPass1!' } });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Could not change your password'),
    );
  });

  it('ProfileDetailsCard links hint, handles 422 inline errors, and syncs trimmed full_name', async () => {
    const user = { id: 'u1', email: 'a@example.com', full_name: 'Alice', is_external: false };
    stubFetch(() =>
      json(422, {
        detail: [{ loc: ['body', 'full_name'], msg: 'Too long', type: 'string_too_long' }],
      }),
    );
    render(<ProfileDetailsCard user={user} />);
    const nameInput = screen.getByDisplayValue('Alice');
    const hint = screen.getByText('Up to 200 characters.');
    expect(nameInput).toHaveAttribute('maxlength', '200');
    expect(nameInput).toHaveAttribute('aria-describedby', hint.id);

    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    const alert = await screen.findByRole('alert');
    expect(nameInput).toHaveAttribute('aria-describedby', `${alert.id} ${hint.id}`);
    fireEvent.change(nameInput, { target: { value: 'Bob' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    cleanup();
    stubFetch(() => json(200, { ...user, full_name: 'Adam Admin' }));
    render(<ProfileDetailsCard user={user} />);
    const input = screen.getByDisplayValue('Alice');
    fireEvent.change(input, { target: { value: '  Adam Admin  ' } });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    await waitFor(() => expect(input).toHaveValue('Adam Admin'));
    expect(toast.success).toHaveBeenCalledWith('Profile updated');
  });
});
