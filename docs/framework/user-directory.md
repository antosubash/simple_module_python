# User directory and activity feed

Which module holds the user accounts depends on the auth provider: `users`
keeps them in `users_user`; `keycloak` and `oidc` keep caches of everyone who has signed
in. A module that only needs to *name* a user, look a few up, search them or
count them reads them through the **user directory**, a protocol in
`simple_module_core.access.user_directory`, and never imports `users.models`. That
keeps it working under any provider instead of silently querying an empty
table on a Keycloak install (GH #501).

## Reading users

```python
from simple_module_core.access.user_directory import get_user_directory

directory = get_user_directory(request.app)
found = await directory.get_many(db, ["3f0c…", "celery-worker"])  # {id: DirectoryUser}
```

| Member | Returns |
|---|---|
| `get_many(db, ids, *, with_roles=False)` | `{id: DirectoryUser}` keyed by **your** id strings. Ids that are not uuids or name nobody are absent, never an error. Implementations chunk (`GET_MANY_CHUNK`, 500 ids per query). |
| `search(db, term, *, limit, include_ids=None, exclude_ids=(), exclude_roles=None, active_only=False, exact_email=False, match_email=True)` | Users ordered by email. Filters apply before the limit: optional allowed ids, excluded ids, excluded role names (applied in SQL by the local `users` provider; ignored by OIDC/Keycloak caches, which do not store roles), usable accounts only, or exact case-insensitive email instead of name/email substring. `match_email=False` searches full names only. Defaults keep the unrestricted search. |
| `find_by_email(db, email)` | One `DirectoryUser` or `None`, using a case-insensitive exact email match. Available on every built-in directory through the optional `EmailLookupUserDirectory` protocol. |
| `match_ids(term)` | An **unexecuted** `SELECT` of the matching text ids, for use as an unbounded subquery (the audit log's Actor filter). `None` when the provider cannot express it. |
| `stats(db, *, active_window)` | `DirectoryStats(total, active_since, created_this_month)`; a `None` field means "cannot say", not zero. |
| `entity_type` | The audit-link key user rows are recorded under (`"User"`), or `None` when they have no audited model to link to. |

Use `search(db, term, limit=20, match_email=False)` when callers may search
names but must not discover users through partial email addresses (#1227).
The name filter runs in SQL before the limit, and users without a full name
do not fall back to email for matching. Matching ignores case, trims the
term, and treats `%`, `_` and `\` literally. As with the default search, an
empty or whitespace-only term lists users subject to the other filters.
`exact_email=True` takes precedence over `match_email=False`.

`find_by_email` trims the address and returns `None` for a blank or missing
email. It uses the provider's existing `search(..., exact_email=True)` query,
with the same session scope and account visibility; it does not restrict the
result to active accounts. Keycloak and OIDC search only their local caches,
so users who have never signed in cannot be found.

`DirectoryUser` carries `id`, `email`, `full_name`, `is_active` (false for a
disabled account too) and `roles`: a tuple of role names when `with_roles=True`
and the provider knows them, otherwise `None`. **`None` means unknown, not "no
roles"**: Keycloak keeps roles in the IdP, so code that would act on them
(personal API tokens) must refuse rather than treat the user as role-less.

Name a user with `DirectoryUser.label` (the full name, else the email). It is
the one naming rule, so a row is never called two things on one screen.
`resolve_user_labels(directory, db, ids)` maps a page of ids to labels in one
call; `parse_user_ids` and `chunked` help an implementation key and bound its
queries. `get_many` is keyed by the caller's strings: `parse_user_ids` maps each
uuid to every spelling the caller passed (`ABC…`, `abc…`, unhyphenated), and an
implementation returns an entry under each one.

## Providers

The active auth provider installs its directory in `register_settings` with
`set_user_directory(app, directory)`:

| Provider | Directory | Knows |
|---|---|---|
| `users` | `users.core.directory.UsersDirectory` | every local account, roles via `users_user_role`, all three stats |
| `keycloak` | `keycloak.identity.directory.KeycloakDirectory` | users who have signed in at least once (`keycloak_user_cache`); roles `None`; `created_this_month` `None`; `entity_type` `None` |
| `oidc` | `oidc.identity.directory.OidcDirectory` | users who have signed in or been pre-created via `ensure_oidc_user` (`oidc_user_cache`); activity counts reflect recorded logins; roles and creation stats unknown |
| `next_identity` | `next_identity.identity.directory.NextIdentityDirectory` | users who have signed in at least once (`next_identity_user`); activity counts reflect recorded logins; roles and creation stats unknown |
| none | `NullUserDirectory` | nobody; every stat `None`; `match_ids` `None` |

A new provider implements the four methods and `entity_type`, and registers
it. Ids must come back in the canonical hyphenated text form the rest of the
app stores (`str(uuid)`); `KeycloakDirectory` shows how to render that on
SQLite, where SQLAlchemy's `Uuid` is 32 bare hex characters.

`UserDirectory` remains a runtime-checkable structural protocol. Exact-email
lookup is an optional extension so existing third-party implementations still
satisfy `isinstance(directory, UserDirectory)`. Inherit `EmailLookupUserDirectory`
to get its default `find_by_email`, or implement that method directly. Callers
using an unknown provider can check `isinstance(directory, EmailLookupUserDirectory)`
before calling it; otherwise use the existing
`search(db, email, limit=1, exact_email=True)` contract. Third-party providers must accept `match_email` and `exclude_roles` (ignoring
`exclude_roles` when they do not store roles); existing calls that omit them
keep their previous behavior.

## Who uses it

| Module | Reads |
|---|---|
| `audit_log` | actor names (`resolve_actors`), the Actor search (`actor_filter`, a subquery via `match_ids`, an exact id match without one) and actor links (keyed by `entity_type`) |
| `dashboard` | the user tiles from `stats()`; a `None` tile is hidden |
| `file_storage` | uploader names |
| `api_tokens` | owner checks and emails; personal-token resolution via `get_many(with_roles=True)` |
| `permissions` | accounts for grant screens (`get_many`, `search`); role membership via the role directory |

`api_tokens` lists `Users` in `optional_depends_on` only: a personal token
needs the owner's roles, so under Keycloak it is refused while service keys
keep working.

## In background tasks

Celery workers and durable event handlers have no FastAPI `app`, so
`get_user_directory(app)` and `tenant_member_ids(app, ...)` are not available
there. Use `worker_user_directory()` and `worker_tenant_member_ids()` from
`background_tasks` instead (#1396):

```python
from background_tasks import worker_tenant_member_ids, worker_user_directory

# ``db`` is an AsyncSession (for example ``ctx.db`` in a durable event handler),
# not the synchronous Celery task session.
directory = worker_user_directory(db)
users = await directory.get_many(db, user_ids)
members = await worker_tenant_member_ids(db, tenant_id, user_ids)
```

Both resolve the active auth provider and `tenants` membership reader from the
session's bound `PrincipalRegistry` (falling back to the worker's cached
registry built from hydrated host settings when `db` is omitted or unbound),
without building a FastAPI app, running a lifespan, or provisioning a session
secret key. Custom directory providers that should also work in standalone
workers must assign their app-free directory to `registry.directory` in
`register_principal_builder`. In eager mode (`task_always_eager=True`) inside
the web process they share the app's own registry. `worker_tenant_member_ids`
returns `None` when no membership reader is registered, matching
`tenant_member_ids`.

## Role directory

Use `get_role_directory(app)` from `simple_module_core.access.role_directory` to read
roles without importing an auth provider's tables (#953). Providers register
with `set_role_directory(app, directory)` in `register_settings`, just like the
user directory.

| Member | Returns |
|---|---|
| `list_roles(db)` | `DirectoryRole` records: authorization `name`, display `label`, optional `description` and optional local UUID `id`. |
| `user_roles(db, user_id)` | Role-name tuple, or `None` when unknown or the user is missing. An empty tuple means known to hold no roles. |
| `editable` | Whether the provider supports local role definition/assignment. This does not restrict editing role-to-permission mappings. |

Users implements both directory protocols over its local tables (`editable=True`).
OIDC and Keycloak install `MappedRoleDirectory`, reading the distinct application
role names from the **values** of their live `role_mapping` setting. Claim paths
alone do not enumerate roles; mapping keys are external names. Synthetic `tenant:*`
roles are excluded, matching authentication. These providers are not locally
editable and cannot resolve an arbitrary user's roles from their account caches,
so `user_roles` returns `None`. Without registration, `NullRoleDirectory` lists no
roles, reports unknown user roles, and is not editable.

Permissions stores mappings by role **name**, so the same editor works with each
provider. Existing local role UUID URLs remain valid; mapped roles receive stable
UUIDs derived from their names for editor URLs. These IDs are navigation handles,
not authorization keys. Direct user grants still use the user directory. Unknown
roles remain unknown in the UI and delegated-write checks; ID-only `principal_for`
lookups never infer external claim roles. Authenticated requests resolve verified
claim roles through the shared principal builder as before.

## Activity feed

The users edit page shows what an account did lately. That comes from the
audit log, but `users` and `audit_log` must not import each other (each is
optional to the other, and importing both ways was a cycle). So
`simple_module_core.access.activity_feed` defines an `ActivityFeed` protocol:

```python
from simple_module_core.access.activity_feed import get_activity_feed

feed = get_activity_feed(request.app)  # None: nothing records activity
items = await feed.recent_for_actor(db, user_id, limit=6, permissions=granted)
```

Each `ActivityItem` has `at`, `action`, `entity_type`, `entity_id`,
`entity_label` (or `None` when the owner cannot name the row, or the reader
lacks its `AuditLink.label_permission`) and the raw `changes`. `audit_log`
installs the feed in `register_settings`; `set_activity_feed(app, None)`
removes it. A missing feed renders no card, which is a different claim from
an empty one.
