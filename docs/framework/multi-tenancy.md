# Multi-tenancy

One schema, row-level isolation. A model opts in with `MultiTenantMixin`; the
framework scopes every ORM query on it to the request's tenant.

## Turning it on

`multi_tenant` (a `HostSettings` field, needs a restart) installs
`TenantMiddleware` **and** turns on strict isolation
(`DatabaseState.tenant_strict`). Install the [`tenants`](/modules/tenants)
module for organisations, memberships and the resolver that decides which
tenant a request acts for.

## The rules

| Operation on a `MultiTenantMixin` model | Tenant set | No tenant, strict (`multi_tenant` on) | No tenant, not strict |
|---|---|---|---|
| `SELECT` | filtered to the tenant | `MissingTenantError` | unfiltered |
| ORM `update()` / `delete()` (also bulk UPDATE by primary key) | filtered to the tenant; assigning `tenant_id` (`.values()` or `.ordered_values()`) raises | `MissingTenantError` | unfiltered |
| `session.add` + flush | `tenant_id` filled in; a different explicit value raises | `MissingTenantError`, even with an explicit `tenant_id` | `tenant_id` filled in with the install's fallback tenant unless set |
| ORM `insert(Model)` (bulk / `.values()`) | `tenant_id` filled in; a different explicit value raises | `MissingTenantError`, even when every row sets `tenant_id` | `tenant_id` filled in with the install's fallback tenant unless set |
| Flushing a change to, or a delete of, a persistent object | only if its row belongs to the bound tenant (an object made persistent in memory has its owner read from the table first) | `MissingTenantError` | allowed |
| Changing `tenant_id` | raises | raises | raises (only an `all_tenants()` block may move a row) |
| Legacy `Session.bulk_save_objects` / `bulk_insert_mappings` / `bulk_update_mappings` | `TenantIsolationError` | `TenantIsolationError` | allowed, unscoped |

`MissingTenantError` is a `TenantIsolationError`. Fail closed is the point: a
request, job or command that forgot to establish a tenant errors instead of
reading every tenant's data.

### What the filter can see

Tenant criteria — and soft-delete criteria, on reads — are attached for
**every** tenant-scoped / soft-deletable model, not only the entities a
statement names, so all of these are scoped (#332):

- `select(Model)`, ORM `update()`/`delete()`/`insert()`;
- relationship loads — lazy, `joinedload`, `selectinload`, `subqueryload` —
  and joins or `any()` through a relationship. A relationship whose
  `secondary` is the table of a `MultiTenantMixin` / `SoftDeleteMixin` model
  (`secondary=Link.__table__`) filters the link rows too: its join condition
  carries `(:all_tenants OR link.tenant_id = :tenant)` and
  `(:include_deleted OR link.is_deleted IS false)`, bound on each execution
  from the bound tenant, `all_tenants()` and the statement's
  `all_tenants` / `include_deleted` options. With no tenant under strict mode
  it matches no link row. An `update()` / `delete()` through the relationship
  (`delete(Parent).where(Parent.links.any())`) keeps the tenant condition and
  drops the soft-delete one, like every write. A bare association `Table`
  that no mapped mixin class owns is not filtered, `tenant_id` column or not,
  like every other unmapped table: map it with the mixins to have it scoped;
- a table as a **join target**: `select(Project).join(Doc)`;
- subqueries: `select(Doc.id).where(...).exists()`, a bare Core
  `exists().where(Doc.x == ...)`, `in_(select(Doc.x))`, scalar subqueries;
- counts: `select(func.count()).select_from(Doc)`, counts over a subquery;
- Core statements on `Doc.__table__` (or `Doc.__table__.alias()`) at any
  depth (#506): the top-level `select`, `update` and `delete` target get
  `WHERE tenant_id = …` (and `is_deleted IS false` on reads), `insert` is
  stamped, and so is every other Core reference — a subquery, a CTE, a
  scalar or `exists()` subquery (also inside a join's `ON`), each member of a
  `union` / `intersect` / `except`, a table an `update()`/`delete()` joins in
  through its `WHERE` or its `SET` values (`update(t).values(name=other.c.name)`,
  an `UPDATE … FROM`), the `select` behind `insert().from_select()`, and a
  subquery in an insert's `.values()` (single or multi-row), its `RETURNING`
  or an `on_conflict_do_update()` arm's `set_` / `where`, whatever the insert's
  target is — an untenanted table included. A DML on an aliased table
  (`delete(Doc.__table__.alias("v"))`) is scoped through the alias;
- ORM **bulk UPDATE by primary key**, `session.execute(update(Doc), [{"id": …}, …])`:
  each row's UPDATE gets `WHERE tenant_id = …`, so a primary key of another
  tenant updates nothing. SQLAlchemy cannot synchronize the session for that
  shape, so the filter does: objects of the bound tenant already loaded get
  the new values, as `synchronize_session="evaluate"` would give them;
- a DML embedded in another statement as a CTE (`select(update(t).returning(…).cte())`):
  its `UPDATE` / `DELETE` gets `WHERE tenant_id = …` and may not assign
  `tenant_id`;
- Core **joins**: an outer join's nullable side gets its predicates in the
  `ON` clause, so `tag.outerjoin(link, …)` keeps tags without links and never
  counts another tenant's links. A `full=True` join puts both sides'
  predicates in `ON` and adds `WHERE (pred OR <side's primary key> IS NULL)`
  per side, which is the same result as filtering both inputs first. The
  `select(...).outerjoin(Doc.__table__, onclause)` form is scoped the same
  way. A `full=True` step there also preserves the FROM built so far: the
  plain tables on its left side get `(pred OR <pk> IS NULL)` in that step's
  `ON` and in `WHERE`, so rows padded on the left survive instead of the
  join collapsing into a RIGHT join. Without an explicit `onclause` the one
  SQLAlchemy infers from the foreign keys is used. Two shapes still
  over-filter (never leak): an ORM entity on a FULL step's left side, whose
  loader criteria sit in `WHERE`, and a table with no primary key, whose
  padding cannot be told apart from a real row.

`aliased(Model, <subquery or CTE>)` is rendered from the selectable it was
built over, which the filter does not rewrite. Built from ORM entities
(`aliased(Proj, select(Proj).where(Proj.id.in_(select(Doc.proj_id))).subquery())`)
it is scoped by the loader criteria. One that reads only the entity's own
tables (`aliased(Doc, select(Doc.__table__).where(…).subquery())`; for joined
inheritance, the tables of its mapper) is scoped on the rows it returns, unless
it may combine rows first: `GROUP BY`, `HAVING`, a window function, or any
function other than a row-wise one such as `lower`, `coalesce` or `abs`. So is `aliased(Doc, Doc.__table__.join(tag))`,
a `Join` of the entity's own table with tables that are not scoped. Any other
Core read of a scoped table inside it, and SQL text under an entity of a
scoped table, is refused (see below).

The engine's policy (strict mode, the fallback tenant, the audit sink) is
found through a derived engine (`engine.execution_options(...)`) and through a
session bound per model (`binds={...}`, the strictest bind wins). A model's
table is known to the filter as soon as the class is mapped, so a Core
statement on `Model.__table__` is scoped even before any ORM use configures
the mappers.

The filter runs on `Session` executions. A statement run on a plain
`Connection` (`connection.execute(select(Model))`, or Core on `Model.__table__`)
is not scoped: no loader criteria, no Core predicates. Only the `secondary`
conditions above apply to it, because they sit in the relationship's join and
are read on every engine from the bound tenant, the statement's options and the
engine's strict mode (off when no policy is bound). Run statements through a
session.

With no tenant under strict mode, a statement that *names* a tenant model, or
reads a tenant table through Core anywhere in it, raises; an indirect ORM
reference (a join, a subquery) matches nothing. The cost is one walk of the
statement looking for a plain (non-ORM) reference to a scoped table (about
20–40 µs for a typical ORM select); only a statement that has one is cloned
and rewritten. Both are skipped when no tenant-scoped or soft-deletable model
is installed.

Refused outside `all_tenants()` (`TenantIsolationError`), because the rows
they read or write cannot be checked:

- `aliased(Model, <subquery or CTE>)` whose selectable reads a tenant-scoped
  or soft-deletable table through Core — `select(Doc.__table__)` joined to
  another table, a nested `select(doc.c.x)`, an `exists()` over one — other
  than the entity's own table in its own `FROM`. Build the selectable from
  ORM entities, or run it under `all_tenants()` (with
  `include_deleted=True` where soft-delete applies). A relationship loader's
  own statement (`subqueryload` wraps the parent query) is not refused: it
  was scoped when the parent query ran;
- `aliased(Model, <join>)` (`Proj.__table__.join(Doc.__table__)`) whose join
  reads a tenant-scoped or soft-deletable table through Core, other than the
  entity's own table joined to unscoped tables (a second occurrence of the
  entity's own table, an alias of it included, counts as another table);
- `aliased(Model, text(…).columns(…))`, bare or as a subquery or CTE, when
  `Model` is tenant-scoped or soft-deletable: the filter cannot read SQL text;
- an `INSERT` into a tenant table embedded in another statement as a CTE —
  run it as a statement of its own;
- SQLite `insert(…).prefix_with("OR REPLACE")` on a tenant table while a
  tenant is bound: the conflicting row it deletes may be another tenant's.
  Use `on_conflict_do_update()`, which is scoped (`OR IGNORE` is allowed);
- the legacy bulk methods `Session.bulk_save_objects()`,
  `bulk_insert_mappings()` and `bulk_update_mappings()` on a tenant model
  while scoping is in force (a tenant bound, or strict mode on). They write
  without `before_flush` or `do_orm_execute`, so neither guard sees them.
  Use `session.execute(insert(Model), rows)` / `session.execute(update(Model), rows)`.
  On a single-tenant install with nothing bound they run unscoped, like
  every other write there.

Not covered, by design:

- raw SQL — `text("SELECT … FROM docs_doc")` is opaque to the filter; scope it
  yourself;
- soft-delete on an `update()`/`delete()` (its target *or* any table it reads):
  writes may touch trashed rows — that is how restore and purge work. Tenant
  scoping still applies to them.

### One session, one tenant

`session.get()` answers from the identity map without SQL, so a session reused
across `tenant_context` blocks can hand back an object loaded for another
tenant. The flush refuses to write or delete it, but reading it is not
prevented: give each tenant its own session (or `session.expunge_all()`
between tenants) in jobs and CLI loops. Per-request sessions are unaffected.

The unit of work updates and deletes by primary key, so the flush trusts an
object's `tenant_id` only when a session loaded or inserted it. An object
attached as already persistent — `make_transient_to_detached()`,
`merge(load=False)`, a transient copy given another row's primary key, any
detached object passed to `session.add()` — has its owner read from the table
before the flush writes it, and a row of another tenant raises
`TenantIsolationError`. A found owner is read once per identity; a missing row
is read again on the next flush. On a non-strict install with no bound tenant
the flush guard does not check owners, as before.

## Acting outside a request

```python
from simple_module_db import all_tenants, tenant_context

with tenant_context(tenant_id):  # a job or CLI command working for one tenant
    ...

with all_tenants():  # platform code that deliberately spans tenants
    ...

stmt = select(Order).execution_options(all_tenants=True)  # one statement
```

Every `all_tenants` call site is a place one tenant can see another's data —
keep them in platform-admin code and review them as such. A `tenant_context()`
nested inside `all_tenants()` wins for its block, so the usual platform job is
safe to write:

```python
with all_tenants():
    tenant_ids = [t.id for t in await service.list_all()]
for tenant_id in tenant_ids:
    with tenant_context(tenant_id):  # scoped, even if nested in all_tenants()
        ...
```

A task or asyncio task started inside `all_tenants()` inherits the bypass
(ordinary contextvar semantics).

`no_tenant()` is the opposite end: no tenant bound and outside any
`all_tenants()`, so strict mode fails closed. Use it to replay work for code
that had no tenant (the durable outbox delivers an event published from a
public route this way), whatever scope the replaying code itself is in.

## Work deferred past the request

`db.on_commit(...)` callbacks and FastAPI `BackgroundTasks` run inside the
request's tenant scope — use them and nothing needs capturing. A module with
its own queue (a middleware that drains jobs after the response, a thread
pool, a callback registry) wraps the callable when it is *enqueued*:

```python
from simple_module_db import bind_current_tenant

queue.append(bind_current_tenant(reindex))  # runs as today's tenant, later
```

It captures the tenant (and an `all_tenants()` bypass) and restores it around
the call, sync or async (#364).

## Single-tenant hosts

A host with `multi_tenant` off can install modules whose tables use the mixin
with no configuration at all. With no tenant bound, an insert is stamped with
`DEFAULT_TENANT_ID` (`"default"`, exported by `simple_module_db`) — inside an
`all_tenants()` block too — and reads stay unfiltered, so the install behaves
as one tenant that owns every row (#380). A module adopting the mixin backfills
its existing rows with the same constant in its migration:

```python
from simple_module_db import DEFAULT_TENANT_ID

op.add_column("files_file", sa.Column("tenant_id", sa.String(50), nullable=True))
op.execute(sa.text("UPDATE files_file SET tenant_id = :t").bindparams(t=DEFAULT_TENANT_ID))
op.alter_column("files_file", "tenant_id", nullable=False)
```

`PLATFORM_TENANT_ID` (`"platform"`) is the other reserved value: the owner of
rows that belong to the install rather than to a tenant (`file_storage`'s
platform files). `is_valid_tenant_id` refuses it, so nothing can be bound to it
and no organisation or `default_tenant` can take it; a re-stamp script must
leave those rows alone.

Unbound reads are deliberately *not* narrowed to `DEFAULT_TENANT_ID`: on a
single-tenant install every row is the install's, whatever `tenant_id` it
carries — rows written under `default_tenant`, or while `multi_tenant` was
briefly on, must not vanish. Strict mode never uses the constant; it raises.

Authorization and feature flags still have an install ID: request and headless
resource principals, permission grant sources, and the request flag helpers use
`single_tenant_id(app)`'s value — `default_tenant` when set, otherwise
`DEFAULT_TENANT_ID`. A tenant flag override stored for `"default"` therefore
applies even without `default_tenant` (#1261). This fallback does not bind the
database context or narrow unbound reads. Multi-tenant requests keep their
resolved tenant, with no single-tenant fallback.

To give the single tenant a name of your choosing instead, set
`default_tenant` (a `HostSettings` field, e.g. `main`): every request, and
every background task with no tenant on its message, then *binds* that tenant
(#359), and inserts are stamped with it rather than the constant. The host
also publishes it as the install's fallback (`DatabaseState.default_tenant_id`),
so writes with nothing bound — a CLI command, an `all_tenants()` block — land
in `main` too instead of in `DEFAULT_TENANT_ID`, where the install's own
(scoped) requests would never see them. CLI commands and scripts should still
prefer `tenant_context(settings.default_tenant)`. It is ignored when
`multi_tenant` is on — a multi-tenant install never falls back to a shared
tenant.

The fallback only fills a *missing* `tenant_id`, and only when nothing is
bound: a statement run with `execution_options(all_tenants=True)` inside a
request keeps the request's tenant on the rows it inserts.

Reads under `default_tenant` are scoped to it, so an existing install that
adopts the setting must re-stamp the rows it already wrote under
`DEFAULT_TENANT_ID` (and any it wrote while `multi_tenant` was briefly on),
in a migration or a one-off script, before switching it on:

```python
op.execute(
    sa.text("UPDATE files_file SET tenant_id = :new WHERE tenant_id = :old").bindparams(
        new="main", old=DEFAULT_TENANT_ID
    )
)
```

## Background jobs

`background_tasks` stamps the enqueuing request's tenant onto the Celery
message and restores it around the task body, so a task queued from a request
runs as that tenant. Request code cannot enqueue as another tenant (an explicit
`sm_tenant_id` header must match the bound one); platform code with no tenant
bound may name one. Beat tasks have no request: wrap cross-tenant work in
`all_tenants()`, or loop over tenants with `tenant_context()`.

Durable events (`publish_durable`) record the publisher's scope the same way:
tenant, platform (published inside `all_tenants()`), or unscoped (neither).
An unscoped event's handler runs with no tenant bound — never as the platform
— so a public webhook's payload cannot drive a cross-tenant read. See
[background_tasks](../modules/background_tasks.md).

The worker never builds the app, so `background_tasks.core.sync_db` attaches the
same listeners to its own session class and reads `multi_tenant` from the host
settings (`scripts/run_worker.py`): task bodies get the same fail-closed rules
as request code. It also passes `default_tenant`, so an unbound insert in a
task body (an `all_tenants()` block) lands in that tenant exactly as it would
in the web process. A process that talks to the DB some other way must do the
same — `attach_session_listeners(MySession)` plus
`bind_engine_policy(engine, EngineTenancy(tenant_strict=..., default_tenant_id=...))`.

The worker-side signals (prerun, success, failure, retry, revoked) stamp the
`TaskExecution` row with the tenant on the message header themselves — the
publish signal may never have written the row — and a signal whose message
carries no tenant never blanks a row already stamped.

## Resolution

`TenantMiddleware` asks `app.state.tenant_resolver` (an
`async (Request) -> str | None`) when a module registered one — `tenants`
does — and its answer is final. The `tenants` resolver takes, in order: the
subdomain (with its `subdomain_base` setting — the one source that also works
for anonymous visitors, on public routes), the tenant header (members only),
then the session's choice validated against a membership (#363). Behind a proxy that rewrites `Host`, the subdomain is read from `X-Forwarded-Host` only if `SM_TRUSTED_PROXY` and `forwarded_host_allowlist` are set and the allowlist contains `*.<subdomain_base>` (see [middleware](middleware.md)). Without one it falls back to the principal's
`tenant_id` claim, and for **anonymous** requests only, the configured
`tenant_header`. An authenticated user can never pick a tenant by header.
The `users` module's `User` is platform-global and has no `tenant_id`
column (dropped in #381): a user belongs to tenants only through
`tenants_membership`, and a membership change applies on their next request,
no re-login needed.
`keycloak` ignores its token's `tenant_id` claim unless `trust_tenant_claim` is
set (see [keycloak](/modules/keycloak#tenant-claim)).
Most auth providers set no `tenant_id` claim, so `multi_tenant` with no
resolver fails every tenant-scoped query closed; the boot reports that as
`SM025`.

## For module authors

`simple_module_hosting.pipeline.tenancy` answers the questions a module used to answer by
reading the middleware stack or hardcoding `"default"` (#418):

| Name | What it gives you |
|---|---|
| `TenancyMode` | `SINGLE` (one tenant for every request: no `TenantMiddleware`, or one pinned by `default_tenant`) or `MULTI` (`multi_tenant` on, each request resolves its own). |
| `tenancy_mode(app)` | The host's mode, recorded on `app.state.sm.tenancy` where `create_app` decides on `TenantMiddleware`. |
| `single_tenant_id(app)` | The tenant a single-tenant host runs in: `default_tenant`, else `DEFAULT_TENANT_ID`. Use it instead of a literal `"default"`. |
| `require_tenant(*, on_missing=None, detail=None)` | A dependency that binds the request's tenant and yields it. With no tenant: a 403 `{"detail": "tenant_required"}`, or, by default, a redirect to the organisation picker (below). |
| `tenant_vary(request)` | The request headers the resolved tenant depended on, for a route that sets its own cache headers. |

Put `require_tenant()` on every router that reads or writes `MultiTenantMixin`
tables. On a single-tenant host it binds `single_tenant_id(app)`, so the route
works whether or not `TenantMiddleware` is installed; on a multi-tenant host it
binds what the middleware resolved and refuses the request when nothing was:

```python
from fastapi import APIRouter, Depends, HTTPException
from simple_module_hosting.pipeline.tenancy import require_tenant

# Admin surface: no tenant leads to the organisation picker (a 403 on /api).
admin = APIRouter(dependencies=[Depends(require_tenant())])

# Public surface: a page that does not exist for this visitor is a 404.
public = APIRouter(dependencies=[Depends(require_tenant(on_missing=lambda _r: HTTPException(404)))])
```

`on_missing` is a status code, or a callable taking the request and returning
the exception to raise.

With neither `on_missing` nor `detail`, the 403 is a `TenantRequired`
(`simple_module_core.access.tenant_required`, an `HTTPException`). With the
`tenants` module installed, a **signed-in** user's `GET`/`HEAD` page request
(anything outside `/api`) is then redirected (303) to
`/tenants/?reason=tenant_required` instead, the same screen `MissingTenantError`
leads to, so a user with no organisation yet lands on the picker and not on a
bare 403. An Inertia visit follows the redirect like any other. `/api` routes,
mutations and anonymous requests keep the 403 JSON, a host without `tenants`
keeps it everywhere, and passing `on_missing` or `detail` keeps exactly that
answer.

**Order matters.** List `require_tenant()` *before* `get_db`. Yield
dependencies exit in reverse order, and the session's commit has to run while
the tenant is still bound. A router-level dependency, as above, always runs
before the route's own parameters, so `db: RequestSession = Depends(get_db)` on
the endpoint is safe.

### Distributed modules: `ModuleTenancy`

`require_tenant()` trusts the app to be one `create_app` built. A module
published for others to install can also end up on a hand-built app, or on a
child app mounted under a multi-tenant parent. There, a wrong "single-tenant"
answer would serve the default tenant's rows to another tenant's visitors.
`ModuleTenancy` answers "multi-tenant" whenever it can't tell:

```python
from simple_module_hosting.pipeline.module_tenancy import ModuleTenancy

tenancy = ModuleTenancy("events", state_attr="sm_events")

admin = APIRouter(dependencies=[Depends(tenancy.bind_admin)])
public = APIRouter(dependencies=[Depends(tenancy.bind_public)])


class EventsModule(ModuleBase):
    async def on_startup(self, app: FastAPI) -> None:
        tenancy.configure(app)
        tenancy.install_guard(app.state.sm.db.sync_session_class, Base)
```

- **Admin routes** answer 401 to an anonymous request on a multi-tenant app and
  403 `tenant_required` to a user with no active organisation. **Public routes**
  answer 404. Pass `on_required` and `on_not_found` to raise the module's own
  errors. `require_user=False` skips the 401 for a module that checks the user
  itself.
  The 401 is not the authentication check: it never runs on a single-tenant app,
  and a child app mounted by hand takes the tenant its parent resolved without
  asking for a user. Guard each route with `RequiresPermission` as usual.
- **`configure`** stores the mode on the module's services and refuses to start
  when `default_tenant` or `TenantMiddleware(fixed=...)` names anything but
  `"default"`: the module's migrations file existing rows there.
- **`install_guard`** makes an ORM statement or flush on the module's tenant
  tables raise `TenantUnboundError` when no tenant is bound, on single-tenant
  apps too. Mark a deliberate cross-tenant read with `tenancy.all_tenants(stmt)`.
  Core statements over `__table__` and `text()` are not seen: give them a
  `tenant_id` predicate.
- **`scope(tenant_id)`** binds a tenant in a job. Unlike `tenant_context()` it
  refuses to replace a different tenant that is already bound.
- **`vary_on_tenant(response, request)`** adds the headers that picked the tenant
  to a public response's `Vary`.

### Scoping a new module's tables

A table without `MultiTenantMixin` is shared by every organisation. With
`multi_tenant` on, `smpy doctor` and a dev boot warn about it (`SM038`, one
finding per module of the app, listing the tables). A table is fine when:

- its model has `MultiTenantMixin`;
- it is a child of a scoped table in the same module: it has a required foreign
  key to it, and you only read it through that parent. A foreign key to another
  module's table, or an optional one, does not count;
- its model says it is shared on purpose: `__tenant_scope__ = "global"` as a
  class attribute.

The framework's own bundled plugins are skipped (told apart by their
distribution metadata, not by name). So are modules installed from a
package index, a wheel or git, your own included: only source you hold (workspace members, editable and
local-path installs) is checked.

`smpy new --tenancy` scaffolds the sample `hello` module tenant-scoped, and
`smpy create-module` follows the app: it reads `SM_MULTI_TENANT` from the
process environment, then the app root's `.env`, then `.env.example`. Pass
`--tenancy` or `--no-tenancy` to override. A scoped module has
`MultiTenantMixin` on its model, `Depends(require_tenant())` on its routers,
`tenant_role(...)` mappings (organisation owners and admins get every
permission of the module, members only `view`) and a test that two
organisations cannot list, read, change or delete each other's rows. The API
tests use `tenant_client`, so they skip when the `tenants` module is not
installed; the service-level tests run in `tenant_context(...)` either way.

## Tenant roles

A membership role — `owner`, `admin` or `member` — reaches the request
principal as `tenant:<role>`, for the active tenant only, so a tenant `admin`
is never the platform `admin`. The vocabulary lives in core, so a module maps
these onto its own permissions without depending on `tenants`:

```python
from simple_module_core.access.tenancy import TenantRole, tenant_role


def register_permissions(self, registry):
    registry.map_role(tenant_role(TenantRole.MEMBER), ["files.view", "files.upload"])
    registry.map_role(tenant_role(TenantRole.ADMIN), ["files.manage"])
```

`tenant_role()` rejects a name outside `TenantRole`, so a typo fails at boot
rather than granting nothing. `TENANT_ROLE_PREFIX` and `is_tenant_role()` are
there for code that inspects a principal's roles. A role maps only what it is
given — map `owner` and `admin` too if they should hold a member's
permissions.

Role→permission grants stay global and combine with these mappings: a user's
platform roles and their active `tenant:<role>` resolve through the same
registry, additively. The `tenant:` prefix is reserved — the `users` `Role`
model refuses a name that starts with it, so no platform role (and no
`RolePermission` row, and nothing `sync_admin_all_permissions` writes) can
collide with a tenant role (#377).

## Feature flags

`is_flag_enabled`, `flag_enabled` and `require_flag` read the request's tenant
(`request.state.tenant_id`), so a per-tenant override beats the system value,
which beats the definition default. Boot hydration loads every tenant's
overrides with no tenant bound — deliberately cross-tenant (the table is not
`MultiTenantMixin`), so keep it that way. No tenant role holds
`feature_flags.manage`; the tenant-override admin screens are platform-only.

## Settings

`settings` keeps its explicit `(scope, scope_id, key)` rows — no mixin. A key
declared `tenant_overridable` can be changed by a tenant owner/admin for their
active tenant (`/api/settings/tenant/current/{key}`, `settings.tenant.edit`);
the platform routes take a tenant id from the URL and 404 an unknown one. Every
write publishes a per-(tenant, key) notice on the `settings.values`
invalidation channel. See [settings](/modules/settings#tenant-overridable-keys).

`branding` builds on it: a tenant overrides its name, colour, design pack,
footer caption and images, resolved per request with a tenant-keyed cache that
listens on that channel; anonymous visitors get the subdomain's tenant's theme.
See [branding](/modules/branding#per-tenant-branding).

Screens that take a tenant id from the URL can vet it without importing
`tenants`: the module publishes `app.state.tenant_exists`, and
`await simple_module_core.access.tenancy.tenant_exists(app, tenant_id)` answers
`True`/`False`, or `None` when no module can say (the id is then accepted).
`feature_flags` uses it to 404 on an unknown tenant when setting or listing
overrides; clearing stays unvalidated so a stale override can still be removed.

In the same way the module publishes `app.state.tenant_slug`, and
`await simple_module_core.access.tenancy.tenant_slug(app, tenant_id)` answers the
tenant's slug, or `None` when the id is unknown or no module owns tenants.
`GET /api/_meta/whoami` returns it as `tenant_slug` for the request's resolved
tenant, so clients such as the project CLI can show and accept a slug.

## Audit log

`audit_log` stamps every entry with the tenant bound when the write flushed,
`NULL` when none was (#372); the table is platform-wide, read with a tenant
filter. A platform admin's actions are attributed to their **active**
organisation when one is active — the write itself is scoped to it — and to the
platform only when nothing is bound. See [audit_log](/modules/audit_log#multi-tenancy).

## Deleting tenants

Tenant deletion publishes `TenantDeleted` through
`bus.publish_durable_or_inline` in the same transaction that removes the
tenant, memberships and invitations. With the `background_tasks` outbox
transport installed, delivery is durable and eventual (retried until it
succeeds). Without it, the durable handlers run inline in the deleting
transaction, so their row purges commit or roll back with the tenant row;
backend objects are then deleted after commit by an `on_commit` callback,
which is best-effort: a failure there is logged with the object keys, and
the hourly `file_storage.reap_objects` task removes the orphaned objects once
`background_tasks` is enabled. Either way, public file downloads check the
tenant directory (cached for 60 s per worker, forgotten on `TenantDeleted`)
and return 404 when the tenant no longer exists.

Every owner of tenant data must register
`bus.subscribe_durable(TenantDeleted, handler)` in `register_event_handlers`,
including when `app=None` in the worker. Import the event from
`simple_module_core.tenant_events`; no dependency on the `tenants` plugin is
needed. Delete only `event.tenant_id`'s rows, using `tenant_context` for
`MultiTenantMixin` tables, and hard-delete soft-deleted rows too. Explicit
scope tables need matching scope and tenant predicates. Handlers must tolerate
repeated deliveries and must never commit `ctx.db`; the outbox owns that
transaction. Backend object deletion belongs after commit and must also be
idempotent. File storage writes a second durable cleanup event containing the
backend keys in the same transaction that hard-deletes its rows. Only after
that transaction commits does the second handler remove originals, thumbnail
variants and unfinished multipart uploads; backend failures retry from the
persisted manifest rather than losing the keys.

The framework registers cleanup of tenant-scoped `Setting` rows in both host
and worker, even if the settings UI plugin is disabled. This includes branding
overrides; branding's uploaded files belong to file storage cleanup. System
and user settings and other tenants' rows are preserved. Feature flags also
purges its tenant-scoped persisted overrides; system overrides survive.

Audit entries are deliberately retained for historical accountability. Their
original `tenant_id` remains the historical tenant marker even after the live
tenant row disappears; readers must not require a live tenant join to display
these entries. Deletion does not reassign audit entries to another tenant or
to the platform, and audit retention policy still applies independently.

## Testing

The `simple_module_test` plugin ships `tenant_client` (needs the `users` and
`tenants` modules): a factory yielding a client signed in as a fresh user with
`role` in a new tenant — or in `tenant_id=` — with that tenant active.

```python
async def test_isolation(tenant_client):
    async with tenant_client() as a, tenant_client("member") as b:
        await a.client.post("/api/things", json={"name": "x"})
        assert (await b.client.get("/api/things")).json() == []


async def test_same_tenant(tenant_client):
    async with (
        tenant_client("owner") as (owner, tenant_id, _),
        tenant_client("member", tenant_id=tenant_id) as (member, _, member_id),
    ):
        ...
```

### Source and `Vary`

The middleware records where the tenant came from on
`request.state.tenant_source`: `fixed` (`default_tenant`), `subdomain`,
`header` (a member's explicit per-request choice), `session`, `claim` (the
principal's `tenant_id`), `anon_header` (anonymous requests only),
`resolver` (a custom resolver that returned a bare string), or `None` when no
tenant was bound. Use it to tell a deliberate per-request choice from an
ambient session default.

A resolver may return `str | None` (source `resolver`), a
`(tenant_id, source)` pair, or `TenantResolution(tenant_id, source, vary)` from
`simple_module_hosting.pipeline.middleware`. `vary` lists the request headers the answer
depended on; the middleware merges them into the response `Vary` (existing
entries are kept, duplicates are dropped case-insensitively, `Vary: *` is left
alone). The `tenants` resolver reports `Host` when subdomains are enabled and
the tenant header whenever it is configured, even if the answer was `None`, so
a shared cache cannot serve one tenant's response to another.

The rules for the merged header:

- Every `Vary` line already on the response is merged into one, and a `*` in
  any of them is never dropped.
- `tenant_source` is `None` whenever no tenant is bound, whatever the resolver
  reported as its source.
- A tenant taken from the principal's `tenant_id` claim varies on
  `Cookie, Authorization`: the claim came from whichever credential
  authenticated the request.
- The `tenants` resolver adds `Cookie` whenever a user is signed in, on every
  branch — subdomain, header and session, resolved or not — since membership
  is checked against the signed-in user (and the session cookie also carries
  the stored choice). An anonymous request does not vary on `Cookie`, so an
  anonymous public page stays cacheable.

A route that builds its own cache headers reads the same list with
`tenant_vary(request)` (see [For module authors](#for-module-authors)).

## Unique keys

On a tenant-scoped table every business key is per tenant: put `tenant_id` in
the unique index (`Index(..., "tenant_id", "slug", unique=True)`). `make
doctor` reports violations as `SM024`.
