# simple_module_tenants

Organisations for [simple_module](https://github.com/antosubash/simple_module_python)
SaaS installs: tenants, many-to-many memberships with per-tenant roles,
email-bound invitations, and the tenant resolver that scopes every request.

## Install

```bash
pip install simple_module_tenants
```

Add `simple_module_tenants` to your host's dependencies, then turn on
`multi_tenant` (Settings screen, or `SM_MULTI_TENANT=true`) and restart.
Without `multi_tenant` the module manages organisations but requests are not
scoped to them.

## What it does

- **Resolution.** Registers `app.state.tenant_resolver`. The session stores
  the user's chosen tenant; every request re-validates it against a
  membership (cached per process, dropped across workers through
  `InvalidationBus`). Suspended tenants resolve to nothing.
- **Per-tenant roles.** A membership role (`owner`, `admin`, `member`) is added
  to the principal as `tenant:<role>` for the active tenant only, so tenant
  roles never reach platform permissions.
- **Fail-closed handling.** With `multi_tenant` on, a tenant-scoped query
  with no tenant raises `TenantIsolationError`, and a route with the default
  `require_tenant()` raises `TenantRequired`; for a signed-in user this module
  turns both into a redirect to `/tenants/` (page `GET`/`HEAD`) or a
  `403 tenant_required` (API and mutations).

## Usage

| Route | Permission | Purpose |
|---|---|---|
| `GET /tenants/` | signed in | My organisations: switch, create |
| `GET /tenants/members` | `tenants.members.view` | Members and invitations of the active tenant |
| `GET /tenants/invitations/accept?token=` | signed in | Accept an invitation |
| `GET /admin/tenants/` | `tenants.platform.view` | Platform list of all tenants |
| `GET/POST /api/tenants/` | signed in | List mine / create |
| `POST /api/tenants/{id}/switch` | member of `{id}` | Change the active tenant |
| `/api/tenants/current/members[/{user_id}]` | `tenants.members.view` / `.manage` | List, change role, remove |
| `DELETE /api/tenants/current/membership` | member | Leave (not the last owner) |
| `/api/tenants/current/invitations[/{id}]` | `tenants.members.manage` | List, invite, revoke |
| `POST /api/tenants/invitations/accept` | signed in as the invited email | Join |
| `POST /api/tenants/admin/{id}/suspend` · `/reactivate` | `tenants.platform.manage` | Lifecycle |

Member lists accept `page` and `per_page` (default 25, max 200) and return
`{items, total, page, per_page, pages}`. The Members page uses the same pagination;
see [the tenant guide](../../docs/modules/tenants.md#member-pagination-and-resolver-caches).

Tenant-level routes act on the *active* tenant (`/current`), never on an id
from the URL.

## Configuration

DB-backed (Settings screen):

- `allow_self_service` (default on) — any signed-in user may create an
  organisation.
- `invitation_ttl_hours` (default 72).
- `subdomain_base` (default empty) — with `example.com`, `acme.example.com`
  resolves to the tenant whose slug is `acme`. Members get their role there;
  anonymous visitors and signed-in non-members get the tenant on **public
  routes only**; an unknown or suspended subdomain resolves to nothing.
- `public_base_url` (default empty) — inherit `host.public_base_url` for invitation
  links; an explicit module origin wins. Only when both are blank do links remain
  root-relative; invitation emails are then skipped with an ERROR log naming
  `host.public_base_url` / `SM_PUBLIC_BASE_URL` as the setting to configure.
  The request `Host` header is never used.

Management routes need both the permission and an owner/admin role *in the
active tenant*: a platform-wide grant does not make a plain member of a tenant
its manager (`403 tenant_manager_required`).

## Billing seams

The module ships no billing, but a billing module needs nothing more from it:

- `app.state.tenants.entitlements` — replace the default `UnlimitedEntitlements`
  with an `EntitlementProvider` (`limit(tenant_id, key)`,
  `has_feature(tenant_id, key)`). The module enforces `tenants.seats` on new
  members and invitations; `EntitlementExceededError` maps to HTTP 402.
- `TenantService.set_status(tenant_id, TenantStatus.SUSPENDED | ACTIVE)` for
  dunning.
- Events, published after commit: `TenantCreated`, `TenantStatusChanged`,
  `TenantDeleted` (`tenant_id`, `slug`, `name`; from
  `TenantService.delete_tenant` — subscribe to clean up per-tenant state),
  `MembershipAdded`, `MembershipRemoved`, `InvitationCreated` (also the hook a
  mailer uses to deliver the invitation link).
