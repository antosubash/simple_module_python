import { keys, useT } from '@simple-module-py/i18n';
import { useEffect } from 'react';

const START_LOGIN_URL = '/api/next_identity/auth/login';

type SignInError =
  | 'access_denied'
  | 'expired'
  | 'state_mismatch'
  | 'token_failed'
  | 'invalid_id_token'
  | 'refresh_failed';

export default function Login({ error }: { error: SignInError | null }) {
  const { t } = useT();
  useEffect(() => {
    // After a failure the visitor chooses: redirecting again could loop.
    if (!error) window.location.assign(START_LOGIN_URL);
  }, [error]);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 p-6 text-center">
      {error ? (
        <>
          <h1 className="text-2xl font-bold">{t(keys.next_identity.login.failed)}</h1>
          <p className="text-muted-foreground" role="alert">
            {t(keys.next_identity.errors[error])}
          </p>
        </>
      ) : (
        <p className="text-muted-foreground">{t(keys.next_identity.login.redirecting)}</p>
      )}
      <a href={START_LOGIN_URL} className="text-primary underline">
        {error ? t(keys.next_identity.login.try_again) : t(keys.next_identity.login.manual)}
      </a>
    </div>
  );
}
