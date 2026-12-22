import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const error = vi.fn();
const page = vi.hoisted(() => ({ signedIn: false }));
vi.mock('sonner', () => ({
  toast: {
    error: (msg: string, options?: { action: { label: string } }) =>
      options ? error(msg, options.action.label) : error(msg),
  },
}));
vi.mock('@simple-module-py/i18n', async (original) => ({
  ...(await original<object>()),
  useT: () => ({ t: (key: string) => `t:${key}` }),
}));
vi.mock('../lib/csrf-token', () => ({ pageIsSignedIn: () => page.signedIn }));

import { failure, success } from '../lib/api-result';
import { useApiErrorToast } from './use-api-error-toast';

describe('useApiErrorToast', () => {
  beforeEach(() => error.mockClear());

  it('toasts the server detail, else the fallback key', () => {
    const show = renderHook(() => useApiErrorToast('ui.errors.generic' as never)).result.current;
    show(failure(409, { detail: 'Already taken' }));
    show(failure(500, null));
    expect(error.mock.calls).toEqual([['Already taken'], ['t:ui.errors.generic']]);
  });

  it('stays quiet on success', () => {
    const show = renderHook(() => useApiErrorToast('ui.errors.generic' as never)).result.current;
    show(success(200, {}));
    expect(error).not.toHaveBeenCalled();
  });

  it('offers to sign in again when the session of a signed-in page has ended', () => {
    page.signedIn = true;
    const show = renderHook(() => useApiErrorToast('ui.errors.generic' as never)).result.current;
    show(failure(401, { detail: 'Not authenticated' }));
    page.signedIn = false;
    const anonymous = renderHook(() => useApiErrorToast('ui.errors.generic' as never)).result;
    anonymous.current(failure(401, { detail: 'Wrong password' }));
    expect(error.mock.calls).toEqual([
      ['t:ui.errors.session_expired', 't:ui.public_nav.sign_in'],
      ['Wrong password'],
    ]);
  });

  it.each([
    [{ detail: 'Not authenticated' }],
    [{ detail: 'Authentication required' }],
    [{ detail: 'not_authenticated' }],
    [{ detail: 'Unauthorized' }],
    [null],
  ])('treats a 401 with %o on a signed-in page as an ended session', (body) => {
    page.signedIn = true;
    renderHook(() => useApiErrorToast('ui.errors.generic' as never)).result.current(
      failure(401, body),
    );
    expect(error).toHaveBeenCalledWith('t:ui.errors.session_expired', 't:ui.public_nav.sign_in');
  });

  it('keeps the reason of any other 401 on a signed-in page', () => {
    page.signedIn = true;
    renderHook(() => useApiErrorToast('ui.errors.generic' as never)).result.current(
      failure(401, { detail: 'The current password is wrong' }),
    );
    expect(error.mock.calls).toEqual([['The current password is wrong']]);
  });
});
