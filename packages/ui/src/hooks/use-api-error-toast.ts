import { keys, type TranslationKey, useT } from '@simple-module-py/i18n';
import { useCallback } from 'react';
import { toast } from 'sonner';
import type { ApiResult } from '../lib/api-result';
import { pageIsSignedIn } from '../lib/csrf-token';

/**
 * What the framework answers when a request has no signed-in user. Any other
 * 401 detail is the endpoint's own reason (a wrong password, a refused token).
 */
const NO_USER_DETAILS = new Set([
  'Not authenticated',
  'Authentication required',
  'not_authenticated',
  'Unauthorized',
]);

/**
 * Opt-in error toast for an `api.*` / `apiFetch` result (#504): the server's
 * string `detail` when it sent one, else `t(fallbackKey)`. A successful result
 * shows nothing, so callers can pass every result through. When a signed-in
 * page gets a 401 without a reason of its own, the session has ended: the toast
 * says so and offers to sign in.
 */
export function useApiErrorToast(fallbackKey: TranslationKey) {
  const { t } = useT();
  return useCallback(
    (result: ApiResult<unknown>): void => {
      if (result.ok) return;
      const noUser = result.detail === null || NO_USER_DETAILS.has(result.detail);
      if (result.status === 401 && noUser && pageIsSignedIn()) {
        // The page was rendered for a signed-in user, so the session has ended.
        // Reloading goes through the server's own sign-in redirect; it is left to
        // the user because the page may hold unsaved input.
        toast.error(t(keys.ui.errors.session_expired), {
          id: 'session-expired',
          action: {
            label: t(keys.ui.public_nav.sign_in),
            onClick: () => window.location.reload(),
          },
        });
        return;
      }
      toast.error(result.detail ?? t(fallbackKey));
    },
    [t, fallbackKey],
  );
}
