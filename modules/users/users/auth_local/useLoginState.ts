import { router } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { apiResult, NETWORK_FAILURE } from '@simple-module-py/ui/lib/api';
import { useState } from 'react';
import { api } from '../pages/api.generated';
import { signIn } from '../ui/utils/signIn';
import type { DemoAccount } from './components/DemoSignIn';
import type { OAuthProvider } from './components/LoginForm';

export interface DevAccount {
  label: string;
  email: string;
  password: string;
}

export interface DemoSignInProps {
  accounts: DemoAccount[];
  read_only: boolean;
}

export interface LoginPageProps {
  allow_signup: boolean;
  demo_signin: DemoSignInProps;
  dev_accounts?: DevAccount[];
  keycloak_installed?: boolean;
  login_redirect_url: string;
  oauth_providers: OAuthProvider[];
  oauth_error?: string | null;
  remember_me_days: number;
}

/**
 * Stateful controller behind the stock `Users/Login` page.
 *
 * Exported from `@simple-module-py/users/ui` so hosts that replace the login
 * page can compose `LoginForm`, `WaitingOnYou`, and `DemoSignIn` with their own
 * layout without re-implementing credentials submission, OAuth error mapping,
 * verification resend, or demo sign-in.
 */
export function useLoginState({
  login_redirect_url,
  oauth_error,
}: Pick<LoginPageProps, 'login_redirect_url' | 'oauth_error'>) {
  const { t } = useT();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(false);
  const oauthMessage =
    oauth_error === 'account_not_verified'
      ? t(keys.users.login.oauth_account_not_verified)
      : oauth_error === 'signup_disabled'
        ? t(keys.users.login.oauth_signup_disabled)
        : oauth_error === 'account_linked_elsewhere'
          ? t(keys.users.login.oauth_account_linked_elsewhere)
          : oauth_error === 'signin_failed'
            ? t(keys.users.login.oauth_signin_failed)
            : null;
  const [error, setError] = useState<string | null>(oauthMessage);
  const [needsVerification, setNeedsVerification] = useState(false);
  const [resent, setResent] = useState(false);
  const [resendFailed, setResendFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [demoPendingRole, setDemoPendingRole] = useState<string | null>(null);
  const [demoError, setDemoError] = useState<string | null>(null);

  // Server-decided, deliberately. The post-login destination used to be read
  // from `?next=` here, which let any crafted login link bounce the user to an
  // arbitrary URL after signing in. AuthMiddleware now stashes the target in
  // the session and the view sanitises it, so this prop is already safe.
  const nextUrl = login_redirect_url;

  const submitLogin = (username: string, pwd: string) => {
    setError(null);
    setNeedsVerification(false);
    setLoading(true);
    signIn(username, pwd, remember)
      .then((res) => {
        if (res.status === NETWORK_FAILURE) {
          setError(t(keys.users.common.error_try_again));
        } else if (res.status === 204) {
          router.visit(nextUrl);
        } else if (res.status === 429) {
          setError(t(keys.users.login.error_rate_limited));
        } else if (res.detail === 'LOGIN_USER_NOT_VERIFIED') {
          setNeedsVerification(true);
        } else {
          setError(t(keys.users.login.error_invalid_credentials));
        }
      })
      .finally(() => setLoading(false));
  };

  // No credentials in the body: the role in the path is all the server
  // needs, so the page never holds a password it could leak into a bug
  // report, a screenshot or the browser's autofill store.
  const startDemo = (role: string) => {
    setDemoError(null);
    setError(null);
    setDemoPendingRole(role);
    apiResult(api.POST('/api/users/auth/demo/{role}', { params: { path: { role } } })).then(
      (res) => {
        if (res.status === 204) {
          router.visit(nextUrl);
          return;
        }
        if (res.status === NETWORK_FAILURE) {
          setDemoError(t(keys.users.common.error_try_again));
        } else {
          // 404 is that account having been switched off since this page was
          // rendered; 429 is its throughput budget. Neither is worth its own
          // copy — both mean "not right now".
          setDemoError(t(keys.users.login.demo_error));
        }
        setDemoPendingRole(null);
      },
    );
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submitLogin(email, password);
  };

  const handleResendVerification = () => {
    // Only claim it was sent when the server says so: this endpoint is behind
    // the auth throughput limiter, and a 429 announced as "sent" leaves
    // someone waiting for an email that was never queued.
    setResendFailed(false);
    apiResult(api.POST('/api/users/auth/request-verify-token', { body: { email } })).then((res) =>
      res.ok ? setResent(true) : setResendFailed(true),
    );
  };

  const resetVerification = () => {
    setNeedsVerification(false);
    setResent(false);
    setResendFailed(false);
  };

  return {
    email,
    setEmail,
    password,
    setPassword,
    remember,
    setRemember,
    error,
    needsVerification,
    resent,
    resendFailed,
    loading,
    demoPendingRole,
    demoError,
    submitLogin,
    startDemo,
    handleSubmit,
    handleResendVerification,
    resetVerification,
  };
}
