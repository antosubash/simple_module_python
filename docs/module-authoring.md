# Module authoring guide

This is the reference for authoring a module that is installable from PyPI
**or any git repo** and assembled into a host by the `smpy create-host`
scaffold. It describes the
contract a module must follow, the env-var conventions, the migration
workflow the host developer uses, and the API-version / semver rules.

## Anatomy of a module package

Optional frontend registration entries can contribute page panels, replace layout
chrome, add menu icons and supply settings controls through one typed registry.
See [Frontend extension points](frontend/extensions.md) for registration, slot
contracts, lazy loading and the host startup wiring.

```text
modules/<name>/
├── pyproject.toml
├── <name>/
│   ├── __init__.py, py.typed, module.py
│   ├── models.py                 # or models/; discovered by name
│   ├── contracts/                # public SQLModel DTOs and extension contracts
│   ├── core/                     # constants.py, settings.py, services.py, errors.py
│   ├── web/                      # deps.py, service.py (or services/), private schemas
│   │   └── endpoints/            # api.py, views.py
│   ├── pages/                    # Inertia pages, generated API client + types
│   ├── locales/                  # <lang>.json
│   ├── ui/                       # components/, hooks/, utils/ (when needed)
│   └── tasks.py, theme.css, styles.css  # optional root lookup files
└── tests/
    ├── conftest.py                # module-wide fixtures
    ├── core/module/test_<name>_module.py
    ├── core/contracts/test_<name>_schemas.py
    └── web/crud/test_<name>_crud.py
```

Every module uses this layout;
see [Module layout](module-layout.md) for the exact root contract and shim policy.
Area initializers contain only a docstring; private helpers live in their area.
Tests have no `__init__.py`. Pytest runs in `importlib` import mode, so basenames may
repeat across modules; the scaffold still prefixes them (`test_<name>_*.py`). Keep module-wide fixtures in `modules/<name>/tests/conftest.py`. JS tests stay in `tests-js/`.

### Standalone vs in-repo: `.github/` workflows

`smpy create-module` ships a `.github/` with `ci.yml` + `publish.yml` (PyPI
trusted-publishing on a `v*` tag) — useful when the module lives in its **own
repo**. When you scaffold a module **inside an existing repo/host** (the
documented `modules/*` monorepo layout), the CLI omits `.github/` by default:
GitHub only runs workflows from the repository-root `.github/workflows/`, so a
nested per-module one never runs, and `publish.yml` would be a publish footgun.
Pass `--standalone` to force the workflows for a module destined for its own
repo. See GH #210.

## Distributing via git

A module does not need PyPI. Any git repo whose package declares
`[project.entry-points.simple_module]` is installable:

```bash
smpy add git+https://github.com/you/your-module@v1.2.0
```

This writes a normal named dependency plus a `[tool.uv.sources]` redirect
into the host's `pyproject.toml`, runs `uv sync`, regenerates the module
pages manifest, and verifies the entry point. `uv.lock` pins the exact
commit SHA, so builds stay reproducible.

**Release tags.** Tag releases `vX.Y.Z` where the version matches the
package's `pyproject.toml` — the tag is the release. `smpy update` finds the
newest tag satisfying the host's declared range and rewrites the pin.
Branch pins (`@main`) are dev-mode: they re-lock to the newest SHA on
update and are labeled as such.

**Multi-module repos.** A repo may carry several modules (the `modules/*`
monorepo layout). `smpy add git+URL` without `#subdirectory` scans the repo
and offers a picker (`--module a,b` / `--all` non-interactively). All
modules installed from one repo share one pinned ref, and `smpy update`
moves them together — tag the repo as a unit.

**What the repo must contain.** The scaffold from `smpy create-module
--standalone` is already correct: the entry point, package sources (including
`pages/`) shipped in the wheel, and a `v*`-triggered publish
workflow (optional for git-only distribution). Frontend assets need no npm
publishing — the host aliases the module's npm name onto its installed
package directory.

**Private repos.** Authentication is git's job: SSH keys, credential
helpers, or tokens in CI. If `git clone` works in your shell, `smpy add`
and `uv sync` work too.

### Service types: concrete class, not Protocol

Export public service types through `<module>.contracts` and have consumers
type-hint against it. Do **not** ship a `contracts/service.py` with an
`IFooService` Protocol by default — it's dead boilerplate when there's only
one implementation.

Add a Protocol only when the module is a real extension point with multiple
interchangeable implementations that an operator can swap at runtime. The
canonical example is `file_storage.StorageBackend`: it has a registry, two
shipped implementations (`FilesystemBackend`, `S3Backend`), and tests that
mock against the Protocol. If none of those apply to your module, skip it.

### Service errors: domain exceptions

Services raise domain exceptions derived from a per-module base error in
`<module>/core/errors.py`; they must not raise `HTTPException`.
Keep the failure and its context independent of HTTP so CLI commands, tasks
and durable handlers can reuse the same business logic.

Follow `file_storage`: implement the HTTP mapping in the endpoint layer or
install handlers from `register_exception_handlers(app)`. Preserve each
endpoint's status, JSON body, headers and translation keys when migrating an
existing service. Translate messages at the request boundary. Endpoint-level
`HTTPException` remains appropriate for pure request validation. Inertia forms
may catch domain errors to report field errors or redirect instead.

For a custom exception handler that needs the standard error response, import
the public `render_error_page` from `simple_module_hosting` (#684):

```python
from simple_module_hosting import render_error_page


async def handle_module_error(request, exc):
    return await render_error_page(request, exc.status_code, detail=str(exc))
```

Its stable signature is
`render_error_page(request, status_code, detail, headers=None, *, required_permission=None)`.
It uses the framework's content negotiation: API clients receive
`{"detail": detail}`, while browser navigations and Inertia visits receive the
standard `Error` page with shared layout props. Both retain the status and
supplied headers (for example, `Retry-After`). `required_permission` optionally
names a missing permission on a 403 page. Rendering failures fall back to JSON.
Modules need no imports from private hosting modules.

### Constraint violations: `IntegrityError` to 409

A delete that another module's row still references (`ondelete="RESTRICT"`), or an insert that loses a unique-key race, raises `sqlalchemy.exc.IntegrityError` at `flush()`. Nothing maps it, so the client gets a bare 500. Catch it in the service, inside a savepoint so the request's session stays usable, and raise a domain error that the endpoint layer turns into 409:

```python
from sqlalchemy.exc import IntegrityError


class ContactInUse(ContactsError):  # core/errors.py
    """Another record still refers to this contact."""


async def delete(self, contact: Contact) -> None:
    contact_id = contact.id  # read before the savepoint: a rollback can expire the instance
    try:
        async with self.db.begin_nested():  # savepoint: a failure leaves the session usable
            await self.db.delete(contact)
            await self.db.flush()
    except IntegrityError as exc:
        raise ContactInUse(contact_id) from exc


# module.py
from simple_module_hosting import render_error_page


async def handle_in_use(request, exc: ContactInUse):
    return await render_error_page(request, 409, detail="Contact is still referenced")


class ContactsModule(ModuleBase):
    def register_exception_handlers(self, app: FastAPI) -> None:
        app.add_exception_handler(ContactInUse, handle_in_use)
```

Do not echo `str(exc)` to the client: it names constraints and values. Checked on SQLite and the same on Postgres; SQLite enforces foreign keys because the framework turns the pragma on.

### Minimal `pyproject.toml`

```toml
[project]
name = "simple_module_my_module"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
  "simple_module_core>=1.0,<2.0",
  "simple_module_db>=1.0,<2.0",
  "simple_module_hosting>=1.0,<2.0",
]

[project.entry-points.simple_module]
my_module = "my_module.module:MyModule"
```

### Minimal `module.py`

```python
from simple_module_core import ModuleBase, ModuleMeta


class MyModule(ModuleBase):
    meta = ModuleMeta(
        name="MyModule",
        route_prefix="/api/my-module",
        view_prefix="/my-module",
        depends_on=[],  # other module names
        requires_framework=">=1.0,<2.0",  # framework API range
    )
```

Both prefixes default to `""`, so existing modules that register absolute paths
keep their URLs. Declare prefixes explicitly as above; retain existing values
when adopting conventional routers. Scaffolds declare dash-separated prefixes
for both API and view routes.
`name="MyModule"` remains the render-key and dependency identity; table names
are unchanged and remain the model author's responsibility.

During discovery, an omitted version comes from the distribution owning the
`simple_module` entry point, including editable installs. The distribution name
need not match the package. Classes instantiated outside discovery keep the
`"1.0.0"` fallback. An explicit `version=` wins. Discovery replaces only the
instance's frozen metadata, leaving the shared class metadata unchanged.

The default `register_routes(api_router, view_router)` includes the `router`
objects in `<package>.web.endpoints.api` and `<package>.web.endpoints.views`
when those modules exist. The host applies the metadata prefixes and tags once.
Absent endpoints are skipped; errors importing an existing endpoint fail boot.
Override the hook for extra routers, custom ordering or a different layout.
The default `locale_dirs()` discovers `<package>/locales` under the lowercase
last package component (`acme.billing` uses `billing`); override only for custom
directories/namespaces or to opt out.

The scaffold declares one `Permissions(PermissionCatalogue, group=...)` enum in
its constants and sets `permissions = Permissions` on the module. The base
permission hook registers every member; guards reference the same string enum.
Override the hook only to add behavior, calling `super()` to retain catalogue
registration. See [Permissions](framework/permissions.md). Render literal
`"MetaName/Page"` keys directly: the hardcoded-string checker verifies the owning
module and TSX file, so new `PAGE_*` aliases are unnecessary. Existing constants
and explicit registration hooks remain supported.

### Depending on another in-repo module

A module that imports another module of the same workspace (`from contacts.contracts import ...`) needs all three of these; `make doctor` does not tell you if one is missing:

1. `depends_on=["Contacts"]` in `ModuleMeta`, so discovery loads `Contacts` first. A dependency cycle is an error; see [two modules that talk both ways](/framework/events#two-modules-that-talk-both-ways) for the way out.
2. The distribution in the depending module's `pyproject.toml`: `dependencies = [..., "simple_module_contacts"]`.
3. A workspace source for it in the same file, or `uv sync --all-packages` fails with "is included as a workspace member, but is missing an entry in `tool.uv.sources`":

```toml
[tool.uv.sources]
simple_module_contacts = { workspace = true }
```

Import only the other module's `contracts/` (its public surface), never its tables or services.

### Administrative screens

Declare administrative routing and presentation once with `AdminSurface`:

```python
from simple_module_core import AdminSurface, ModuleBase, ModuleMeta


class MyModule(ModuleBase):
    meta = ModuleMeta(
        name="MyModule",
        view_prefix="/my-module",  # public pages
        admin=AdminSurface(
            prefix="/admin/my-module",
            routes="my_module.admin.views:router",
            menu_group="Access",
            menu_group_key="ui.nav_groups.access",
        ),
    )
```

The base `register_admin_routes` imports that router. Omit `routes` to use
`<package>.web.endpoints.admin:router`, or override the hook for custom wiring.
The surface supplies `admin_view_prefix`; conflicting explicit prefixes fail at
construction. Prefixes must start with `/` and have no trailing slash.

Menu items registered by this module, including per-request providers, inherit
`MenuSection.ADMIN_SIDEBAR` and the surface's group only when their URL is the
prefix or lies below it. Explicit sections and nonempty groups/translation keys
win. Public items and other modules are unaffected. Declare each item's URL,
label and guards as usual; the surface creates no menu items or permissions.

After `make gen-pages`, module page loaders supply `AdminLayout` for pages with
no explicit layout when the destination URL lies under the surface. This works
with existing host page resolvers and follows Inertia navigation between public
and admin URLs. Explicit page layouts (including `[]` or `null`) win. Customize
`layout` with a JS `module:NamedExport` pair; the default is
`@simple-module-py/ui/layouts/AdminLayout:AdminLayout`.

Existing `admin_view_prefix` + `register_admin_routes`, explicit menu sections
and `Page.layout` remain supported unchanged. All-admin modules can keep their
existing `view_prefix="/admin/..."` wiring, or put their admin router in a
surface and leave their ordinary view router empty. Do not mount the same router
through both hooks.

The prefix is a URL convention, not a permission: nothing under `/admin` is
gated automatically. Guard these routes with the same dependencies you would
use anywhere else, and give the menu item a matching `permissions=` so it is
not offered to accounts whose click would 403.

Point the menu item at the canonical path — the trailing-slash form when the
index is registered at `"/"`. Linking to the bare prefix costs a 307 on every
navigation, which `test_menu_urls_are_canonical` will fail you for.

## API stability contract

`simple_module_core` exposes `FRAMEWORK_API_VERSION` (PEP 440 string). At
boot the host rejects any installed module whose
`Meta.requires_framework` spec does not accept the current framework
version, raising `FrameworkVersionError` with the offending modules named.

**Public surface** (breaking changes bump the major version):

- `ModuleBase`, `ModuleMeta`, and every `register_*` hook signature
- All `*Registry` classes (`MenuRegistry`, `PermissionRegistry`,
  `FeatureFlagRegistry`, `HealthRegistry`)
- `EventBus.publish`, `.publish_nowait`, `.subscribe`
- `create_module_base`, `build_module_metadata`, `make_include_object`
- Model mixins: `AuditMixin`, `SoftDeleteMixin`, `MultiTenantMixin`,
  `VersionedMixin`
- `create_app()` entry point (`simple_module_hosting`)

**Internal** (free to change without bumping major):

- `app_builder._phase_*` helpers and middleware ordering
- Discovery internals beyond the `discover_modules()` signature
- Inertia plumbing
- Logging format

## Feature flags

Declare flags as module-level constants so every consumer imports the
same object instead of retyping the string name, then register them in
`register_feature_flags`. All the helpers are tenant-aware: they read
`request.state.tenant_id` (populated by `TenantMiddleware`) and resolve
tenant override > system override > definition default. They accept
either a `FeatureFlagDefinition` (preferred) or the raw name.

```python
# my_module/core/constants.py
from simple_module_core import FeatureFlagDefinition

FLAG_BULK_IMPORT = FeatureFlagDefinition(
    name="my_module.bulk_import",
    description="Enable CSV bulk import",
    default_enabled=False,
)
```

```python
# module.py
from simple_module_core import FeatureFlagRegistry, ModuleBase

from my_module.constants import FLAG_BULK_IMPORT


class MyModule(ModuleBase):
    def register_feature_flags(self, registry: FeatureFlagRegistry) -> None:
        registry.add(FLAG_BULK_IMPORT)
```

```python
# web/endpoints/api.py — four ways to consume, all accept the constant directly
from typing import Annotated
from fastapi import APIRouter, Depends, Request
from simple_module_core import feature_flag, flag_enabled, is_flag_enabled, require_flag

from my_module.constants import FLAG_BULK_IMPORT

router = APIRouter()

# 1. Attribute-style decorator — 404 when off
@router.post("/bulk")
@feature_flag(FLAG_BULK_IMPORT)
async def bulk_import(request: Request, payload: BulkPayload): ...

# 2. FastAPI dependency — 404 when off
@router.post("/bulk-alt", dependencies=[Depends(require_flag(FLAG_BULK_IMPORT))])
async def bulk_import_alt(...): ...

# 3. Inject the value into your handler
@router.get("/")
async def list_items(
    bulk_on: Annotated[bool, Depends(flag_enabled(FLAG_BULK_IMPORT))],
):
    if bulk_on: ...

# 4. Check ad-hoc inside any handler that already has Request
@router.get("/dashboard")
async def dashboard(request: Request):
    if is_flag_enabled(request, FLAG_BULK_IMPORT): ...
```

The `@feature_flag(...)` decorator requires the handler to declare a
`request: Request` parameter (FastAPI injects it automatically) so the
gate can read the tenant context; decorating a handler without one
raises `TypeError` at import time.

Outside of an HTTP request (background tasks, CLI), pass the registry and
tenant explicitly: `registry.is_enabled(FLAG_BULK_IMPORT.name, tenant_id=tenant)`.

## Settings

Modules without configuration need no settings class or `register_settings` hook.
The scaffold omits both by default; use `smpy create-module <name> --with-settings`
(or `make new-module name=<name> ARGS=--with-settings` in this repo) to include them.

For configurable modules, subclass `simple_module_core.settings.settings_base.DbBackedSettings`
and call `register_module_settings(app, package, SettingsCls, services_factory)`
from `register_settings(app)`. The host hydrates settings from the database before
`on_startup` and mounts the services on `app.state.<module_package_lower>`.
Edit configuration in the admin settings editor; new module configuration must
not read environment variables. Secrets and process wiring are the exceptions.
`SM012` warns only when a module overrides the hook without mounting its state.
Hosts can declare
`SM_MODULES_ENABLED='["Auth","MyModule"]'` to load only a subset of
installed modules.

## Migrations workflow

Migrations live **in the host scaffold** (`<host>/migrations/versions/`),
not inside the module package. The module ships its SQLModel tables only;
the host developer generates a migration each time a new module is
installed or a module's models change:

```bash
pip install simple_module_my_module
alembic revision --autogenerate -m "add my-module"
# review the generated file
alembic upgrade heads
```

For data changes that autogenerate cannot capture, register a recipe in the
`simple_module.data_upgrades` entry-point group. The
[lifecycle recipe contract](./framework/lifecycle.md#check-data-compatibility-db)
describes the callable and the single-registration requirement for automatic
remediation hints.

The host's `env.py` (scaffolded from the framework's template) calls:

```python
from simple_module_db import build_module_metadata, make_include_object

target_metadata = build_module_metadata()  # every installed module
include_object = make_include_object(target_metadata)
```

`build_module_metadata()` imports each installed module's `<pkg>.models`
submodule via `importlib` — the same mechanism works for editable installs
and pip-installed wheels, so the flow does not change when moving from
local development to production.

`make_include_object(metadata)` returns an Alembic `include_object` filter
that allowlists only tables owned by installed modules. Any host-defined
table (e.g. a user table the host dev added directly) is preserved
untouched by autogenerate.

### Reviewing a revision autogenerated on SQLite

`make migration` runs against whatever `SM_DATABASE_URL` points at, which is
SQLite by default. SQLite is forgiving, so a revision generated there can fail
on PostgreSQL while `alembic check` and the boot check report clean. Review each
generated file against this checklist before treating it as portable
([GH #342](https://github.com/antosubash/simple_module_python/issues/342)):

1. **Boolean defaults.** A Boolean `server_default` must be `sa.false()` /
   `sa.true()`, never `sa.text('0')` / `sa.text('1')` — PostgreSQL rejects an
   integer default on a boolean column (`DatatypeMismatch`). The framework's
   `render_item` and `process_revision_directives` hooks (already wired in the
   scaffolded `env.py`) rewrite these for you; check any revision written
   without them, and always write `server_default=sa.false()` on the model.
2. **Expression indexes.** SQLite cannot reflect `Index(..., text("lower(email)"))`,
   so autogenerate skips it and `alembic check` cannot see it. The revision hook
   re-emits the expression indexes of every table a revision creates, so an
   initial schema needs nothing. When the models declare an expression index the
   database does not have (one added to an existing table), autogenerate on
   SQLite logs a banner naming it, and `make doctor` reports it as `SM026`
   (SQLAlchemy's and Alembic's own warnings about declared expression indexes
   are silenced, since the hook covers them). Add it to the revision by hand
   (`op.create_index(..., [sa.text("lower(email)")], if_not_exists=True)`) and
   confirm with the PostgreSQL round trip below; in an app without that make
   target, point `SM_DATABASE_URL` at a PostgreSQL database, run `make migrate`,
   then `uv run alembic -c host/alembic.ini check`, which reports a missing
   index. The warning is deliberately not an error:
   SQLite can neither confirm nor refute the drift, and PostgreSQL is the actual
   gate. Prefer writing an ordered index column as
   `sa.desc(sa.column("col"))` over `sa.text("col DESC")` or `sa.desc("col")`:
   the latter two are expressions to Alembic, and while the host's include filter
   suppresses the false SQLite change when only the ordering differs, the column
   form needs no filter and stays out of `SM` expression-index warnings
   ([GH #869](https://github.com/antosubash/simple_module_python/issues/869)).
3. **Enum types on downgrade.** `op.drop_table` leaves the PostgreSQL
   `CREATE TYPE` behind, so `downgrade` then `upgrade` fails with
   `DuplicateObject`. Autogenerate never emits the drop. Finish `downgrade()`
   with the helper, which is a no-op off PostgreSQL:

   ```python
   from simple_module_db import drop_enums_if_postgres


   def downgrade() -> None:
       op.drop_table("orders_order")
       drop_enums_if_postgres(op, "orders_status")
   ```

4. **`SAEnum` server defaults use the member name.** For
   `sa.Enum(Status)` the stored label is the member *name*
   (`server_default="PUBLISH"`), not its value (`"publish"`). SQLite accepts
   either; PostgreSQL rejects the value with `invalid input value for enum`.
   (A `StrEnum` column whose runtime type sets `values_callable` stores the
   *value*; `render_item` freezes whichever labels the runtime type uses, so
   match the default to the column's labels.)

Prove it on PostgreSQL before merging. Create a disposable database once
(`createdb sm_migrations_check` on the shared dev Postgres), then:

```bash
make migrations-roundtrip-pg   # upgrade heads, downgrade base, upgrade heads, alembic check
```

CI runs the same target on a Postgres service (`migrations-roundtrip-pg` job in
`pr.yml`), so a revision that only works on SQLite fails the PR.

### Postgres extensions and column types

A module that stores `ltree` paths or `tsvector` documents overrides
`db_extensions()` (`return ["ltree"]`) and declares columns with
`simple_module_db.models.types.LTree` / `TSVector`. The host's `env.py` creates the
extensions before any revision runs, and the types fall back to `TEXT` on
SQLite. See [Extensions and column types](/database/extensions).

### Multi-module branches

Each module's first revision should set a `branch_labels` tuple matching
the module name:

```python
# migrations/versions/<id>_initial_my_module.py
branch_labels = ("my_module",)
```

The label gives the revision a stable, readable name you can target
(`alembic downgrade my_module@<rev>`, `alembic upgrade my_module@head`), and
it is what the Doctor's migration list shows as the owning module. It does
**not** isolate the module's history. `alembic revision --autogenerate` sets
`down_revision` to the current head, so every module's first revision chains
linearly off the previous one, and a label on a revision that has a
`down_revision` does not make it a separate branch. `<label>@base` resolves to
the base of the *chain*, so `alembic downgrade my_module@base` rolls back every
revision beneath it, other modules' included.

To remove one module's schema safely:

- If the module's revisions are the latest in the chain (no other module has
  added a revision above them), downgrade to the `down_revision` of the
  module's *first* revision: `alembic downgrade <that down_revision id>`.
- Otherwise write a dedicated migration that drops that module's tables (and
  their dependents), so history stays linear and other modules are untouched.

## Frontend assets

Modules may ship TSX pages in `my_module/pages/*.tsx`. On host boot (and on
`make gen-pages`) the framework emits:

- `client_app/modules.manifest.json` — machine-readable paths
- `client_app/modules.generated.ts` — per-module `import.meta.glob`
  calls with absolute paths resolved via `importlib.resources`
- `client_app/modules.generated.css` — Tailwind `@source` entries, plus an
  `@import` per module-shipped stylesheet (see [Styling](#styling))
- `client_app/modules.assets.json` — the per-module asset record that
  `vite.config.ts` builds its `server.fs.allow` entries (and the optional
  `#module/<pkg>` aliases) from

Vite's `server.fs.allow` is extended to cover each installed module's
package root, so pages shipped inside a wheel work for the dev server and
production build alike.

**Inertia pages never need pre-bundling.** The consuming host's Vite build
compiles `pages/*.tsx` straight out of the installed wheel (via
`modules.generated.ts` + `server.fs.allow`). `static/dist/` +
`static_mounts()` exist only for assets *outside* that pipeline — vendor JS,
standalone widgets, images. Build them with `smpy module build` (see
[Developing out-of-tree](#developing-out-of-tree)) and expose them via
`ModuleBase.static_mounts()`:

```python
from importlib.resources import files


class MyModule(ModuleBase):
    def static_mounts(self):
        root = files("my_module")
        return {"/modules/my-module/static": root / "static" / "dist"}
```

The host mounts each entry as `StaticFiles` during boot.

### Importing another module's TS/TSX

Use the sibling's default alias, derived from its Python package name, or
the explicit `name` in its optional `package.json`:

```tsx
import { BlockRegistry } from '@simple-module-py/pagebuilder/ui/components/blockRegistry';
```

The host builds that alias from `modules.assets.json` and points it at the
sibling's **Python package directory** (`my_module/`). So everything after the
package name is a path *inside* that package — `ui/components/…`, `pages/…`,
mirroring the layout in [Anatomy of a module package](#anatomy-of-a-module-package).

That anchor is forced rather than chosen, and it is worth understanding because
the obvious alternative silently half-works:

| | wheel install | workspace / editable |
|---|---|---|
| Python package | `site-packages/foo/` | `modules/foo/foo/` |
| `package.json` | `site-packages/foo/package.json` | `modules/foo/package.json` |
| module root | **does not exist** | `modules/foo/` |

A wheel ships `site-packages/foo/**` and nothing above it. A manifest inside
the Python package ships automatically; existing root manifests use a Hatch
force-include to land there. The source-tree module root
therefore does not survive installation, and the Python package directory is the
only anchor both layouts share.

This means the shape npm gives you for a workspace member is the wrong one:

```tsx
// ✅ same file in both layouts
import x from '@simple-module-py/foo/ui/components/Widget';

// ❌ workspace-only. npm symlinks @simple-module-py/foo -> modules/foo/, so
//    this happens to resolve in a checkout and breaks once foo is wheel-installed.
import x from '@simple-module-py/foo/foo/ui/components/Widget';
```

Declare the sibling in the Python module dependencies so discovery orders it
correctly. No npm peer declaration is required. The alias resolves to source
and is excluded from pre-bundling.

The versioned `@simple-module-py/vite-plugin` reads the generated asset manifest
and configures aliases for both JS and CSS. Upgrade the package with the rest of
the framework to receive resolver fixes. Older copied Vite configs continue to
work; adopt the plugin using the [migration guide](frontend/module-tooling-migration.md).

### Importing host UI components

App-specific modules often need components that live in the host app (such as a
custom `AppShell` or navigation layout under `host/client_app/`). Use the
framework-provided `#host/*` alias, which points at the host's `client_app/`
directory:

```tsx
import { AppShell } from '#host/layout/AppShell';
```

- **Vite:** `@simple-module-py/vite-plugin` automatically registers `#host`
  pointing at `host/client_app/` (after any explicit `#host` alias in your
  `vite.config.ts`), so both workspace- and wheel-installed module pages bundle
  and hot-reload without per-app Vite config. If you customize `#host/*` in
  `tsconfig.json` (for example to `./src/*`), add a matching `#host` alias in
  `vite.config.ts` so TypeScript and Vite resolve to the same directory.
- **TypeScript:** `smpy new` scaffolds `"paths": { "#host/*": ["./*"] }` in
  `host/client_app/tsconfig.json`. For existing apps that have not added it yet,
  `smpy gen` and `smpy host typecheck` inject `#host/*` into the generated
  module tsconfigs automatically (while preserving any existing host `paths`).
  If a module provides its own authored `tsconfig.json` (which overrides the
  generated config), ensure the host's `tsconfig.json` declares
  `"#host/*": ["./*"]` and extend it — or, if the module defines its own
  `compilerOptions.paths` (which replaces inherited `paths` in TypeScript),
  include `"#host/*": ["../../host/client_app/*"]` (relative to the module
  config) alongside the module's other path mappings.

If you are publishing a reusable module intended for multiple hosts with
different directory layouts, prefer an explicit npm package contract instead:
have each host declare a `package.json` `exports` map (for example
`"./layout/*": "./src/layout/*.tsx"`) and list the host package in your
module's `peerDependencies`.

## Styling

A module may ship two optional stylesheets beside its `pages/` directory.
Both are auto-detected exactly the way `pages/` is — there is no hook to
override and nothing to register:

```
my_module/
├── module.py
├── theme.css     # optional — @theme tokens, @custom-variant, @font-face
├── styles.css    # optional — component rules, keyframes, vendor CSS
└── pages/
```

`smpy host gen-pages` emits an `@import` for each into
`client_app/modules.generated.css`:

```css
@import "/abs/path/to/site-packages/my_module/theme.css";
@import "/abs/path/to/site-packages/my_module/styles.css" layer(components);
```

**Nothing needs to be added to the host's `styles.css` by hand, and nothing
needs to be added to its `vite.config.ts` either.** The paths are absolute —
resolved through `importlib.resources`, exactly like the `@source` entries in
the same file — so they resolve identically whether the module is a workspace
member or installed from a wheel, under any host config.

That last part is load-bearing. `modules.generated.css` is regenerated from
whatever Python packages are installed, but `vite.config.ts` is *scaffold
output*: written into an app once and then owned and edited there. The two are
versioned independently, so anything the generated file emits must resolve
without host cooperation. Emitting a `#module/<pkg>` alias specifier instead
broke exactly this way — upgrading the Python packages alone made the build
fail on a specifier the app had never written ([#253]).

[#253]: https://github.com/antosubash/simple_module_python/issues/253

Imports are emitted in module discovery order, which is topological by
`ModuleMeta.depends_on`. A module that depends on another can therefore
override its dependency's styles.

### Which file does what

The split is not cosmetic — it is what makes the cascade rules structural
rather than merely documented.

| | `theme.css` | `styles.css` |
|---|---|---|
| Imported | unlayered | `layer(components)` |
| For | `@theme`, `@custom-variant`, `@utility`, `@font-face`, `:root` tokens | component rules, keyframes, vendor CSS |
| Beats a Tailwind utility? | yes | no |

Tailwind v4 expands `@import "tailwindcss"` into
`@layer theme, base, components, utilities`, and **unlayered CSS beats every
layered rule**. So a module shipping a bare `.card { padding: 0 }` unlayered
would silently override `p-4` on that element. But `@theme` blocks *must* be
unlayered to register design tokens at all — a `@theme` inside a layer is
inert. One file cannot satisfy both constraints, so each file gets one job.

`make doctor` catches the two ways to get this wrong: **SM022** flags
`@theme`/`@custom-variant`/`@utility` sitting in `styles.css` (where they do
nothing), and **SM023** flags an unlayered rule in `theme.css` (where it
outranks every utility). Both are warnings — the CSS is legal either way, it
just cascades in a way you probably did not intend.

### Cascade order

```
design-system @theme  <  module theme.css  <  app @theme overrides
```

A module normally *adds* tokens (`--color-map-water`); when it deliberately
redefines a design-system token it wins, and the consuming app still has the
final word from its own `@theme` block below the generated import.

### Packaging

**No packaging change is required.** The module wheel template already
declares `[tool.hatch.build.targets.wheel] packages = ["my_module"]`, and
Hatch includes every file under the package directory — `.css` along with
`.tsx`. An optional dependency-only `package.json` inside the Python package
ships automatically too. An existing module-root manifest still needs a
`force-include` mapping into the package. `static/dist` is gitignored, so an
`artifacts` entry ships it when present without failing the build when absent.

## External asset origins (CSP)

The host ships a strict Content-Security-Policy. If your pages load anything
from another origin — a font CDN, a tile server, a third-party API — declare
it, or the browser blocks the request and your feature silently breaks in
every host:

```python
def register_csp_sources(self, registry):
    registry.add("style-src", "https://rsms.me")
    registry.add("font-src", "https://rsms.me")
```

Only fetch directives can be extended; each source must be a single
origin/scheme token, validated at boot.

Production script directives use a per-request nonce and `strict-dynamic`.
In CSP3 browsers, script host allowlists are ignored: executable scripts in
custom templates must carry <code v-pre>nonce="{{ request.state.csp_nonce }}"</code>, including
external script entries. The Inertia adapter adds it to its module scripts;
imports loaded by those trusted entries inherit trust. Registered script
origins remain in the policy for older browsers; other asset directives
continue to use their allowlists. See [security headers](framework/middleware.md#securityheadersmiddleware).

An origin that comes from a DB-backed setting (a configurable tile server) or
depends on the current request can't be added at boot — the hook runs before
settings hydrate. Register a provider, evaluated per response, receiving either
`(app)` or `(app, request)`:

```python
def register_csp_sources(self, registry):
    registry.add_provider(lambda app: [("img-src", app.state.maps.settings.tile_origin)])
    registry.add_provider(
        lambda app, request: (
            [("connect-src", "https://tiles.example")]
            if request.url.path.startswith("/campaigns/")
            else []
        )
    )
```

Providers must be synchronous and read in-memory state only
(`app.state.<pkg>.settings` or `request`); a raising provider or an invalid pair
is logged once and dropped, leaving the static policy in force.

For origins loaded asynchronously from the database for a specific resource
(e.g. a per-campaign tile server), call `add_csp_source` or `add_csp_sources`
from `simple_module_core` inside the route handler — the origins are validated
immediately (raising `CspSourceError` on invalid input) and folded into that
response's CSP without leaking to other requests:

```python
from simple_module_core import add_csp_source, add_csp_sources


@view_router.get("/campaigns/{campaign_id}")
async def show_campaign(campaign_id: str, request: Request):
    add_csp_source(request, "img-src", "https://tiles.example")
    add_csp_sources(request, [("connect-src", "https://tiles.example")])
    ...
```

Sources must be printable ASCII, as CSP's own grammar requires, so an
internationalised domain is written in its punycode form
(`https://xn--exmple-cua.com`). See
[docs/framework/lifecycle.md](framework/lifecycle.md#register_csp_sourcesregistry).

To make one page *stricter* than the app policy, set `Content-Security-Policy`
on that response (for example `frame-ancestors 'none'` on a public page). The
host keeps it and sends its own policy beside it, and browsers enforce both,
so a response policy can only tighten. Because both apply, a response policy
that restricts `script-src` must allow the page's scripts itself, for example
with a `'nonce-…'` source built from `request.state.csp_nonce`.

## First-run setup steps

A module can declare what an install still needs before it is usable. While
any required step reports incomplete, `SetupMiddleware` redirects every
request to the wizard at `/setup`. The wizard ships with
`simple_module_hosting`: `create_app` mounts its routes and `smpy gen-pages`
registers its page (`Setup/Wizard`), so a host needs no code of its own for it.

```python
from simple_module_core import SetupAction, SetupField, SetupRegistry, SetupStep


async def has_administrator(app) -> bool:
    async with app.state.sm.db.session_factory() as session:
        ...  # return True once satisfied


async def create_administrator(request, data: dict) -> dict:
    ...  # validate `data`, lock, re-check, create; raise HTTPException to refuse
    return {"created": True}


class MyModule(ModuleBase):
    def register_setup_steps(self, registry: SetupRegistry) -> None:
        registry.add(
            SetupStep(
                id="mymodule.administrator",
                title="Create an administrator",
                title_key="mymodule.setup.administrator.title",
                description="An account that can sign in and manage this install.",
                is_complete=has_administrator,
                order=30,
                action=SetupAction(
                    handler=create_administrator,
                    fields=[
                        SetupField(name="email", label="Email", type="email"),
                        SetupField(name="password", label="Password", type="password"),
                    ],
                    submit_label="Create administrator",
                ),
            )
        )
```

The wizard lists every registered step and, for each pending step with an
`action`, renders `fields` as a form. Submitting it POSTs the values as JSON to
`/setup/steps/<step id>`, which calls `handler(request, data)` and returns its
dict. Titles, descriptions, field labels and the submit label reach the page as
backend data, so give each a `*_key` into your module's catalog; an unresolved
key falls back to the literal. A step with no `action` can only be completed
out of band (a CLI command, an environment variable); the host logs each such
required step at boot so an operator facing a form-less wizard can find out why.

A few things are worth knowing before you add one.

**Registering nothing is a valid answer, and it is how a module opts out.** The
`users` module contributes the "first administrator" step, complete once any
local account exists (an install that later loses its last administrator
recovers with `smpy users create-admin`, never through the anonymous form);
`keycloak` deliberately does not, because an install using an external identity provider
has a legitimately empty local users table and a host-level superuser count
would hold it behind the wizard forever.

**An action runs only while its own step is pending.** The wizard answers 404
once setup is complete, and 409 for a step that is already done even while
other steps keep the wizard open. The host migration action rechecks the
database under its migration lock and requires a verified first run. A
configured install behind head must be migrated by its operator before boot.
Every `/setup` mutation also carries the session's CSRF token
(`simple_module_hosting.auth.csrf`); the wizard page sends it for you.

**A first-run form can combine migrations with the next required step.** Set
`SetupAction.validate_before_migrations` to an async `(request, data)` validator
to opt in. It must validate all inputs without reading or writing the schema;
raise `HTTPException(422, detail=...)` for invalid input. The Users action reuses
its email validator and password policy here. On a positively verified
never-migrated database, the wizard displays that action's fields on the
migration step and validates them before running the existing locked migration
action. It then invokes the follow-up handler only if its step is still pending.
The handler must retain its own validation, lock and transactional re-check.
Neither validation nor selection runs the follow-up handler before migration.

Migration failures retain the migration form and existing error handling. If
migrations succeed but the follow-up fails, they stay applied: the wizard
returns to the remaining step's form with a translated recovery error. Exception
details remain in server logs; submitted credentials are never stored in the
session. Existing migration history disables composition, keeping the explicit
migration step (and its CLI-only upgrade guard). With no opted-in next step,
including Keycloak/OIDC installs, setup remains migrate-only. This composition
uses the setup registry; the framework never imports the contributing module.

**An action that creates something unique must re-check under a lock.** The
step check runs before your handler and outside its transaction, so two
concurrent requests can both pass it. `users.core.setup_action` shows the pattern:
take a database lock (`pg_advisory_xact_lock` on Postgres, a no-op `UPDATE`
that claims SQLite's write lock), re-check the predicate, then insert, all in
one transaction.

**A step whose predicate raises counts as complete.** Failing closed on a
transient database error would open an anonymous admin-creation form on a
live install — that is failing *open* on security, so the framework fails the
other way.

**Completion is recomputed periodically, not latched.** The gate reuses a
verdict for a few seconds, so a step that becomes incomplete re-opens the
wizard without a restart. Whether that is a recovery path is your predicate's
choice: the `users` step is complete once any account exists, so an install
that lost its last administrator recovers with `smpy users create-admin`
instead.

Set `required=False` for a step that should appear in the wizard without
holding the install closed. `order` controls display order (lower first).

## CSRF on mutation endpoints

The framework's baseline CSRF defence is `SameSite=Lax` on the session
cookie — plain Inertia forms need nothing extra. For defence in depth on a
module's JSON mutation surface, opt into the framework's session-bound token
check instead of rolling your own:

```python
from simple_module_hosting.auth.csrf import RequiresCsrf

router = APIRouter(dependencies=[Depends(RequiresCsrf())])
```

That dependency is the module's only CSRF wiring. Signed-in Inertia pages
receive the session's `csrfToken` shared prop, including partial reloads with
`only` or `except`. The generated `api` client reads the current token on every
same-origin `POST`/`PUT`/`PATCH`/`DELETE`, including after login/logout, and sends
`X-CSRF-Token`. Do not add a per-page token prop or manual headers.

Import `{ api }` from `./api.generated`; `smpy openapi gen-types --module <pkg>`
(`make gen-api-types` in this repo) generates both the client and its types in
one file. Keep a separate `api.ts` only for custom client logic; regeneration
leaves it alone. Anonymous pages do not receive the authenticated shared token;
anonymous authentication forms explicitly expose their session token instead.
Safe methods are never checked, and bare test apps without `SessionMiddleware`
are exempt, so unit tests need no ceremony.

## Form actions name their API equivalent

A page route refuses API tokens, so anything a browser changes through a view
form must also be reachable through the JSON API, or the project CLI cannot do
it. Every non-GET view route (any route outside `/api/` with `POST`, `PUT`,
`PATCH` or `DELETE`) declares either:

- one or more `api_equivalent(method, path)`: the `/api` operation that makes
  the same change, by method and path template exactly as registered. A view
  acting on several scopes (system and tenant) declares one per scope. Each
  target must admit tokens (a `RequiresPermission` gate, or `TokenAllowed`) and
  should require at least what the view does, router-level guards included.
- exactly one `api_exempt(reason)`: why no token may do this. Use the reason constants
  `EXEMPT_LOGOUT`, `EXEMPT_AUTH_FLOW`, `EXEMPT_SELF_ACCOUNT`,
  `EXEMPT_TOKEN_MANAGEMENT`, `EXEMPT_SETUP` or `EXEMPT_LOCALE`.

```python
from simple_module_hosting.auth.api_equivalent import api_equivalent


@router.post(
    "/{item_id}",
    response_model=None,
    dependencies=[
        Depends(RequiresPermission(Permissions.EDIT)),
        Depends(api_equivalent("PUT", "/api/orders/{item_id}")),
    ],
)
async def edit_submit(item_id: int, data: OrderUpdate) -> RedirectResponse: ...
```

Both markers are no-op dependencies. When no API route exists yet, add one under
the same permissions, calling the same service. In this repository
`host/tests/test_view_api_equivalents.py` walks the built app and fails on a
missing or conflicting declaration, a target that is not a registered route,
or a target that refuses tokens (judged on the route that dispatches first;
mounted sub-apps included). An app can run the same check with
`simple_module_hosting.auth.api_equivalent.view_route_offenders(app)`.
`smpy create-module` already declares them on the scaffold's two form actions.

## Prop types (Inertia v3)

The adapter is the in-repo `simple_module_inertia` package, which speaks the
Inertia v3 protocol. Import `InertiaResponse` and the prop wrappers from it.
Wrap a value, a callable, or an awaitable; the adapter decides when to resolve
it, and the wrappers compose (`merge(defer(load_feed), match_on="id")`):

```python
from simple_module_inertia import always, defer, merge, once, optional, scroll

await inertia.render(
    "Feed/Index",
    {
        "posts": scroll(
            load_page, page_name="page", current_page=1, previous_page=None, next_page=2
        ),
        "notices": merge(load_notices, match_on="id"),
        "plans": once(load_plans, expires_at=None),
        "analytics": defer(load_analytics, group="sidebar"),
        "stats": optional(load_stats),  # only on partial reloads that ask for it
        "flash": always(get_flash),  # on every response, even partial ones
    },
)
```

`once(loader, key="feature-flags")` announces its cache entry under the custom
key, defaulting to the prop name when no key is given. Clients send that key in
`X-Inertia-Except-Once-Props`; on a full visit the loader is skipped and the
prop left out of `props`, while `onceProps` still lists the key so the client
reuses its cached value (#694, #768). A partial reload that names the prop
resolves it regardless (#769).

`scroll()` labels its inner `data` array for merging (`mergeProps:
["posts.data"]`); a value that resolves to a bare list merges at the prop root
(`["posts"]`), and `wrapper=None` or another name picks the root or a different
inner key for a dict value (#770). `defer(loader, rescue=True)`
turns a failing loader into a `rescuedProps` entry, so the `<Deferred>`
component renders its `rescue` slot instead of the whole reload failing
(#773). Partial reloads accept dotted paths such as `only: ['auth.user']`
inside plain dict props (#772).

`errors` is always present in props (it is the protocol's always-prop) and is
filled from validation failures flashed by the previous request. A page `url`
is always root-relative, and a prop that cannot be serialised raises
`PropEncodingError` naming its path (`props.user.avatar`) rather than a bare
`TypeError`.

## Developing out-of-tree

A module in its own repo has no host around it — these are the three
commands that close the gap. All of them run from the module repo root.

### Type-checking

Ordinary modules need no `package.json` or `tsconfig.json`; the scaffolder
never emits them. The host's `gen-pages` writes effective module configs under
its ignored frontend output directory. Source links there keep npm resolution
anchored in the host (directory junctions on Windows), including export-only
subpaths. The configs inherit the host compiler options and aliases.
`smpy host typecheck` checks the host,
module pages, UI and other shipped TypeScript sources, including installed
wheel sources outside the host tree. Test files are excluded by default and
run through Vitest; an authored config can include them.

A module-root `tsconfig.json` remains an override (or a config inside the
Python package for a wheel). The command passes that file directly to `tsc`.
For a standalone module, use `uv run smpy module verify` to typecheck and build
against a real host without maintaining a second npm toolchain.

### Extra JavaScript dependencies

When the module imports packages beyond the host-provided React, Inertia and
SimpleModule UI/i18n packages, create `package.json` **inside the Python
package directory** with only its extras:

```json
{"dependencies": {"maplibre-gl": "^5.0.0"}}
```

Hatch includes this file automatically; no second name, version, peer list or
packaging entry is needed. Run `smpy host sync-js-deps` in the consuming host;
`module verify` does this automatically. Existing root manifests continue to
work: npm's `modules/*` workspace glob installs those, and their existing wheel
`force-include` maps remain necessary. Do not declare the same dependency in
two manifests: the file inside the Python package takes precedence.

The host derives the default alias `@simple-module-py/<python-package-with-hyphens>`
from the Python package name. An existing manifest's `name` overrides it.
`#module/<python_package>` also works without an npm name.

### `smpy module verify` — does my frontend actually build?

`tsc` alone cannot tell you whether your pages and `theme.css`/`styles.css`
survive a real host build (Vite import resolution, Tailwind scanning, the
`gen-pages` CSS emission). `verify` answers that by scaffolding a
throwaway host into `.smpy/verify-host/` (cached, gitignored), installing
your module into it as an editable path dependency, and running the host's
real dependency sync, `gen-pages`, `gen-i18n` (so pages that read `keys.<module>` type-check),
`smpy openapi gen-types` for the module (when it has a `pages/api.generated.ts`, which
it rewrites) and `npm run build`. It removes the links into your module that the
typecheck leaves in the cached host, so a later `uv build` sees the real package:

```bash
uv run smpy module verify          # warm re-runs reuse the cached host
uv run smpy module verify --fresh  # nuke and rebuild the cached host
```

The scaffolded CI workflow runs it on every push. The verify host pins the
framework version you develop against, so a green verify ≈ your module
building inside a freshly scaffolded host of that version. It needs `uv`,
`npm`, and network access to PyPI + npm on first run.

### `smpy module build` — static_mounts() assets

This legacy command retains its `assets_src/` and `static/dist/` root paths.
They are outside the new [module layout](module-layout.md#frontend) allowed set;
PR 0 preserves the command without adding these roots to new in-repo modules.
Use the host's build pipeline for new Inertia pages and `ui/` sources.

If (and only if) your module ships assets outside the Inertia page pipeline,
put an entry file at `<pkg>/assets_src/index.ts` and run:

```bash
uv run smpy module build
```

It bundles `assets_src/` into `<pkg>/static/dist/` (IIFE, via the verify
host's Vite toolchain — your repo needs no bundler devDependency). The
scaffolded `pyproject.toml` already ships `static/dist` via `artifacts` under
`[tool.hatch.build]`; the command warns if that entry has been removed. Modules
scaffolded up to 0.0.54 have it under `[tool.hatch.build.targets.wheel]`. Move it:
`uv build` makes the wheel from the sdist, so the bundle was left out there.

## Templates

Jinja2 template directories contributed via `ModuleBase.template_dirs()`
are appended to the host's template search path. The host's own
`host/templates/` is searched first so hosts can override module
templates by copying + editing.

## Testing during development

Install `simple_module_test` as a dev dependency (the `smpy create-module`
scaffold does this automatically):

```toml
[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.24",
    "simple_module_test>=0.1,<1.0",
]
```

The package registers pytest fixtures via a `pytest11` entry_point — no
`conftest.py` is needed in your module repo. Available fixtures:

| Fixture | What it gives you |
|---|---|
| `build_test_app` | Callable `(ModuleCls, *extra_modules, register_settings=True) -> FastAPI` — wraps one or more modules in dependency order in a minimal FastAPI app with routes and settings registered (pass `register_settings=False` to skip settings). |
| `fake_event_bus` | A `FakeEventBus` that records every `publish`/`publish_nowait` call so tests can assert emitted events. |
| `settings` | In-memory-SQLite `Settings` (`multi_tenant=True`) for the test app. |
| `db_state` / `engine` / `db_session` | Fresh in-memory `DatabaseState` per test; `db_session` creates every installed module's tables and stamps `alembic_version` at head. |
| `app` | A full `create_app(settings)` with lifespan started/stopped. |
| `client` | `httpx.AsyncClient` bound to the test app (anonymous). |
| `authenticated_client` | Same, with a seeded admin + signed session cookie. Requires the `users` module installed (seeds via `users.core.bootstrap`). |

Example test:

```python
from my_feature.module import MyFeatureModule


async def test_api_emits_event(build_test_app, fake_event_bus):
    app = build_test_app(MyFeatureModule)
    # ... exercise the route via httpx.AsyncClient ...
    fake_event_bus.assert_published(MyFeatureCreated)
```

`FakeEventBus` subclasses the real `EventBus`, so subscribers you wire up
still fire — recording is additive. This means behaviour your tests cover
against the fake behaves identically when the module runs inside a real
host.
