/**
 * Public frontend exports for the `users` module (`@simple-module-py/users/ui`).
 *
 * Hosts that build a custom login page can compose `LoginForm`, `WaitingOnYou`,
 * `DemoSignIn`, and `useLoginState` directly instead of re-implementing auth
 * submission, OAuth links, verification resend, or demo sign-in.
 */
export { type DemoAccount, DemoSignIn } from '../auth_local/components/DemoSignIn';
export {
  LoginForm,
  type LoginFormProps,
  type OAuthProvider,
} from '../auth_local/components/LoginForm';
export { WaitingOnYou } from '../auth_local/components/WaitingOnYou';
export {
  type DemoSignInProps,
  type DevAccount,
  type LoginPageProps,
  useLoginState,
} from '../auth_local/useLoginState';
export { signIn } from './utils/signIn';
