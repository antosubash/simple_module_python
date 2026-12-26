# next_identity

`simple_module_next_identity` signs people in through a
[Next-Identity Server](https://sajanv88.github.io/next-identity-server/), the
self-hosted OpenID Connect server, using its Python SDK
[`nextidp`](https://sajanv88.github.io/next-identity-server/docs/python/).
Install it instead of [`users`](/modules/users): it is an auth provider, and only
one provider is active at a time.

## ModuleMeta

| Field | Value |
|---|---|
| `name` | `NextIdentity` |
| `route_prefix` | `/api/next_identity` |
| `view_prefix` | `/next-identity` |
| `provides_auth` | `True` |
| `depends_on` | `["Auth"]` (optional: `["Settings"]`) |

## Install and activate

Add `simple_module_next_identity` to the host's dependencies, run
`uv sync --all-packages`, then `make migrate`. Revision `c7e4a9d1f852` creates
`next_identity_user` and `next_identity_session` on the new `next_identity`
branch. Select the provider with `SM_AUTH_PROVIDER=NextIdentity`, and exclude
modules that require `Users`.

The package depends on plain `nextidp`, not `nextidp[fastapi]`: that extra needs
a newer FastAPI than the framework supports. The module uses the SDK's
framework-neutral `nextidp.aio` API.

## Register the app on the server

An administrator registers a web client at `/admin/clients` on the server, or
with `pnpm clients:provision`. Use these addresses, where `<app>` is the
app's origin:

| Server field | Value |
|---|---|
| Redirect URI | `<app>/api/next_identity/auth/callback` |
| Post-logout redirect URI | `<app>/next-identity/logged-out` |
| Back-channel logout URI | `<app>/api/next_identity/auth/backchannel-logout` |
| Scopes | `openid profile email offline_access` |

A confidential client authenticates with `client_secret_basic`; a public client
uses PKCE alone and has no secret. The server sends back-channel logout only to
an HTTPS address on a public network, so it does not reach a local app.

## Settings

All rows are fields of `NextIdentitySettings`, stored as `next_identity.<field>`
and editable under Settings. The `SM_NEXT_IDENTITY_*` variables seed the stored
values, which win once saved. **—** means no environment variable.

| Setting | Environment variable | Default | Meaning |
|---|---|---|---|
| `issuer` | `SM_NEXT_IDENTITY_ISSUER` | empty | The server's address, which is also its OpenID issuer. |
| `client_id` | `SM_NEXT_IDENTITY_CLIENT_ID` | empty | The app's client ID. |
| `client_secret` | `SM_NEXT_IDENTITY_CLIENT_SECRET` | empty | Its secret. Blank for a public client. |
| `app_url` | `SM_NEXT_IDENTITY_APP_URL` | empty | The app's origin as browsers see it, with no path. Redirect URIs are built from it, never from the request's `Host`. |
| `allow_http` | `SM_NEXT_IDENTITY_ALLOW_HTTP` | `false` | Accept `http` addresses that are not on this machine. Refused in production. |
| `admin_emails` | `SM_NEXT_IDENTITY_ADMIN_EMAILS` | empty | Comma-separated in the variable. See [Roles](#roles). |
| `default_roles` | — | `["user"]` | Roles everyone who signs in gets. `admin` is refused. |
| `api_audience` | — | empty | This API's URI as the server lists it. Empty turns bearer tokens off. |
| `api_allowed_client_ids` | — | empty | Clients besides `client_id` whose access tokens are accepted. |

`issuer`, `client_id` and `app_url` are required in production, where a
misconfiguration also stops the boot. The server is not contacted at boot, so an
outage there does not stop a deploy. Every setting takes effect without a
restart. Changing `issuer` or `client_id` signs everyone out.

The SDK's own `IDP_*` environment variables are ignored: these settings are the
only source. Cookies are encrypted with a key derived from `SM_SECRET_KEY`, so
rotating that key signs everyone out.

### Local development

The server's development setup runs at `http://auth.localtest.me:3000`. The SDK
accepts plain `http` only for `localhost`, `*.localhost` and loopback
addresses, so set `SM_NEXT_IDENTITY_ALLOW_HTTP=true` for `localtest.me`.

## Roles

The server keeps no application roles. Each request gets:

- every role in `default_roles`, and
- `admin`, when the email is in `admin_emails` **and** the server says it is
  verified (`email_verified: true`). An unverified address proves nothing, since
  anyone can register someone else's.

Addresses are compared exactly, ignoring only ASCII case. Only ASCII addresses
can be administrators: Unicode case folding maps different addresses together
(`ß` to `ss`), and one of them may belong to someone else. A non-ASCII entry in
`admin_emails` is refused when saved.

Roles are decided on every request, so removing an address takes effect at once,
including in open sessions. Tenant roles (`tenant:*`) come only from
[`tenants`](/modules/tenants) memberships; one in `default_roles` is dropped.
Use [`permissions`](/modules/permissions) to map these roles to permissions.

## Routes

| Method and path | Purpose |
|---|---|
| `GET /next-identity/login` | Page that starts sign-in. With `?error=<code>` it explains the failure and waits instead. |
| `GET /api/next_identity/auth/login` | Starts sign-in. Passes on `prompt` and `ui_locales` only: `login_hint` and `organization` on a public link could send a visitor through another organization's sign-in, into someone else's account. |
| `GET /api/next_identity/auth/callback` | Finishes sign-in, then returns to the page that asked for it. |
| `POST /next-identity/logout` | Signs out of the app and the server. Same-origin only. |
| `GET /next-identity/logged-out` | Signed-out page. |
| `POST /api/next_identity/auth/backchannel-logout` | Called by the server to end sessions. Needs no CSRF token: the signed logout token is the proof. Allowed 1200 requests a minute per address. |

A failed sign-in returns to the login page with one of the SDK's codes:
`access_denied`, `expired`, `state_mismatch`, `token_failed`,
`invalid_id_token` or `refresh_failed`.

## Sessions

The SDK sets its own cookie, `__Host-next_identity.session` (without the prefix
on a plain-http `app_url`). It holds only a sealed reference to an encrypted
row in `next_identity_session`; tokens never reach the browser.

The framework's session cookie still carries per-user state such as the CSRF
token and the active organisation. It is replaced whenever the person behind the
SDK's session changes.

### Renewal

An access token is renewed in the minute before it expires. The server rotates
refresh tokens and revokes the whole family when a spent one is used again, and
the SDK coordinates renewals only within one process. Renewals therefore take a
[lease](/framework/leases) per token generation, so one worker renews and the
others read the result. Without it, two workers renewing at once would sign the
user out.

When the server can't be reached, the request is treated as signed out but the
session is kept, and renewal is retried after 30 seconds. A refused renewal
ends the session.

## Sign-out

`POST /next-identity/logout` first waits for any renewal of the session in
progress (the same lease), so it revokes the newest refresh token. It then
revokes the refresh token, deletes the stored session and sends the browser to the server's end-session endpoint, which
returns to `/next-identity/logged-out`. A copy of the old cookie no longer
works. It publishes `UserLoggedOut` for an authenticated session.

With back-channel logout, the server ends sessions by `sid`, or every session of
a person by `sub`. The app checks for that mark on every request, so the
session ends at once.

## Bearer tokens

With `api_audience` set, `Authorization: Bearer <access token>` is accepted
when the token:

- is a JWT access token (`typ` `at+jwt`) signed by the server;
- names `api_audience` in `aud` and has not expired; and
- was issued to `client_id` or a client in `api_allowed_client_ids`, for a person.

Service tokens (client credentials) are refused, as they act for no person.
Opaque tokens are refused too: checking one would mean calling the server for
any anonymous request. Ask the server for tokens with a `resource` to get JWTs.
A bearer principal has the `bearer` auth kind, so it cannot manage API tokens.
Scopes are not checked; what a caller may do comes from its roles.

## User directory

`NextIdentityDirectory` lists everyone who has signed in, from
`next_identity_user`, where each `(issuer, subject)` keeps a stable framework
UUID. Roles are reported as unknown, and creation dates are not recorded.
