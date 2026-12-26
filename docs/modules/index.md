# Bundled modules

simple_module_python ships with seventeen first-party modules. Each is a regular Python package — same shape as a module you'd write yourself — registered through the `simple_module` entry point and discovered at boot. They are independent: install only what you need.

| Module | Depends on | What it provides |
|---|---|---|
| [`auth`](/modules/auth) | — | Tiny public surface (`UserContext`, `AuthProvider`, `get_current_user`) other modules import, plus the provider-agnostic `AuthMiddleware` and principal-resolver chain. The actual login/session logic lives in an auth-provider module (`users`, `keycloak` or `oidc`). |
| [`users`](/modules/users) | `auth` | Email + password auth, OAuth/OIDC (Google, GitHub, Microsoft/Entra ID, generic OIDC), sessions, roles, invites, password reset, email verification, admin UI, mailer backends, `smpy users create-admin`. |
| [`oidc`](/modules/oidc) | `auth` (`settings` optional) | Generic OIDC provider: Keycloak via discovery, single-tenant Entra and configurable claims. |
| [`next_identity`](/modules/next_identity) | `auth` (`settings` optional) | Auth provider for [Next-Identity Server](https://sajanv88.github.io/next-identity-server/) through its `nextidp` SDK: hosted sign-in, sessions in the database, back-channel logout. |
| [`keycloak`](/modules/keycloak) | `auth`, `settings` | Alternative auth provider: Keycloak OIDC single sign-on. |
| [`api_tokens`](/modules/api_tokens) | `auth`, `users`, `settings` | Personal access tokens and service API keys: hashed at rest, scope-capped on every request, revocable on the next request; self-service page and admin screen. |
| [`permissions`](/modules/permissions) | `auth`, `users` | Role / direct-grant assignment store + admin UI; `RequiresPermission` dependency that honours both forms. |
| [`settings`](/modules/settings) | — | DB-backed key/value store with system / tenant / user precedence; per-module pydantic settings registration; hot reload; `smpy settings` CLI. |
| [`feature_flags`](/modules/feature_flags) | — | Runtime feature toggles with system + tenant overrides. |
| [`file_storage`](/modules/file_storage) | `settings` | Pluggable file storage (filesystem, S3-compatible) with upload validation, presigned URLs, browse/download/delete UI. |
| [`branding`](/modules/branding) | `settings`, `file_storage` | White-labelling — app name, logo (plus a dark-background variant), favicon, primary colour, design pack and announcement banner, pushed to every page via Inertia shared props. Serves the logo and favicon from anonymous routes so guests see the brand too. |
| [`background_tasks`](/modules/background_tasks) | `users` | Celery + Redis workers, persistent task history, retry, stuck-task sweep, live worker dashboard. |
| [`audit_log`](/modules/audit_log) | `users` | Automatic field-level audit trail for SQLModel entities, with an admin UI to browse change history. |
| [`dashboard`](/modules/dashboard) | `users` | Authenticated landing page with system overview (user counts, module list, health checks). |
| [`tenants`](/modules/tenants) | `auth`, `settings` | SaaS organisations: tenants, many-to-many memberships with per-tenant roles, invitations, the membership-validated tenant resolver, and the entitlement/lifecycle seams billing plugs into. |
| [`site_lock`](/modules/site_lock) | `settings`, `auth` | Optional site-wide shared-password gate for staging / pre-launch sites. Off by default. |
| [`mail`](/modules/mail) | `settings` | Outgoing mail transport: SMTP (aiosmtplib) or a logging console backend, DB-backed settings, live reload, `mail.mailer` connection check. Other modules send through `simple_module_core.mailer.mail`. |
| [`sharing`](/modules/sharing) | — | Optional generic share table for [resource-scoped access](/framework/resource-access): grant a user `view` / `edit` on one row of another module, with expiry; grant/revoke API and an admin page. |

## How modules are wired in

Every module declares an entry point in its `pyproject.toml`:

```toml
[project.entry-points.simple_module]
users = "users.module:UsersModule"
```

At boot, `simple_module_core.modules.discovery.discover_modules()` loads them, sorts them topologically by `ModuleMeta.depends_on`, and the host invokes their lifecycle hooks in order — see [discovery](/framework/discovery) and [lifecycle hooks](/framework/lifecycle).

## What each page covers

- **`ModuleMeta`** — exact `name`, `route_prefix`, `view_prefix`, `depends_on`.
- **Routes** — REST (`/api/...`) + Inertia view (`/...`) endpoints, with the permission each requires.
- **Public contracts** — DTOs and protocols other modules import from `<module>/contracts/`.
- **Models** — SQLModel tables the module owns.
- **Settings** — DB-backed and bootstrap (`SM_*`) fields.
- **Permissions / menu / events / tasks / CLI** — anything the module registers or exposes.
- **Inertia pages** — what's under `pages/*.tsx`.

If a section isn't applicable to a given module, the page omits it.

## Disabling a bundled module

Set `SM_MODULES_ENABLED` to a comma-separated allow-list; only those modules load. Useful when you don't need (say) `background_tasks` and don't want to run Redis:

```bash
SM_MODULES_ENABLED=users,permissions,settings,dashboard
```

Don't drop `users` unless you've replaced authentication with a different module — most other bundled modules rely on it for `request.state.user`.

## Next steps

- [Your first module](/guide/first-module) — build one of your own using the same conventions.
- [Module authoring](/module-authoring) — package and distribute a module via PyPI.
- [Framework / Discovery](/framework/discovery) — how the framework finds installed modules at boot.
