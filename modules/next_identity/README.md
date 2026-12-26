# simple_module_next_identity

Sign-in for simple_module apps through a
[Next-Identity Server](https://sajanv88.github.io/next-identity-server/), the
self-hosted OpenID Connect server, using its official Python SDK
([`nextidp`](https://pypi.org/project/nextidp/)).

Browsers sign in on the server's hosted page (authorization code with PKCE).
Sessions are kept in the app's database, so every worker sees a refreshed
session and the server can end one with back-channel logout. API clients can
send the server's JWT access tokens as `Authorization: Bearer`.

## Install

Add it to the host instead of another auth provider (only one is active):

```toml
dependencies = [
    "simple_module_next_identity",
]
```

Then `uv sync --all-packages` and apply the migrations (`make migrate`).

## Usage

1. Register the app on the server as a web client. Its redirect URI is
   `<app>/api/next_identity/auth/callback`, its post-logout redirect URI
   `<app>/next-identity/logged-out`, and its back-channel logout URI
   `<app>/api/next_identity/auth/backchannel-logout`.
2. Configure the app:

   ```dotenv
   SM_AUTH_PROVIDER=NextIdentity
   SM_NEXT_IDENTITY_ISSUER=https://auth.example.com
   SM_NEXT_IDENTITY_CLIENT_ID=<client id>
   SM_NEXT_IDENTITY_CLIENT_SECRET=<client secret, blank for a public client>
   SM_NEXT_IDENTITY_APP_URL=https://app.example.com
   SM_NEXT_IDENTITY_ADMIN_EMAILS=you@example.com
   ```

3. Visit `/next-identity/login`.

The server sends no app roles. Everyone gets `default_roles` (`["user"]`), and
an address listed in `admin_emails` gets `admin` once the server has verified
it. Full reference: `docs/modules/next_identity.md` in the repository.
