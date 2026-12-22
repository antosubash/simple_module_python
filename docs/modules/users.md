# users

The default auth provider + user-management module: email/password login, OAuth/OIDC sign-in, sessions, registration, invites, password reset, email verification, role assignment, admin UI, and mailer backends. It registers a `UsersAuthProvider` on `app.state.auth.auth_provider`, which the [`auth`](/modules/auth) module's `AuthMiddleware` delegates to for `request.state.user`. (It's one of two bundled auth providers — [`keycloak`](/modules/keycloak) is the alternative; install exactly one.)

## ModuleMeta

| Field | Value |
|---|---|
| `name` | `Users` |
| `route_prefix` | `/api/users` |
| `view_prefix` | `/users` (sign-in, self-service) |
| `admin_view_prefix` | `/admin/users` (management CRUD) |
| `depends_on` | `["Auth"]` |

## Auth flow

The module is built on [`fastapi-users`](https://fastapi-users.github.io/) for password hashing, registration, password reset, and verification. On top of that it layers:

- A signed session cookie (`sm_auth` by default) — the auth module's `AuthMiddleware` calls `UsersAuthProvider.resolve_user`, which reads it on every request and populates `request.state.user`. Bearer tokens (`Authorization: Bearer <token>`) resolve against `users_access_token`.
- OAuth / OIDC sign-in (Google, GitHub, Microsoft/Entra ID, and any generic OIDC provider) — see [OAuth providers](#oauth-providers).
- An invite flow — admins generate an invite link; the recipient sets their password via `POST /api/users/auth/accept-invite`.
- Login lockout — see [Login lockout](#login-lockout). Shared across workers, source IPs and restarts.
- `ThroughputLimiter` — per-IP rate limit across register / forgot-password / accept-invite / verify-token endpoints.

Invite acceptance validates the password before writing verification and the
new password together. A rejected password returns `400 INVALID_PASSWORD: …`
and leaves the invitation usable for a corrected retry. Invalid, expired or
already-used tokens return `400 INVITE_BAD_TOKEN`. Successful acceptance still
fires `on_after_verify` followed by `on_after_update`, then signs the user in.

### Auth endpoints

| Method + path | Body | Notes |
|---|---|---|
| `POST /api/users/auth/login` | `OAuth2PasswordRequestForm` | sets `sm_auth` cookie + `session["user_id"]`; `400 LOGIN_BAD_CREDENTIALS`; `429` + `Retry-After` while locked — see [Login lockout](#login-lockout) |
| `POST /api/users/auth/logout` | — | retires this browser session, clears the `sm_auth` cookie and the session |
| `POST /api/users/auth/register` | `UserCreate` | gated by `users.allow_signup`; rate-limited |
| `POST /api/users/auth/forgot-password` | `PasswordReset` | rate-limited |
| `POST /api/users/auth/reset-password` | `{token, password}` | |
| `POST /api/users/auth/request-verify-token` | `RequestVerifyToken` | rate-limited |
| `POST /api/users/auth/verify` | `VerifyRequest` | |
| `POST /api/users/auth/accept-invite` | `AcceptInviteRequest` | sets password + signs the user in |
| `POST /api/users/auth/demo/{role}` | — | one-click sign-in as a shared demo account (`role` ∈ `admin`, `user`); `404` unless that account is configured; rate-limited per role — see [Demo mode](#demo-mode-hosting-a-showcase-instance) |
| `POST /api/users/auth/token` | `TokenRequest` (email + password) | bearer login for mobile / API clients → `{access_token, refresh_token, token_type, expires_in}`; `401` for bad credentials and external/SSO users; `429` + `Retry-After` while locked — see [Login lockout](#login-lockout) |
| `POST /api/users/auth/token/refresh` | `RefreshRequest` (refresh_token) | rotates a refresh token into a new pair (old one revoked atomically; reuse of a revoked token revokes its family) |
| `DELETE /api/users/auth/token` | `RefreshRequest` (refresh_token) | revokes a refresh token (idempotent) |
| `GET /api/users/auth/{provider}/login` | — | OAuth: redirect to the IdP (`provider` ∈ configured set) |
| `GET /api/users/auth/{provider}/callback` | — | OAuth: completes sign-in, sets the auth cookie and redirects with 303 to the saved safe deep link or `host.login_redirect_url` |

### Self-service endpoints

| Method + path | Body / response | Permission |
|---|---|---|
| `GET /api/users/me` | → `UserRead` | active user |
| `PATCH /api/users/me` | `SelfProfileUpdate` → `UserRead` | active user |

### Admin endpoints (`users.manage`)

| Method + path | Body / response |
|---|---|
| `GET /api/users/admin` | `?q=&status=&role=&verified=&sort=&order=&page=&per_page=` → `list[UserListItem]` |
| `POST /api/users/admin` | `UserAdminCreate` → `UserListItem` (201) — active+verified user with an admin-set password |
| `POST /api/users/admin/invite` | `UserInvite` → `UserListItem` (201) |
| `PATCH /api/users/admin/{user_id}` | `UserDetailsUpdate` → `UserListItem` — edit email + full name |
| `DELETE /api/users/admin/{user_id}` | → `204` (hard delete; an admin cannot delete their own account → `400`) |
| `PATCH /api/users/admin/{user_id}/disable` | → `UserListItem` |
| `PATCH /api/users/admin/{user_id}/enable` | → `UserListItem` |
| `PATCH /api/users/admin/{user_id}/unlock` | → `UserListItem` — lifts a [login lockout](#login-lockout) and clears the failure count (audited) |
| `PUT /api/users/admin/{user_id}/roles` | `RoleAssignment` → `UserListItem` (`422` for an unknown role) |
| `PATCH /api/users/admin/{user_id}/verify` | → `UserListItem` (mark verified; idempotent) |
| `POST /api/users/admin/{user_id}/reset-password-link` | → `PasswordResetLink` (`409` for external/SSO users) |

`POST /api/users/admin` creates an **active + verified** user directly — no invite email, no verification flow; the admin sets the password. It returns `409` if the email is already taken, `422` for request-schema validation errors, and `400` when a password fails the password policy (with an `X-Error-Field: password` response header and the policy reason in `detail`). The matching admin UI (Create form, Edit details card, and a delete "danger zone") lives under `/admin/users/` — see [View routes](#view-routes) and [Inertia pages](#inertia-pages).

### View routes

Public:

- `GET /users/login` → `Users/Login` (shows dev-account buttons in dev)
- `POST /users/logout` → 303 redirect, retires this browser session and clears cookies
- `GET /users/register` → `Users/Register` (404 if signup disabled)
- `GET /users/forgot-password` → `Users/ForgotPassword`
- `GET /users/reset-password` → `Users/ResetPassword`
- `GET /users/verify` → `Users/VerifyEmail`
- `GET /users/invite/accept` → `Users/AcceptInvite`

Authenticated:

- `GET /users/me` → `Users/Profile`
- `PATCH /users/me` → form action (redirects)

Admin (`users.manage`) — served from the module's `admin_view_prefix`, `/admin/users`:

- `GET /admin/users/` → `Users/Users/Index`
- `GET /admin/users/add` → `Users/Users/AddPeople` — one form for both flows; `?mode=create|invite` picks which
- `GET /admin/users/{user_id}` → `Users/Users/Edit`
- `DELETE /admin/users/{user_id}/linked-sign-ins/{oauth_account_id}` → 303 back to Edit; requires `users.manage` and the session CSRF token, removes only the owned OAuth link (404 otherwise)

The separate Create and Invite pages merged into `AddPeople`. Their old paths survive as 307 redirects carrying the mode: `GET /admin/users/invite` → `/admin/users/add?mode=invite`, and `GET /admin/users/create` → `/admin/users/add?mode=create`.

These pages live under `/admin/users`. The `/api/users/admin/*` endpoints below are a separate contract and did **not** move.

## Public contracts

```python
from users.contracts.schemas import (
    UserRead,
    UserCreate,
    UserUpdate,
    UserInvite,
    UserAdminCreate,
    UserDetailsUpdate,
    UserListItem,
    RoleListItem,
    RoleAssignment,
    AcceptInviteRequest,
    PasswordResetLink,
    SelfProfileUpdate,
)
from users.contracts.events import (
    UserRegistered,
    UserInvited,
    UserCreated,
    UserDeleted,
    UserDisabled,
    UserLoggedOut,
    RoleAssigned,
)
```

| Class | Purpose |
|---|---|
| `UserRead` | `id`, `email`, `is_active`, `is_superuser`, `is_verified`, `is_external`, `full_name`, `tenant_id`, `disabled_at`, `last_login_at`. |
| `UserAdminCreate` | Admin create-user input: `email`, `password`, `full_name`, `role_names`. |
| `UserDetailsUpdate` | Admin edit input: `email`, `full_name`. |
| `UserListItem` | Admin list row; adds `is_external`, `created_at`, `roles`. |
| `RoleListItem` | `id`, `name`, `description`, `user_count`. |
| `UserRegistered`, `UserInvited`, `UserCreated`, `UserDeleted`, `UserDisabled`, `UserLoggedOut`, `RoleAssigned` | Events — see [Events](#events). |

Other modules read accounts through the [user directory](/framework/user-directory),
which this module installs as `users.core.directory.UsersDirectory` in
`register_settings`; they should not import `users.models`. The one table read
directly is `Role`, re-exported as `users.contracts.roles.Role` for the
permissions role pages. The edit page's *Recent activity* card reads the core
[activity feed](/framework/user-directory#activity-feed) rather than importing
`audit_log`.

## Models

`User` (table `users_user`)

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` | PK |
| `email` | `str` | unique, indexed; unique functional index on `lower(email)` |
| `hashed_password` | `str \| None` | **nullable** — external (SSO) users have no local password (see [External / SSO users](#external-sso-users)) |
| `is_active` / `is_superuser` / `is_verified` | `bool` | |
| `is_external` | `bool` | `True` for users provisioned via an external IdP; default `False` (`server_default false`) |
| `full_name` | `str \| None` | |
| `tenant_id` | `str \| None` | indexed; only set when multi-tenant |
| `disabled_at` | `datetime \| None` | |
| `last_login_at` | `datetime \| None` | indexed |
| `failed_login_count` | `int` | failed password logins in the current window; `server_default 0`; not audited |
| `last_failed_login_at` | `datetime \| None` | when the window's last failure happened; not audited |
| `locked_until` | `datetime \| None` | set while a [login lockout](#login-lockout) holds; audited |
| `roles` | relationship → `Role` via `UserRole` | eagerly loaded by `AuthMiddleware` |

`Role` (table `users_role`) — `id`, `name` (unique, indexed), `description`.

`UserRole` (table `users_user_role`) — composite-PK join table with `assigned_at`, `assigned_by`. The `(user_id, role_id)` PK is user-id-first; a separate index covers reverse lookups by `role_id`.

`UserAccessToken` (table `users_access_token`) — bearer API tokens, stored as SHA-256 digests (the secret is shown once at login); resolved by `UsersAuthProvider` on `Authorization: Bearer` requests (sessions remain the primary browser auth).

`OAuthAccount` (table `users_oauth_account`) — linked OAuth/OIDC accounts: `oauth_name`, `account_id`, `account_email`, `access_token`, `refresh_token`, `expires_at`, plus the IdP profile refreshed on each sign-in (#877): `subject`, `username`, `display_name`, `extra`, `last_sign_in_at`.

`RefreshToken` (table `users_refresh_token`) — opaque refresh tokens for the bearer flow: `token` (PK, SHA-256 digest of the secret), `family_id` (rotation lineage; presenting an already-revoked token revokes the whole family), `user_id`, `created_at`, `expires_at`, `revoked_at`.

Two pre-seeded roles get fixed UUIDs so other modules can reference them safely:

| Role | UUID | Default permissions |
|---|---|---|
| `admin` | `00000000-0000-0000-0000-000000000001` | implicitly all (admin bypass in `RequiresPermission`) |
| `user` | `00000000-0000-0000-0000-000000000002` | `users.self.profile`, `file_storage.{upload,download,delete}` |

Startup also creates a row for every other role a module maps with `registry.map_role(...)`; see [Defining your own roles](/framework/permissions#defining-your-own-roles).

## Settings

DB-backed via `register_module_settings`. Password-reset and email-verification
signing keys are derived from the resolved host root key with HKDF-SHA256 and
distinct purpose labels. No separate secret configuration is required. The keys
live in runtime state rather than editable DB settings.

Request a new link if the previous one was signed with a legacy token secret.

Edit the remaining settings under Users at `/admin/settings/`:

| Field | Default |
|---|---|
| `allow_signup` | `False` |
| `signup_default_role` | `"user"` — existing role for local self-signup and OAuth signups under `allow_signup` (when the provider is not in `oauth_signup_providers`); blank or a missing role grants none |
| `require_verification` | `True` |
| `reset_password_token_lifetime_seconds` | `3600` |
| `verification_token_lifetime_seconds` | `604_800` (7 days) |
| `bearer_token_lifetime_seconds` | `900` (15 min) |
| `refresh_token_lifetime_seconds` | `2_592_000` (30 days) |
| `refresh_token_family_max_age_days` | `90` (≥ 1) — absolute age from the first token; requires a new login after expiry |
| `cookie_name` | `"sm_auth"` |
| `cookie_max_age_seconds` | `1_209_600` (14 days) |
| `cookie_samesite` | `"lax"` |
| `base_url` | `""` — inherit `host.public_base_url`; an explicit users origin wins. Accepts blank or an absolute HTTP(S) URL without credentials, query strings or fragments, up to 2,083 characters after trimming; path prefixes are preserved and saves persist the trimmed string. Invalid saves return a field-level 422; invalid stored values are logged and ignored without deleting their rows. When both are blank, account emails can use an allowlisted request origin; otherwise copied links remain relative and account emails are skipped with an ERROR log naming `host.public_base_url` / `SM_PUBLIC_BASE_URL`. Public reset and verification responses remain unchanged. |
| `mail_template_dirs` | `[]` — ordered absolute template directories, restart required; see [Overriding auth email templates](#overriding-auth-email-templates) |
| `login_rate_limit_failures` | `5` — failures from one IP for one username before that source is throttled for the window |
| `login_rate_limit_window_seconds` | `300` — the window for both lockout tiers |
| `login_rate_limit_cooldown_seconds` | `900` — how long an account lock lasts |
| `login_lockout_account_failures` | `10` (≥ 1) — failures for one account, from anywhere, before it locks |
| `auth_rate_limit_attempts` | `10` |
| `auth_rate_limit_window_seconds` | `300` |
| `demo_mode` | `False` — see [Demo mode](#demo-mode-hosting-a-showcase-instance) |
| `demo_admin_email` | `"demo-admin@example.com"` — blank to stop offering the admin demo |
| `demo_user_email` | `"demo-user@example.com"` — blank to stop offering the standard-user demo |
| `demo_admin_password` / `demo_user_password` | `""` (a random one is generated, so the account is reachable only through its button) |
| `demo_read_only` | `True` |
| `oauth_google_client_id` / `oauth_google_client_secret` | `""` — Google OAuth |
| `oauth_github_client_id` / `oauth_github_client_secret` | `""` — GitHub OAuth |
| `oauth_microsoft_client_id` / `oauth_microsoft_client_secret` / `oauth_microsoft_tenant` / `oauth_microsoft_display_name` | `""` / `""` / `"common"` / `"Microsoft"` — Microsoft (Entra ID); `oauth_microsoft_display_name` sets the sign-in button label |
| `oauth_microsoft_trust_tenant_upn` | `False` — treat a member's UPN (the `upn` claim, else `preferred_username`) as a verified email; only with a tenant GUID (see [Signing in pre-approved staff with Microsoft](#signing-in-pre-approved-staff-with-microsoft)) |
| `oauth_microsoft_discovery_url` | `""` — development/testing only: take Microsoft's endpoints from this discovery document, for a local IdP (see [Microsoft sign-in without Entra](#microsoft-sign-in-without-entra-development)) |
| `oauth_signup_providers` / `oauth_signup_default_role` | `[]` / `""` — providers that create accounts on first sign-in with `allow_signup` off, and the role those accounts get (see [Provisioning accounts through SSO](#provisioning-accounts-through-sso)) |
| `oauth_trusted_email_domains` | `{}` — per provider, domains whose addresses count as verified; `microsoft` and `oidc` only (see [Trusted email domains](#trusted-email-domains)) |
| `oauth_sync_profile` | `False` — update `full_name` from the IdP's display name on every sign-in, not only when the account is created |
| `oauth_oidc_client_id` / `oauth_oidc_client_secret` / `oauth_oidc_discovery_url` / `oauth_oidc_display_name` / `oauth_oidc_associate_by_email` | `""` / `""` / `""` / `"OIDC"` / `True` — generic OIDC (uses S256 PKCE, nonce, JWKS-validated ID token, and issuer-scoped `(oauth_name, issuer, account_id)` linking; turn `oauth_oidc_associate_by_email` off to disable email-based linking) |
| `oauth_oidc_allowed_issuers` | `[]` — exact validated ID-token issuers allowed to sign in; empty adds no issuer restriction |
| `oauth_oidc_trust_email_from_issuer` | `False` — trust email from an allowed issuer without `email_verified`; requires a non-empty issuer list and single-tenant Entra GUIDs (see [Entra through generic OIDC](#entra-through-generic-oidc)) |
| `oauth_oidc_entra_require_member_claim` | `False` — require `acct=0` in ID tokens from allowed Entra issuers; missing or non-member claims follow the guest rejection policy (see [Entra through generic OIDC](#entra-through-generic-oidc)) |

Password reset, verification and invitation emails use `users.base_url` first,
then `host.public_base_url` (including `SM_PUBLIC_BASE_URL`), then the resolved
request origin if it matches `host.forwarded_host_allowlist`. HTTPS is
eligible. HTTP requires a trusted proxy peer that explicitly forwards
`X-Forwarded-Proto: http`, or an allowlisted loopback host
(`localhost`, its subdomains, `127.0.0.0/8` or `[::1]`). Sends without a request require a
configured origin. The trusted proxy peer is recognised by the framework's
`host.trusted_proxy` handling; if Uvicorn itself runs with `--proxy-headers`
it replaces the peer address first, so plain-HTTP links behind a proxy are
skipped (HTTPS is unaffected). A custom `TemplatedMailer` subclass whose send
methods keep the original signature never receives a request origin. If no
origin qualifies, delivery is skipped with an ERROR
log. Public reset and verification responses remain generic. Copied links stay
relative when both configured origins are blank. See the
[shared host policy](/framework/settings#shared-host-policy) for allowlist
matching and proxy handling.

### Pre-creating OAuth-linked users (`ensure_oauth_user`)

Modules or migration scripts that import users before their first OAuth/OIDC sign-in can call `users.contracts.ensure_oauth_user(session, oauth_name, account_id, *, issuer=None, username=None, full_name=None, email=None, user_id=None) -> UUID`. The call is idempotent, allows `email=None` (no placeholder address needed — `User.email` is nullable with uniqueness enforced on non-null `lower(email)`), and flushes inside a savepoint. When the user later signs in with a verified IdP email claim while `User.email` is still `None`, the email is backfilled automatically.

## Permissions

| Code | Purpose |
|---|---|
| `users.manage` | admin: list / invite / disable / role-assign |
| `users.self.profile` | edit own profile (granted to `user` role) |

`users.manage` also unlocks account *names* in the audit log's entity column: the module registers its audit link with `label_permission="users.manage"`, so a reader holding only `audit_log.view` sees the id of an edited account rather than its display name or email. See [audit_log](/modules/audit_log) § Entity and actor names.

## Menu

| Label | URL | Icon | Section | Group | Order | Roles |
|---|---|---|---|---|---|---|
| `Users` | `/admin/users/` | `users` | `ADMIN_SIDEBAR` | `Access` | `100` | `["admin"]` |
| `Profile` | `/users/me` | `user` | `USER_DROPDOWN` | — | `990` | _logged-in_ |
| `Logout` | `/users/logout` (POST) | `log-out` | `USER_DROPDOWN` | — | `999` | _logged-in_ |

## Performance

Password hashing and verification for local login, account creation (including
registration and bulk invitations), password changes and reset fingerprints run
in worker threads. Database operations, password policy and lifecycle hooks stay
on the event loop; password resets still revoke credentials atomically.

Admin user state totals and role options (including membership counts) are
cached per worker for 30 seconds. A committed transaction that wrote a user,
role or membership through the ORM evicts this worker's entry. Other workers
hear about a change only through an explicit `users.admin_summary` publish from
the admin service's write paths (create, invite, delete, disable, enable, mark
verified, set roles), sent once after the commit and never on rollback. Other
writes (logins, failed-login counters, password changes, session revocations,
role edits made outside the users admin service) publish nothing, so another
worker may show old totals until the 30-second TTL expires; the same holds
without the Redis invalidation transport or when a message is lost.
These summaries do not control permissions. Filtered user rows and pagination
counts remain live queries. The accepted contains-search scan is unchanged.
See [Users performance measurements](../perf/2026-11-05-users.md) for the local
before/after results and reproduction command.

## Password reset and credential revocation

A successful password reset, including one reached through an admin-generated
reset link, signs the account out everywhere: it increments `session_version`,
revokes all refresh tokens, and deletes all access-token rows (#686). Old browser
sessions return to login; old access and refresh tokens receive `401`. Session
counter caches are invalidated only after the revocation commits.

Password changes and sign-out-everywhere use the same revocation. A password
change reissues the calling browser's cookie so that browser remains signed in;
a password reset and sign-out-everywhere preserve no existing credentials.
The self-service password change flushes the new hash and credential revocation
in one transaction (#730): a failed revocation rolls the password change back.

Email login identities are case-insensitive. New registrations, admin email
edits, `smpy users create-admin` and the demo seeder store lowercase emails; an
admin edit that loses a race answers as a duplicate email. A unique expression index on `lower(email)` prevents concurrent
case-variant registrations; the losing signup returns the usual duplicate-account
error (#731). Migration `e731a1b2c3d4` replaces the nonunique index. If existing
accounts have conflicting emails, both the migration and the users data
compatibility check refuse the upgrade/boot (outside development) and report how
many addresses conflict, masked (`a***@example.com`, at most 20) because the message
lands in logs, together with the query that lists the full rows:

```sql
SELECT id, email FROM users_user WHERE lower(email) IN
  (SELECT lower(email) FROM users_user GROUP BY lower(email) HAVING count(*) > 1);
```

Assign distinct addresses to those accounts before retrying;
no accounts are automatically merged or deleted. Hosts with their own migration
history must also replace `ix_users_user_email_lower` after resolving conflicts:
use a full unique index on `lower(email)` when targeting `0.0.43`–`0.0.50`, or a
partial unique index (`WHERE email IS NOT NULL`, reference revision
`d3e9a5b7c124`) when targeting `0.0.51+` — call
`recreate_user_email_lower_index(op, partial=...)` from
`users.contracts.migrations` (`simple_module_users >= 0.0.52`) or use inline
`op.drop_index` + `op.create_index` ops on older pins. See
[Schema changes Alembic autogenerate misses](../database/migrations.md#schema-changes-alembic-autogenerate-misses).

Both browser and bearer password logins run verification and dummy password work
in worker threads so unrelated requests can continue during hashing (#737).

## Events

| Event | Fields | Fired |
|---|---|---|
| `UserRegistered` | `user_id`, `email` | on signup |
| `UserInvited` | `user_id`, `email`, `invited_by` | on admin invite |
| `UserCreated` | `user_id`, `email`, `created_by` | on admin create (`POST /api/users/admin`) |
| `UserDeleted` | `user_id` | on admin delete; durable (outbox, or inline in the request transaction). Defined in `simple_module_core.user_events` so modules subscribe without depending on `users` |
| `UserDisabled` | `user_id` | on admin disable |
| `UserLoggedOut` | `user_id`, `email` | after validated browser-session logout through the browser or API endpoint, including sessions established through OAuth |
| `RoleAssigned` | `user_id`, `role_name` | once per role on `PUT /admin/{user_id}/roles` |

`UserLoggedOut` is an in-process event defined in `simple_module_core.user_events`
and re-exported from `users.contracts.events`. Users validates the browser session
independently of any Authorization bearer token. The event identifies the session's
account even when the header identifies a different user; a bearer token without a
valid browser session publishes no event. Users publishes the account ID as a UUID
after the session revocation transaction finalizes. Subscriber
failures are logged and logout still succeeds. Delivery is not exactly-once:
two logout requests racing on the same session can each publish the event, so
make subscribers idempotent (releasing a per-user reservation twice is harmless).

Single admin create/invite publishes `UserCreated` / `UserInvited` through the
transactional admin-event helper: durable handlers use the request transaction
(or outbox), and ordinary subscribers run only after commit. Invitation and
request-less registration verification emails also wait for successful request
finalization. A failed final commit discards those emails and ordinary event
callbacks (#692, #627). Post-commit delivery failures are logged and do not
undo the committed account; these callbacks do not retry mail delivery.

## CLI

- `smpy users create-admin --email <e> [--password <p>] [--full-name <name>] [--force]` — creates (or, with `--force`, updates) an admin user. `--password` is prompted for (hidden) when omitted. Idempotent: re-running with the same email is a no-op without `--force`.

```bash
uv run smpy users create-admin --email admin@example.com
```

Programmatically:

```python
from users.core.bootstrap import create_admin

result = await create_admin(db, email="admin@example.com", password="...")
# result.user, result.created -> bool
```

## Bootstrap (the first admin)

Two paths to seed the first admin:

1. **CLI** — `smpy users create-admin ...`.
2. **Env vars** — set `SM_USERS_BOOTSTRAP_EMAIL` + `SM_USERS_BOOTSTRAP_PASSWORD` before first `make dev`. `bootstrap_admin_from_env(app)` runs at startup and creates the admin if the `users_user` table is empty. Optionally seed a non-admin too via `SM_USERS_BOOTSTRAP_USER_EMAIL` + `SM_USERS_BOOTSTRAP_USER_PASSWORD`.

In development, `/users/login` includes bootstrap credentials in `dev_accounts`
for click-to-fill buttons only for loopback clients: `127.0.0.0/8`, `::1`,
or IPv4-mapped loopback addresses. The check uses the ASGI client address after
the framework's proxy handling. Any `Forwarded`, `X-Real-IP`, or `X-Forwarded-*`
header (even empty or containing a loopback address), a missing or invalid
client address, or any non-development environment leaves `dev_accounts`
empty. This applies to both HTML page props and `X-Inertia` JSON responses.
Partial reloads always replace this prop, clearing previously received
accounts when the request is no longer eligible. Login responses use
`Cache-Control: private, no-store`; the buttons are hidden when accounts are
absent or empty (#1229).

A local reverse proxy must preserve a forwarding header: without one, a
proxy or tunnel presenting a loopback client address is indistinguishable
from a local browser.

## Demo mode (hosting a showcase instance)

Turn `demo_mode` on and the sign-in card grows a button per demo account.
One click signs the visitor straight in — no email, no password, no signup.

```
users.demo_mode         = true
users.demo_admin_email  = demo-admin@example.com
users.demo_user_email   = demo-user@example.com
users.demo_read_only    = true       # default; leave it on
```

Set these under Users at `/admin/settings/`, or seed them in the settings store
before first boot. Changes apply live — the `SettingsReloaded` handler re-seeds
the accounts and refreshes the cached ids, so there is no restart.

### Two accounts, not one

An **administrator** and an ordinary **standard user**, because the two halves
of the app look nothing alike. The admin surface — users, roles, settings,
modules, audit history — is what the framework is *for*, and a visitor who
only ever sees the end-user app never meets it. One who only ever sees
`/admin/*` never meets the app you actually build for people. Offering both,
and letting someone switch between them without signing out, is what makes a
showcase instance answer "what is this?" in one visit.

Each is independently switchable: blank an email and that button disappears
*and* its route starts answering 404 — the offer and the endpoint come from
the same resolution, so hiding a button never leaves a live way in behind it.
Blank both and `demo_mode` has nothing to turn on (logged, since you plainly
meant something by switching it on).

### What it does

- **Seeds the accounts** on every boot and every settings reload
  (`users.demo.ensure_demo_users`). Idempotent, and it *reconciles*: the admin
  row carries `is_superuser` and the `admin` role, the user row carries
  neither, and repointing an email from one to the other demotes the row
  rather than leaving the old grant in place. One account failing to seed does
  not withdraw the other.
- **Never sends a password to the browser.** Each button posts to
  `POST /api/users/auth/demo/{role}` with an empty body and the server
  resolves the account itself. This is the difference between demo mode and
  the dev quick-login buttons, which paste real credentials into the form and
  are therefore development-only. Leave a `demo_*_password` blank and that
  account is seeded with a random secret nobody — including you — can type;
  set one only if you also intend to publish the credentials (for an API
  demo, say).
- **Refuses writes** while `demo_read_only` is on.
  `DemoReadOnlyMiddleware` rejects every unsafe HTTP method from either demo
  session with `403 {"detail": "DEMO_READ_ONLY"}`, except signing out, the
  demo sign-in routes themselves — switching between the two accounts is the
  point of having two, so it must not require a sign-out — and any route or
  predicate explicitly registered on the demo write allowlist (below). Inertia
  requests get the protocol's `409` + `X-Inertia-Location` instead, so a
  blocked save re-renders the page rather than throwing up an error modal.
- **Says so.** `DemoBanner` renders a standing bar in every app shell, driven
  by the `demo` shared prop. It is **per session**, not per install — you,
  signed in to your own account on the same instance, do not see it, and your
  writes are not touched.

### Allowing specific writes in a read-only demo

Hosts or modules that want an interactive sandbox (for example, letting
visitors annotate one sandbox campaign while admin and settings stay read-only)
can register opt-in rules via `users.contracts` inside `customize(app)` or any
module lifecycle hook that runs after `UsersModule.register_settings`:

```python
from users.contracts import allow_demo_write, allow_demo_write_predicate


def customize(app):
    # Static method + full-path regex against the app-relative route path.
    # Use "*" to allow every unsafe method on the matching path.
    allow_demo_write(app, "POST", r"/api/sandbox/demo-[0-9]+")

    # Sync or async predicate(request, principal) -> bool.
    # Runs after authentication, TenantMiddleware (when enabled), and
    # RateLimitMiddleware, with request.path_params and
    # request.state.demo_route_path populated for the matched route.
    async def allow_sandbox_campaign(request, principal) -> bool:
        return (
            request.method == "POST"
            and request.state.demo_route_path == "/api/campaigns/sandbox/annotate"
            and request.path_params.get("slug") == "sandbox"
        )

    allow_demo_write_predicate(app, allow_sandbox_campaign)
```

Allowlist rules use `Pattern.fullmatch` against the app-relative route path
(with dot-segment traversal paths always rejected). Route regex rules and
predicates compose as a union (OR): a matching route regex permits the write
before predicates run, so do not register a broad regex on a path you want to
narrow with a predicate. Predicates receive a metadata-only `Request` (method,
headers, query parameters, matched `request.path_params`, and
`request.state.demo_route_path`, without an ASGI receive channel — do not call
`await request.body()` or `await request.json()`). When `multi_tenant` or
`default_tenant` is enabled, `TenantMiddleware` has also bound
`current_tenant_id` and `request.state.tenant_id`; use
`getattr(request.state, "tenant_id", None)` in predicates that must run on both
single-tenant and multi-tenant hosts (and if you mount a separate ASGI sub-app
with its own tenant middleware, enforce tenant-scoped demo policy inside that
sub-app). Signed-in demo requests are unlimited by default, so configure
`rate_limit_authenticated` or a route rule via `register_rate_limits` if your
predicate queries the database. Allowing a write only lifts the demo read-only
refusal — normal authentication, role, and permission checks still apply to the
request.

### `demo_read_only = false`

With an admin demo configured, this hands anyone who can reach your sign-in
page a writable superuser: the settings editor (including the SMTP password
and OAuth client secrets), the user table, and maintenance mode. It is allowed
— an instance whose database is rebuilt on a timer has a legitimate reason to
want a writable demo — but it logs `users.demo.writable_admin` at WARNING on
every settings load. Do not run it against a database you care about. Blanking
`demo_admin_email` is the way to have a writable demo without that exposure.

### Limits worth knowing

- The accounts are **shared**. Two visitors exploring the same one at once see
  each other's state, and with `demo_read_only = false` they can overwrite
  each other. Periodically resetting the database is the only real answer.
- `demo_read_only` matches on the **session** — the stamp a demo endpoint
  writes, or a session whose `user_id` is one of the demo accounts'. A bearer
  token is not covered directly, but minting one is itself a `POST`, so a
  read-only demo cannot get hold of one.
- The guard deliberately does **not** consult `demo_mode`. Switching demo mode
  off withdraws the *offer* — it does not retract the sessions already handed
  out, and promoting those live cookies to writable superusers on the way out
  would be the opposite of what "turn the demo off" means. A stamped session
  stays read-only (and keeps its banner) until it signs out or lapses. To end
  the sessions themselves, disable the demo rows in the user editor; a
  reconcile will not re-enable them.
- Signing in with real credentials (`POST /api/users/auth/login`) is allowed
  from a demo session — it is how you *stop* being the demo, it takes a real
  password, and the rate limiter still applies. Every non-demo sign-in clears
  the stamp, so a browser that once held a demo session is never locked out of
  the ordinary login.
- Each role's endpoint has its own `auth_rate_limit_*` budget (the limiter
  keys on path + client IP), so a bot hammering one cannot lock a visitor out
  of the other. Each click mints a session row, so a demo instance under real
  traffic may want the budget raised.
- The demo **admin satisfies the first-run setup gate** — a local account
  exists, so `/setup` never appears. Seed your own admin first
  (`smpy users create-admin`, or the `SM_USERS_BOOTSTRAP_*` vars), because a
  read-only demo session cannot complete the wizard.

## Login lockout

Both password logins — `POST /api/users/auth/login` and `POST /api/users/auth/token` — go through `users.auth_local.lockout` (GH #530). Each attempt **takes a slot before its password is checked** and a correct password gives it back, so checking for a free slot and taking it are one step: a parallel burst cannot get more password tries than the threshold. An unverified-email `400` gives its slot back too — it is not a failure.

- **Account lock (database).** A conditional, atomic `UPDATE … RETURNING` on `users_user.failed_login_count` takes the slot. The count restarts at 1 when the previous attempt is older than `login_rate_limit_window_seconds`. Every worker shares that count. The attempt that takes the last of `login_lockout_account_failures` (default 10) slots and fails sets `locked_until` to now + `login_rate_limit_cooldown_seconds` through the ORM, so the audit log records the lock, and is itself answered `429`. While it holds, every password login for the account answers `429` — the correct password included. A success clears the count but never `locked_until`.
- **Source throttle (host rate-limit store).** `login:ip:<ip>:<username>` admits `login_rate_limit_failures` (default 5) attempts per window; a correct password clears it.
- **Unknown usernames.** A username with **no** account goes through the same account rules on the store — `login:acct:<username>` on a sliding window that matches the row's restart rule, `login:acct-lock:<username>` for the cooldown — so it trips on the same attempt, answers with the same status, detail and `Retry-After`, and stays locked for as long. The unknown path still spends a password hash, as fastapi-users already does.

The store is the host's `app.state.sm.rate_limit_store` — Redis when `SM_REDIS_URL` is set, per-worker counters otherwise (see [Request guards](../framework/request-guards.md#storage)). Without Redis and with more than one worker, an unknown username's counters are per worker (and do not survive a restart) while an account's are not, so that deployment shape can still tell the two apart; run Redis with several workers.

The refusal is always `429 {"detail": "Too many attempts — try again later"}` with a `Retry-After` header. The login page shows its "too many attempts" message for it.

Admins see a **locked** badge on the users list and a "Locked until" row with an **Unlock** button on the edit page, backed by `PATCH /api/users/admin/{user_id}/unlock`. Unlocking is an ORM write and is audited; the failure counters are excluded from audit diffs so failed attempts do not flood the log.

The account default is 10 rather than 5 because anyone who knows an address could otherwise lock its owner out from any network; the per-source throttle still stops a single source after 5. OAuth, Keycloak and invite-link sign-ins involve no password and are not counted. The stock fastapi-users router (`/api/users/auth-inner/*`) is not mounted.

A successful password reset (`POST /api/users/auth/reset-password`, from the emailed link or an admin's reset link) also lifts the lock and clears the failure count: proving control of the mailbox is the standard way out of a lockout. Like an admin unlock it is an ORM write, so the audit log records it. The per-source throttle keys are left to expire, since they are keyed by an address the reset request does not know.

Trade-offs to know about:

- **Anyone can lock a known address.** The lock holds against the right password, so whoever knows an account's email can keep its owner out of password login for the cooldown, from any network. This is mitigated by the threshold of 10, by the per-source throttle (one source gets 5), by admin unlock, and by password reset now lifting the lock; OAuth/Keycloak sign-in is unaffected.
- **A dead request still counts.** An attempt takes its slot before the password is checked; if the request dies (client disconnect, worker crash) after taking it and before settling, the slot stays counted until the window passes. If it held the last slot, the account answers `429` until `login_rate_limit_window_seconds` after that attempt — no `locked_until` is written, since only a settled failure writes it.
- **Without Redis, entries can be evicted.** The in-process store caps its key count and evicts under that pressure, so a flood of distinct usernames can drop an unknown username's lock or a source's throttle early. Account locks live on the row and are unaffected. Set `SM_REDIS_URL` in production.
- Login values longer than an address can be (254 characters) are hashed before they become store keys, so a large request body cannot park a large key in Redis.

## Mailer

`mailer/` ships one implementation of the `Mailer` protocol, `TemplatedMailer`. It renders the verify / reset / invite templates (bundled, or [overridden by the host](#overriding-auth-email-templates)) and sends each as a `MailMessage` through the framework mail sender (`simple_module_core.mailer.mail.current_mail_sender()`), looked up at send time. The transport (SMTP or console), its credentials and the `mail.mailer` health check belong to the [`mail` module](./mail.md); the former `mailer` and `smtp_*` users settings no longer exist.

Bulk invite failures return a known, safe reason for an existing account and a
generic retry message for unexpected errors (#698). SQL statements, parameters
and backend exception messages stay in the application log.

`delivers_email` reflects the installed sender, so screens that need to hand the one-time link back (reset-sent card, add people, resend and bulk invite) do so whenever the sender only logs. `build_mailer(settings)` returns the `TemplatedMailer`; a third-party `Mailer` can still be assigned to `app.state.users.mailer`.

### Overriding auth email templates

Set the DB-backed Users setting `mail_template_dirs` to an ordered list of
absolute directory paths, for example `["/app/email-templates/build"]` (#712).
It defaults to an empty list and has no environment variable. Restart every
application worker after changing it. Startup skips, with a warning, relative paths,
missing directories and paths that refer to files, so a typo cannot stop the app
from booting. These directories contain trusted
deployment code and must never come from request input. Templates render in
Jinja's sandbox, so a file dropped into a listed directory cannot run Python.

The mailer searches the configured directories in order, then its bundled
templates, independently for each file:

| Email | Required text template | Optional HTML template | Context |
|---|---|---|---|
| Verification | `verify_email.txt` | `verify_email.html` | `app_name`, `link` |
| Password reset | `reset_password.txt` | `reset_password.html` | `app_name`, `link` |
| Invitation | `invite.txt` | `invite.html` | `app_name`, `link`, `invited_by_name`, `message` |

An HTML-only override keeps the bundled text alternative. Both parts receive
the same context; branding is read live, and the invitation message is trimmed
(`None` when blank). HTML escapes interpolated values automatically; text
remains unescaped. A missing HTML template sends text only. Invalid templates,
missing includes and other rendering errors propagate and prevent delivery.
Subjects, links, transport selection and email localization are unchanged.

Hosts can supply compiled HTML from tools such as MJML; the framework does not
compile it. Code constructing a mailer directly can pass the keyword-only
`template_dirs` argument to `TemplatedMailer(base_url, ..., template_dirs=...)`
or `build_mailer(settings, ..., template_dirs=...)`, using strings or `Path`
objects. Startup passes `settings.mail_template_dirs` explicitly. Each mailer
owns its template environment, so one application's overrides cannot affect
another's.

## OAuth providers

OAuth/OIDC sign-in is **DB-settings-driven**: a provider is enabled simply by setting its `client_id` + `client_secret` (and, for generic OIDC, a discovery URL) in the settings UI under Users at `/admin/settings/`. No code change or restart — `register_event_handlers` rebuilds the client cache (`app.state.users.oauth_clients`) on the `SettingsReloaded` event, so changes take effect live. Providers with no credentials are silently skipped.

Built-in provider keys (the `{provider}` URL segment):

| Provider | Key | Notes |
|---|---|---|
| Google | `google` | |
| GitHub | `github` | |
| Microsoft (Entra ID) | `microsoft` | OpenID Connect with PKCE and a nonce; identity from the validated ID token (see below). `oauth_microsoft_tenant`: `"common"` (any account), `"organizations"` (work/school), `"consumers"` (personal), or a tenant GUID |
| Generic OIDC | `oidc` | any provider exposing a discovery URL (Keycloak, Authentik, Auth0, Zitadel, …); discovery failure logs a warning and retries on demand without breaking boot |

If generic OIDC discovery fails at startup, the configured sign-in button stays
visible. Login requests retry discovery after 30 seconds; repeated failures
double the delay up to 10 minutes, measured with a monotonic clock. Each worker
keeps its own backoff, and concurrent login requests share a discovery attempt.
Cancelling a request leaves the shared discovery running for other callers.
Discovery is retried on demand, without a background timer. Once discovery
succeeds, that worker uses the recovered provider without a restart. Until then
API callers receive HTTP 503 (`OAUTH_PROVIDER_UNAVAILABLE`); browser clicks return to the login page
with the existing sign-in failure message. Startup logs one warning naming the
discovery URL, with credentials, query strings and fragments omitted. Saving
Users settings rebuilds the provider immediately and resets its backoff (#1226).

A single dispatcher pair (`/api/users/auth/{provider}/login` + `/callback`) serves every provider; the client is resolved per request from the cache. The `/callback` returns a 303 redirect (not the stock fastapi-users 204) so Inertia lands on a real page, with the auth cookie attached. Find-or-create + email association goes through `UserManager.oauth_callback` (`associate_by_email` and `is_verified_by_default` both follow whether the provider proved the email; Microsoft never does unless the opt-in below is on); state CSRF uses the signed session cookie. Linked accounts are stored in `users_oauth_account`. A **newly provisioned** OAuth account is marked external (see below); an existing password account linked by email keeps its password and is left unchanged.

When a provider verifies an email address, first sign-in can link its identity to
an eligible local account with that address. If the account already has a
different identity from the same provider, sign-in is refused with
`OAUTH_ACCOUNT_LINKED_ELSEWHERE` and the existing links and roles are preserved.
This applies to every provider, including custom ones. For example, reassigning
an Entra UPN to a new directory user does not transfer access to the previous
user's local account. The login page shows a generic failure, and the server logs
the reason code and provider at warning level. For a legitimate reassignment,
open **Users → the user → Linked sign-ins** in the admin area and use **Remove**
on the old identity, then confirm. This removes only that link; the user, roles
and existing sessions stay intact. The next sign-in can link the new identity
when the provider proves the matching email address.
Removing the last linked sign-in is allowed, but the confirmation warns that the
user then needs a provider identity with a matching verified email address or
another sign-in method to sign in again.

The Edit page warns when a user has multiple links for the same provider. Review
the identities and remove the obsolete links individually. To find existing
cases before reviewing them in the admin UI, run this read-only query once:

```sql
SELECT u.id AS user_id, u.email, oa.oauth_name, COUNT(*) AS link_count
FROM users_user AS u
JOIN users_oauth_account AS oa ON oa.user_id = u.id
GROUP BY u.id, u.email, oa.oauth_name
HAVING COUNT(*) > 1
ORDER BY u.email, oa.oauth_name;
```

This reports duplicate provider links; it does not change data or enforce a
uniqueness constraint.

Each `(oauth_name, account_id)` identity can belong to only one OAuth link,
across all local users (#1153). A concurrent attempt to add the same identity is
refused with `OAUTH_ACCOUNT_LINKED_ELSEWHERE`, like other conflicting links.
The same account ID at a different provider remains a separate identity.

**Upgrade behaviour change:** revision `b1153e9c7b62` adds the database unique
constraint. The Users data compatibility check (`SM033`,
`users.unique_oauth_identity_v1`) reports up to 20 conflicting links with the
affected user emails, user IDs and link IDs and flags further conflicts; errors
refuse boot outside development. No accounts or links are automatically merged or deleted.
`SM010` checks migration state before `SM033`, so the migration also checks for
duplicates before changing the table and fails with the same removal instructions.
To find these duplicate identities before upgrading, run this read-only query.
Unlike the per-user/provider query above, it also finds an identity linked once
to each of several users:

```sql
SELECT oa.oauth_name, oa.account_id, oa.user_id, u.email, oa.id AS link_id
FROM users_oauth_account AS oa
LEFT JOIN users_user AS u ON u.id = oa.user_id
WHERE (oa.oauth_name, oa.account_id) IN (
    SELECT oauth_name, account_id
    FROM users_oauth_account
    GROUP BY oauth_name, account_id
    HAVING COUNT(*) > 1
)
ORDER BY oa.oauth_name, oa.account_id, oa.user_id, oa.id;
```

Before upgrading, use the previous app version's **Users → user → Edit → Linked
sign-ins → Remove** to remove extra links, keeping one link per identity. Stop
old workers and retry the migration. Hosts with their own migration histories
must add the same constraint and resolve duplicate links first.

### Custom providers

Modules that depend on Users can register a named factory through `users.contracts`.
Register in the module's `register_settings` hook, after registering its own
DB-backed settings. Factories run after settings hydration at startup and on
every Users settings reload. They receive the app, read its current settings,
and return an `OAuthProvider`, or `None` when disabled or incomplete. The registry
belongs to the app and survives settings replacement; never patch `oauth_clients`
or `oauth_providers` directly.

For example, a module wrapping a separate GitHub application can register:

```python
from httpx_oauth.clients.github import GitHubOAuth2
from pydantic import SecretStr
from simple_module_core.settings.settings_base import DbBackedSettings
from users.contracts import OAuthProvider, register_oauth_provider


class StaffSettings(DbBackedSettings):
    enabled: bool = False
    client_id: str = ""
    client_secret: SecretStr = SecretStr("")


def staff_provider(app):
    settings = app.state.staff.settings
    secret = settings.client_secret.get_secret_value()
    if not settings.enabled or not settings.client_id or not secret:
        return None
    return OAuthProvider("staff", "Staff GitHub", GitHubOAuth2(settings.client_id, secret))


# Inside your module's register_settings(app), after its settings registration:
register_oauth_provider(app, "staff", staff_provider, label_key="staff.login.github", icon="key")
```

Use your module's normal `register_module_settings` registration to mount
`app.state.staff.settings`; credentials follow the DB-backed secret-field rules,
with no new environment variables. Supply `staff.login.github` in the module's
locales (for example, `{"login": {"github": "Staff GitHub"}}`). `label_key`
translates the provider name inside the existing “Continue with {name}” button;
without it, the factory's `display_name` is used. Optional `icon` is a shared
UI `NavIcon` name.

Names must be lowercase URL segments containing letters, digits, `_` or `-`,
starting with a letter or digit. Duplicate names, including the four built-ins,
raise `ValueError`; the returned descriptor must use its registered name.
The example uses `/api/users/auth/staff/login` and
`/api/users/auth/staff/callback`. A factory returning `None` removes both its
client and button at the next rebuild. If your module reloads its own settings,
publish a Users `SettingsReloaded` event after those settings have been hydrated
to trigger a rebuild too.

The normal state, PKCE and account-linking checks still apply. A custom name uses
the generic client's `get_id_email` identity with an unverified email by default;
this example does not enable GitHub's built-in verified-email policy under a new
name. A provider needing verified identity claims supplies its own
`OAuthProvider.get_identity` implementation; never assert email proof solely
because an email address was returned. Provisioning and trusted-domain settings
continue to accept only their documented built-in provider names.

### Microsoft sign-in

Microsoft uses OpenID Connect on the tenant's v2.0 endpoints (`https://login.microsoftonline.com/<tenant>/oauth2/v2.0/…`), built from `oauth_microsoft_tenant` with no discovery fetch at boot. Each login stores a PKCE verifier (S256) and a nonce in the session next to the state; the callback sends the verifier to the token endpoint and validates the returned ID token: RS256 signature against Entra's JWKS, the exact issuer `https://login.microsoftonline.com/<tid>/v2.0`, `aud` (and `azp`) equal to the client id, `exp`/`iat`, and the nonce. A tenant GUID also requires `tid` to equal it; `organizations` refuses personal accounts and `consumers` accepts only them. A failed check refuses the sign-in with `OAUTH_PROVIDER_ERROR`.

- The app registration needs the `openid`, `profile` and `email` delegated permissions; Graph `User.Read` is no longer requested.
- The linked account id is the value Graph `/me` returned before: the `oid` claim for work and school accounts, and for a personal account the 16 hex digits `oid` carries after its zero prefix. Links made before this change keep matching.
- The email is the optional `upn` claim when the app registration adds it, else `preferred_username`: the UPN for a tenant member, the home address for a guest. With email as an alternate login ID turned on, `preferred_username` is the address the user typed, so add the `upn` optional claim (Token configuration → Add optional claim → ID → `upn`) to keep matching invites by UPN. The optional `email` claim is not used, and a phone-number username counts as no email.

### Entra through generic OIDC

The generic `oidc` provider validates the ID token with the discovery document's
JWKS, exact issuer, client-id audience, expiry and login nonce, just like the
Microsoft provider. `oauth_oidc_allowed_issuers` adds an exact, case-sensitive
allowlist check after validation; a valid token from another issuer is refused,
including for an already linked account. Trailing slashes must match. An empty
list preserves the existing issuer and email policy.

For one trusted Entra directory, configure these DB-backed Users settings under
**OIDC** (replace the sample GUID with your directory ID):

```json
{
  "oauth_oidc_client_id": "<application-client-id>",
  "oauth_oidc_client_secret": "<client-secret>",
  "oauth_oidc_discovery_url": "https://login.microsoftonline.com/6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b/v2.0/.well-known/openid-configuration",
  "oauth_oidc_allowed_issuers": [
    "https://login.microsoftonline.com/6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b/v2.0"
  ],
  "oauth_oidc_trust_email_from_issuer": true
}
```

Register `<base-url>/api/users/auth/oidc/callback` as the redirect URI. The
discovery URL must be pinned to the same tenant GUID. Settings validation refuses
issuer email trust with an empty list or Entra issuers using `common`,
`organizations`, `consumers`, the personal-account tenant GUID, a domain name,
or a `{tenantid}` template. A multi-tenant discovery document cannot substitute
for a pinned issuer. The `sts.windows.net/<tenant-guid>/` issuer is also recognised.

For Entra issuers, `tid` must match the issuer's tenant. Once
`oauth_oidc_allowed_issuers` is set, guests are refused (`acct=1`, a `#EXT#`
UPN/username, or a foreign `idp`); with an empty allowlist
they still sign in under the existing email-verification and trusted-domain
policy. Other providers' default behaviour is unchanged.
To also catch internal guests (`userType` Guest with home-tenant credentials),
enable `oauth_oidc_entra_require_member_claim` (default `False`). At the same
guest gate, this requires an explicit integer `0` or string `"0"` in the ID token's
`acct` claim; a missing or other value refuses sign-in before email trust or
account linking. Existing guest signals still refuse sign-in even with `acct=0`.
In the Entra **App registrations** page, select your application, then go to
**Token configuration → Add optional claim → ID token**, select **acct**, and
save before enabling the setting. Otherwise even members whose tokens lack
`acct` will be refused. Saving the setting fails unless `oauth_oidc_allowed_issuers`
pins at least one Entra tenant GUID issuer; if a previously stored invalid
combination or unparseable OIDC restriction fails lenient hydration at boot,
generic OIDC sign-in fails closed (provider disabled) with an error log naming
the setting while the rest of the app boots cleanly so an admin can log in
locally and fix the OIDC settings (#1402, #1404). The dedicated Microsoft
provider and other separately configured OAuth providers are unaffected.

Issuer email trust is off by default. When enabled, it applies only for an
allowlisted, validated issuer when `email_verified` is absent; present null or
malformed values do not qualify. Explicit `email_verified: false` still wins.
For an Entra issuer the email must also be one Entra
vouches for: the `upn`/`preferred_username` sign-in name, or `email` when the
`xms_edov` optional claim is `true` (the same rule as the built-in Microsoft
provider); Entra's editable `email` attribute alone stays unverified. This trusts the issuer's administrators and email assignment
policy, not proof of mailbox ownership. Enable it
only when users cannot supply arbitrary email addresses: a matching email can
link to an invited or verified local account. The built-in Microsoft provider's
UPN and `xms_edov` domain policy remains available when that narrower policy is
needed. Signup and `oauth_oidc_associate_by_email` still follow their own settings.

### Microsoft sign-in without Entra (development)

To click through Microsoft sign-in before an Entra app exists, point the provider at a local IdP that emits Entra-shaped claims. Set `oauth_microsoft_discovery_url` to its discovery document. The setting is honoured only when `SM_ENVIRONMENT` is explicitly set to `development` or `testing` (an unset variable does not count; `make dev` does not set it, so export `SM_ENVIRONMENT=development` or keep it in `.env`, as `.env.example` does); anywhere else it is ignored and the settings load logs `users.oauth.microsoft_discovery_ignored`, so it can never send production sign-ins to another IdP. The document is fetched on the first sign-in, not at boot; its URL and every endpoint in it must be HTTPS or plain HTTP to a loopback address. Every ID-token rule above still applies, with the document's `issuer` in place of Entra's.

A Keycloak realm for this ships as `docs/examples/keycloak-entra-realm.json`. It holds a confidential client `smpy-microsoft` (secret `dev-only-secret`, PKCE S256, callback `http://localhost:8000/api/users/auth/microsoft/callback`) whose ID tokens carry a fixed `tid`, the Keycloak user id as `oid` and the email as `upn`, and a user `jane` / `jane` (`jane@corp.example`). With the shared dev-services Keycloak (`docker compose --profile identity up -d keycloak` in `../dev-services`, port 8081):

1. Import the realm: in the admin console (`admin` / `admin`) use **Create realm → Browse** and pick the file, or `POST` it to `/admin/realms`.
2. Configure the Users settings: `oauth_microsoft_client_id = smpy-microsoft`, `oauth_microsoft_client_secret = dev-only-secret`, `oauth_microsoft_tenant = 6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b` (the realm's `tid`) and `oauth_microsoft_discovery_url = http://127.0.0.1:8081/realms/smpy-entra/.well-known/openid-configuration`.
3. Run the app on port 8000 and sign in with **Microsoft** as `jane`. On another port, add its callback URL to the client's redirect URIs.

Add `oauth_microsoft_trust_tenant_upn`, `oauth_trusted_email_domains = {"microsoft": ["corp.example"]}` or `oauth_signup_providers = ["microsoft"]` to try the policies above.

### Signing in pre-approved staff with Microsoft

Microsoft email claims are tenant-controlled, so by default a Microsoft sign-in never proves an email ("nOAuth"). That keeps `common`/`organizations` safe, but it also means that with self-signup closed nobody can sign in with Microsoft: a verified local account or pending invite with the same address is refused with `OAUTH_USER_ALREADY_EXISTS`.

For a site that admits one Entra directory, set `oauth_microsoft_tenant` to that tenant's GUID and turn on `oauth_microsoft_trust_tenant_upn`. A **member** account's UPN (the ID token's `upn` claim, else `preferred_username`) is on a domain the tenant verified, so it then counts as a verified email: it links to an invited or verified local account with that address, and an account it creates starts verified. The `mail` attribute and the `email` claim are never used.

- Guest and other external accounts (`acct` indicating a guest, an `idp` claim naming another issuer, or a UPN containing `#EXT#`, even when another name claim such as `preferred_username` shows a listed-domain address) and an empty username stay unverified.
- With `common`, `organizations`, `consumers` (or its fixed GUID) or a domain-name tenant the setting has no effect, and the settings load logs a `users.oauth.microsoft_trust_ignored` warning.
- An unverified, un-invited local account with the same address is still refused (`OAUTH_ACCOUNT_NOT_VERIFIED`), and with `allow_signup=False` a Microsoft user who has no account is refused unless `microsoft` is in `oauth_signup_providers` (see below).
- A user whose UPN differs from the address they were invited with does not match the invite; invite them by their UPN.
- The policy trusts whoever administers the tenant: an Entra admin who sets a member's UPN to an address that matches a verified local account (an administrator's, say) signs that member in as that account. Turn it on only for a directory whose admins you already trust with your users' identities.

### Provisioning accounts through SSO

With `allow_signup` off, an OAuth sign-in for an identity nobody holds is refused (`OAUTH_SIGNUP_DISABLED`), so opening local signup used to be the only way to let staff get an account on their first SSO sign-in. List the providers that may provision instead:

- `oauth_signup_providers` (for example `["microsoft"]`): a first sign-in through a listed provider creates the account, as an external (SSO-only) user, when the provider proved the email. An unproven email is refused even with `allow_signup` on, so listing a provider never widens what it can do. For Microsoft that means turning on the trusted-tenant policy above; GitHub needs a verified primary email; generic OIDC accepts `email_verified: true` or the configured trusted-domain or issuer email policy.
- `oauth_signup_default_role`: the role those accounts get, with `allow_signup` on too: a listed provider's accounts use this setting independently of local self-signup's `signup_default_role`. Blank (the default) means none: the account signs in but holds no permissions until an admin grants a role. Every account the provider creates gets this role, so name one whose permissions you would give to anyone in that directory; `admin` is refused, and a name with no matching role is logged and grants nothing.
- Local registration (`POST /api/users/auth/register`, `/users/register`, the "Sign up" links) still follows `allow_signup` alone. Its `signup_default_role` defaults to `user`; set it to an existing role such as `labeller` to grant that role on signup. The role is looked up, never created: a missing role logs a warning and grants nothing, as with `oauth_signup_default_role`. Blank also grants none, and `admin` is refused. Configure it in the admin settings editor; it applies to new accounts, leaving existing assignments unchanged. Providers that are not in `oauth_signup_providers` create accounts only with `allow_signup` on, and those accounts also receive `signup_default_role` (none when blank).

### Customising the login page

You can brand `/users/login` without replacing the page:

1. **Heading and tagline via Branding:** set `login_heading` and `login_tagline` in `/admin/branding` (or `BrandingSettings`). When set, the default `AuthSplitAside` column renders them in place of the built-in `users.login.aside_heading` / `users.login.aside_body` copy.
2. **Custom split aside via the extension registry:** register a `LoginAside` component with `registry.registerLayout('LoginAside', MyLoginAside)` in your host's extension setup (see [Frontend extension points](../frontend/extensions.md)). This replaces the left-hand column with your own illustration or layout while keeping `LoginForm`, OAuth buttons, CSRF, `oauth_error`, verification resend, and demo sign-in intact.
3. **Composing a custom login page:** when you do need to override `Users/Login`, import `LoginForm`, `WaitingOnYou`, `DemoSignIn`, `useLoginState`, and `signIn` from `@simple-module-py/users/ui` (`modules/users/users/ui/index.ts`) instead of re-implementing login state and OAuth links.

### Trusted email domains

`oauth_trusted_email_domains` lets an operator vouch for addresses on domains their organisation owns, per provider, for example `{"microsoft": ["iiasa.ac.at"]}`. An address on a listed domain then counts as verified for that provider only, so it links to an invited or verified local account and can provision one (see above). Domains match exactly and case-insensitively after IDNA normalisation; subdomains are never implied.

- Only `microsoft` and `oidc` can be listed. Anyone can add an unverified address on any domain to a Google or GitHub account, so a domain cannot vouch for it there; those keys are refused.
- `microsoft` needs `oauth_microsoft_tenant` set to the tenant GUID (otherwise the domains are ignored and the settings load logs `users.oauth.trusted_domains_ignored`), and a member of that tenant: matching `tid` and no `idp` naming another issuer. The address is the `upn` claim or `preferred_username` on a listed domain; the user-editable `email` claim counts only when Entra marks its domain verified (the `xms_edov` optional claim).
- `oidc` trusts the address your IdP returns on a listed domain unless the IdP itself says `email_verified: false`. List a domain only if your IdP does not let users set their own email. With Entra, pin discovery to one tenant GUID and use `oauth_oidc_allowed_issuers`; a domain list alone does not establish a trusted directory. See [Entra through generic OIDC](#entra-through-generic-oidc) for issuer-based email trust.

### Linked identities

Each sign-in refreshes the IdP profile on the account's `users_oauth_account` link: `subject` (`sub`), `username`, `display_name`, `extra` (Microsoft's `oid` and `tid`) and `last_sign_in_at`. The admin **Edit user** page lists them under "Linked sign-ins". A new account takes `full_name` from the IdP's display name; later sign-ins update it only with `oauth_sync_profile` on, and never clear it. Google's display name comes from the People API `names` field (the `profile` scope already requested). The account's email never changes on sign-in.

## Importing users from another system

`users` stores passwords through fastapi-users' default `PasswordHelper`, so you can import `hashed_password` values from another system and users keep their existing passwords (no reset needed). Accepted formats:

| Format | Prefix | Role |
|---|---|---|
| Argon2 (`argon2id`/`argon2i`/`argon2d`, PHC string) | `$argon2...` | Current scheme, used for all new hashes |
| bcrypt | `$2a$` / `$2b$` / `$2y$` | Accepted on import (deprecated) |

Other formats (PBKDF2, scrypt, SHA-based, plain text) are **not** recognised, and such users cannot sign in until they reset their password. A bcrypt hash is verified as-is and transparently re-hashed to Argon2 on the user's next successful sign-in, through both the session login (`/api/users/auth/login`) and the bearer-token login (`/api/users/auth/token`). Leave `hashed_password` as `NULL` for accounts that should only sign in through an external IdP (see below).

## External / SSO users

Users created through an external IdP (Google, GitHub, Microsoft/Entra ID, or generic OIDC) are provisioned with `is_external=True` and **no local password** (`hashed_password` is `NULL`). The OAuth callback's find-or-create only nulls the password + marks external for accounts it *creates* — an existing password account that gets linked by email keeps its password and stays non-external. External users sign in **only** through their IdP; roles are still assigned locally like any other user.

Every password-credential path guards against external users, server-side:

| Action | Behaviour for an external user |
|---|---|
| `POST /api/users/auth/login` (session) | `401` — treated like a missing user (a dummy bcrypt verify still runs, so timing doesn't leak that the account is SSO-only) |
| `POST /api/users/auth/token` (bearer) | `401` — same guard as session login |
| `POST /api/users/auth/forgot-password` | `200` but a **silent no-op** — preserves anti-enumeration |
| `POST /api/users/admin/{user_id}/reset-password-link` | `409` — raises `ExternalUserNoPasswordError`; there is no password to reset |

In the admin UI, the user list and edit page show an **"External · SSO"** badge, and the password-reset action is hidden with an explanation. Disable / enable, role assignment, and delete work the same as for any other user.

## UsersAuthProvider

`UsersModule` declares `ModuleMeta(provides_auth=True)` for provider selection
and SM020/SM021 diagnostics. Third-party providers should declare this field
on their owning module. The legacy `_is_auth_provider` module marker warns
once per class and is removed in 0.1.0. See [Discovery](/framework/discovery).

`UsersAuthProvider` (registered on `app.state.auth.auth_provider` in `register_settings`) is the `AuthProvider` the auth module's `AuthMiddleware` delegates to. On each request `resolve_user`:

- For a `Bearer` token, looks the token's SHA-256 digest up in `users_access_token` and returns the active user.
- Otherwise reads `session["user_id"]`, returns the cached context from `session["user_ctx"]` on a hit, else loads the User row with eagerly-loaded roles, builds a `UserContext`, caches it in `session["user_ctx"]`, and clears stale session keys when the user is missing/disabled.

`get_login_url()` → `/users/login`, `get_logout_url()` → `/users/logout`. `UsersModule.register_public_routes` declares these prefixes anonymous (in addition to the framework defaults: exact `/`, `/health`, `/api/docs`, `/api/redoc`, `/api/openapi.json` (only when served), and everything under `/health/`, `/static/`, `/api/docs/`, `/api/redoc/`, `/i18n/`):

`/users/login`, `/users/register`, `/users/forgot-password`, `/users/reset-password`, `/users/verify`, `/users/invite/accept`, `/api/users/auth/`, `/api/users/register`.

Anything else without a session redirects to `/users/login` (or returns 401 JSON for `/api/*` / bearer requests).

## Browser auth requests and logout

**Behaviour change:** anonymous auth pages issue a session-bound `csrfToken` prop.
Browser mutations under `/api/users/auth/` (password sign-in, demo sign-in,
registration, forgot/reset password, verification, invite acceptance and API
logout) must echo it as `X-CSRF-Token`. The bearer-token routes
(`/api/users/auth/token*`) set no cookie and need no token, so native clients
and cross-origin clients allowed by `cors_allow_origins` can use them. The shared typed API
client already does this, including sign-in after a password reset. Read the prop
from `GET /users/login` through Inertia when building another browser client;
retain its session cookie. Signing in rotates the token: read the next page's
prop before another mutation. Missing or mismatched tokens return 403.

Requests with `Origin`, `Referer` or `Sec-Fetch-Site` are treated as browser
requests and must carry the session token. `Sec-Fetch-Site: cross-site` is refused
even with a token. `Origin`/`Referer` are not compared with the request's own
origin, so deployments behind a TLS-terminating proxy work without extra
configuration; the token is what defeats login CSRF. A cross-site form always
carries `Origin` in current browsers, so it cannot skip the token; a very old
browser sending none of the three headers would be treated as a native client,
which is why the session cookie stays `SameSite=Lax`. The Inertia
`POST /users/logout` applies only the cross-site refusal and needs no token
header, so the existing menu submission continues to work.

Native JSON/form API clients without browser headers continue to work without
first fetching an HTML page. If they explicitly send `X-CSRF-Token`, it is
validated against their session too. This compatibility exception is why the
browser guard combines source validation with the framework's `RequiresCsrf`
primitive rather than requiring a token unconditionally. Browser clients must
keep these auth pages private and uncached.

The users OAuth, OIDC and Keycloak GET login starters only establish a login
transaction and redirect to the identity provider. Their callbacks validate the
session-bound state before signing in; OIDC and Keycloak additionally validate
nonce and use PKCE. These redirects continue to accept external navigation.

**Behaviour change:** both logout routes retire this browser's session ID
server-side and revoke its `sm_auth` access-token row, then clear the cookies.
Other devices stay signed in. Password, invite, demo and users OAuth sign-ins
mint a fresh ID through the shared users sign-in hook. Migration
`e805a1b2c3d4` adds `users_revoked_session`, indexed by account and expiry;
logout lazily removes expired records. Records remain until the session's
original absolute deadline, including the remembered window.

Retired IDs share the account's session-version cache entry and
`session_version_cache_ttl_seconds` (default 30 seconds). Logout publishes on the
existing `users.session_version` invalidation channel **after commit**. A Redis
invalidation transport propagates eviction to other workers; without one, or
if a message is lost, their TTL bounds the delay. Warm requests add no database
query. The existing availability policy still applies: a cache miss during a
database outage preserves an already-cached principal until a successful read.

Sessions issued before this upgrade have no ID. They continue to work until
expiry or next sign-in; logout clears their browser cookies but cannot retire
another copy individually. Password changes and “Sign out everywhere” still
retire all sessions through the account version counter.

## Roles cache

`core/roles_cache.py` keeps an in-memory list of `RoleSummary(id, name)` on `app.state.users.roles_cache`. Refreshed at startup and on demand via `refresh_roles_cache(app)`. When the role set changes (the setup wizard's first administrator creates the `admin` role), `publish_roles_changed(app)` announces it on the `users.roles` invalidation channel: each subscribed worker empties its cache and `get_roles_cache` refills it on the next read (other workers hear it where the Redis invalidation transport is installed). Because delivery is not guaranteed, the cache also expires on its own after `TTL_SECONDS` (300 s, stamped as `roles_cache_loaded_at` on the users state) and is refetched on the next read. Used by the admin UI to render role pickers without hitting the DB on every request.

## Branding the auth screens

The sign-in aside copy lives under `users.login.aside_*` (`aside_heading`, `aside_body`, `aside_check_sessions`, `aside_check_sso`). A host replaces any of them with an override file `host/locales/overrides/<lang>.json`, keyed by the full dotted path (for example `{"users.login.aside_heading": "Forest Observation System"}`); overrides apply after every module catalog. The "Keycloak SSO" line renders only when the Keycloak module is installed (the login page receives a `keycloak_installed` prop). The `python` caption under the wordmark is hidden once `branding.appName` differs from the default `SimpleModule`.

## Inertia pages

Auth flow:
- `Users/Login.tsx`, `Users/Register.tsx`, `Users/ForgotPassword.tsx`, `Users/ResetPassword.tsx`, `Users/VerifyEmail.tsx`, `Users/AcceptInvite.tsx`, `Users/Profile.tsx`.

Admin:
- `Users/Users/Index.tsx` (list + Create button), `Users/Users/Invite.tsx`, `Users/Users/Create.tsx`, `Users/Users/Edit.tsx`.

Components (under `pages/Users/components/`):
- `AccountStatusCard.tsx` — status block, including the **External · SSO** badge and the hidden-password-reset explanation for external users.
- `DetailsCard.tsx` — edit email + full name.
- `DangerZone.tsx` — delete-user action with confirmation.

## Notes

- `host.session_cookie_secure` governs session and users auth cookies together. Unset permits HTTP in development/testing and enables Secure elsewhere; restart after changing it.
- `ThroughputLimiter` (register, forgot-password, accept-invite, verify-token, `/me/password`) counts in-process, so with N workers its budget is up to N times the configured one. Password-login lockout does not have that limit — see [Login lockout](#login-lockout).
- The unique functional `lower(email)` index serves case-insensitive lookups on Postgres and enforces one account per address regardless of letter case; on SQLite the lookup uses `LOWER(email) = ?`.

Post-login destinations use `host.login_redirect_url` for every provider. The
default `/dashboard/` falls back to `/` when Dashboard is absent. Validated
same-origin `/users/login?next=...` targets take precedence over stashed
redirects and the default. Old per-provider redirect rows are ignored quietly.
