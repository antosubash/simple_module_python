import { Head } from '@inertiajs/react';
import { keys, useT } from '@simple-module-py/i18n';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { usePageProps } from '@simple-module-py/ui/hooks/usePageProps';
import { AuthCardShell } from '@simple-module-py/ui/layouts/AuthCardShell';
import { AuthSplitAside } from '@simple-module-py/ui/layouts/AuthSplitAside';
import { useLayoutComponents } from '@simple-module-py/ui/layouts/LayoutComponentsProvider';
import { DemoSignIn } from '../auth_local/components/DemoSignIn';
import { LoginForm } from '../auth_local/components/LoginForm';
import { WaitingOnYou } from '../auth_local/components/WaitingOnYou';
import { type LoginPageProps, useLoginState } from '../auth_local/useLoginState';

function Login({
  allow_signup,
  demo_signin,
  dev_accounts,
  keycloak_installed,
  login_redirect_url,
  oauth_providers,
  oauth_error,
  remember_me_days,
}: LoginPageProps) {
  const { t } = useT();
  const { branding } = usePageProps();
  const { LoginAside } = useLayoutComponents();
  const {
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
    startDemo,
    handleSubmit,
    handleResendVerification,
    resetVerification,
  } = useLoginState({ login_redirect_url, oauth_error });

  const aside = LoginAside ? (
    <LoginAside />
  ) : (
    <AuthSplitAside
      heading={branding?.loginHeading || t(keys.users.login.aside_heading)}
      body={branding?.loginTagline || t(keys.users.login.aside_body)}
      checks={[
        t(keys.users.login.aside_check_sessions),
        // Advertises a module, so it renders only where that module exists.
        ...(keycloak_installed ? [t(keys.users.login.aside_check_sso)] : []),
      ]}
    />
  );

  return (
    <AuthCardShell variant="split-dark" aside={aside}>
      <Head title={t(keys.users.login.head_title)} />
      {needsVerification ? (
        <WaitingOnYou
          email={email}
          resent={resent}
          failed={resendFailed}
          onResend={handleResendVerification}
          onBack={resetVerification}
        />
      ) : (
        <LoginForm
          email={email}
          onEmailChange={setEmail}
          password={password}
          onPasswordChange={setPassword}
          remember={remember}
          onRememberChange={setRemember}
          rememberDays={remember_me_days}
          error={error}
          loading={loading}
          onSubmit={handleSubmit}
          allowSignup={allow_signup}
          oauthProviders={oauth_providers ?? []}
        />
      )}

      {demo_signin?.accounts?.length > 0 && !needsVerification && (
        <DemoSignIn
          accounts={demo_signin.accounts}
          readOnly={demo_signin.read_only}
          pendingRole={demoPendingRole}
          error={demoError}
          onStart={startDemo}
        />
      )}

      {dev_accounts && dev_accounts.length > 0 && !needsVerification && (
        <div className="mt-5 border-t border-border pt-4">
          <p className="mb-2 text-center font-mono text-[11px] text-muted-foreground">
            {t(keys.users.login.dev_divider)}
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            {dev_accounts.map((acct) => (
              <Button
                key={acct.email}
                type="button"
                variant="outline"
                size="sm"
                disabled={loading || demoPendingRole !== null}
                onClick={() => {
                  setEmail(acct.email);
                  setPassword(acct.password);
                }}
              >
                {acct.label}
              </Button>
            ))}
          </div>
        </div>
      )}
    </AuthCardShell>
  );
}

export default Login;
