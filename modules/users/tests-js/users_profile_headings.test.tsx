import '@testing-library/jest-dom/vitest';
import { configureI18n, keys } from '@simple-module-py/i18n';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  Link: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
  usePage: () => ({
    props: {
      i18n: { locale: 'en', supportedLocales: ['en', 'de'] },
    },
  }),
}));

import Profile from '../users/pages/Profile';

configureI18n({
  locale: 'en',
  messages: {
    [keys.users.profile.title]: 'Your profile',
    [keys.users.profile.details_title]: 'Details',
    [keys.users.profile.password_title]: 'Password',
    [keys.users.profile.sessions_title]: 'Sessions',
    [keys.users.profile.preferences_title]: 'Preferences',
  },
});

describe('Profile heading hierarchy (#1316)', () => {
  it('renders h1 page title followed by h2 card headings without skipping levels', () => {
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
    const levels = headings.map((el) => Number(el.tagName.slice(1)));

    expect(levels[0]).toBe(1);
    expect(headings[0]).toHaveTextContent('Your profile');

    // Every card title is an h2, and no heading jumps more than one level.
    expect(levels).toEqual([1, 2, 2, 2, 2]);
    expect(headings.slice(1).map((el) => el.textContent)).toEqual([
      'Details',
      'Password',
      'Sessions',
      'Preferences',
    ]);
  });
});
