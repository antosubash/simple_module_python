import { keys, type TranslationKey, useT } from '@simple-module-py/i18n';
import { useCallback } from 'react';
import { toast } from 'sonner';
import type { ApiResult } from '../lib/api-result';
import { pageIsSignedIn } from '../lib/csrf-token';

/**
 * Opt-in error toast for an `api.*` / `apiFetch` result (#504): the server's
 * string `detail` when it sent one, else `t(fallbackKey)`. A successful result
 * shows nothing, so callers can pass every result through. On a signed-in page
 * a 401 means the session has ended: the toast says so and offers to sign in.
 */
export function useApiErrorToast(fallbackKey: TranslationKey) {
  const { t } = useT();
  return useCallback(
    (result: ApiResult<unknown>): void => {
      if (result.ok) return;
      if (result.status === 401 && pageIsSignedIn()) {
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
