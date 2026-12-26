import '@testing-library/jest-dom/vitest';
import { configureI18n } from '@simple-module-py/i18n';
import { render, screen } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';

configureI18n({
  locale: 'en',
  messages: {
    'next_identity.login.redirecting': 'Taking you to the sign-in page…',
    'next_identity.login.manual': 'Continue manually',
    'next_identity.login.failed': "Sign-in didn't finish",
    'next_identity.login.try_again': 'Try again',
    'next_identity.errors.expired': 'The sign-in took too long.',
  },
});
const assign = vi.fn();
vi.stubGlobal('location', { assign });

import Login from '../next_identity/pages/Login';

const START = '/api/next_identity/auth/login';

beforeEach(() => assign.mockClear());

test('starts sign-in and offers a manual link', () => {
  render(<Login error={null} />);
  expect(assign).toHaveBeenCalledWith(START);
  expect(screen.getByRole('link', { name: 'Continue manually' })).toHaveAttribute('href', START);
});

test('after a failure it explains and waits, so it cannot loop', () => {
  render(<Login error="expired" />);
  expect(assign).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent('The sign-in took too long.');
  expect(screen.getByRole('link', { name: 'Try again' })).toHaveAttribute('href', START);
});
