import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { toast } from 'sonner';
import { PasswordCard } from '../users/auth_local/components/PasswordCard';
import { ProfileDetailsCard } from '../users/auth_local/components/ProfileDetailsCard';
import { SessionsCard } from '../users/auth_local/components/SessionsCard';
import { json, stubFetch } from './users_fixtures';

configureI18n({
  locale: 'en',
  messages: {
    'users.profile.toast_signed_out_failed': 'Could not sign out the other sessions',
    'users.profile.toast_password_failed': 'Could not change your password',
    'users.profile.sign_out_everywhere': 'Sign out everywhere',
    'users.profile.sign_out_confirm_action': 'Sign out',
    'users.profile.change_password': 'Change password',
    'users.profile.full_name_hint': 'Up to {max} characters.',
    'users.profile.toast_updated': 'Profile updated',
  },
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('SessionsCard', () => {
  it('shows the translated failure on the card when sign-out everywhere is refused', async () => {
    stubFetch(() => json(401, { detail: 'Unauthorized' }));
    render(<SessionsCard lastLoginAt={null} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sign out everywhere' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not sign out the other sessions',
    );
    expect(toast.error).toHaveBeenCalledWith('Could not sign out the other sessions');
  });
});

describe('PasswordCard', () => {
  it('shows the translated failure when the change is refused without a detail', async () => {
    stubFetch(() => json(401, {}));
    render(<PasswordCard />);
    const inputs = document.querySelectorAll('input');
    for (const input of inputs) {
      fireEvent.change(input, { target: { value: 'BrandNewPass1!' } });
    }
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Could not change your password'),
    );
    expect(toast.success).not.toHaveBeenCalled();
  });
});

describe('ProfileDetailsCard', () => {
  it('marks full_name required with a 200-character limit hint linked via aria-describedby', () => {
    render(
      <ProfileDetailsCard
        user={{ id: 'u1', email: 'a@example.com', full_name: 'Alice', is_external: false }}
      />,
    );
    const nameInput = screen.getByDisplayValue('Alice');
    expect(nameInput).toBeRequired();
    expect(nameInput).toHaveAttribute('maxlength', '200');

    const hint = screen.getByText('Up to 200 characters.');
    expect(hint.id).toBeTruthy();
    expect(nameInput).toHaveAttribute('aria-describedby', hint.id);
  });

  it('shows inline field validation error on 422 and clears it when edited', async () => {
    stubFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'full_name'],
            msg: 'String should have at most 200 characters',
            type: 'string_too_long',
          },
        ],
      }),
    );
    render(
      <ProfileDetailsCard
        user={{ id: 'u1', email: 'a@example.com', full_name: 'Alice', is_external: false }}
      />,
    );
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('String should have at most 200 characters');
    const nameInput = screen.getByDisplayValue('Alice');
    const hint = screen.getByText('Up to 200 characters.');
    expect(nameInput).toHaveAttribute('aria-invalid', 'true');
    expect(nameInput).toHaveAttribute('aria-describedby', `${alert.id} ${hint.id}`);

    fireEvent.change(nameInput, { target: { value: 'Bob' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(nameInput).toHaveAttribute('aria-invalid', 'false');
    expect(nameInput).toHaveAttribute('aria-describedby', hint.id);
  });

  it('syncs the input to the server-trimmed full_name on save', async () => {
    stubFetch(() =>
      json(200, {
        id: 'u1',
        email: 'a@example.com',
        full_name: 'Adam Admin',
        is_external: false,
      }),
    );
    render(
      <ProfileDetailsCard
        user={{ id: 'u1', email: 'a@example.com', full_name: 'Alice', is_external: false }}
      />,
    );
    const nameInput = screen.getByDisplayValue('Alice');
    fireEvent.change(nameInput, { target: { value: '  Adam Admin  ' } });
    fireEvent.submit(document.querySelector('form') as HTMLFormElement);

    await waitFor(() => expect(nameInput).toHaveValue('Adam Admin'));
    expect(toast.success).toHaveBeenCalledWith('Profile updated');
  });
});
