# Changelog

All notable changes to this project are documented in this file. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/) post-1.0.

> **Coverage note.** Between 0.0.1 and 0.0.27 this file carried no per-version
> sections, and several already-released fixes sat under `[Unreleased]` long
> after shipping — which led a downstream app to conclude a fix it depended on
> was still unreleased (GH issue #253). Those entries have been moved to the
> release they actually shipped in, verified with `git tag --contains`.
> Versions not listed below still have no entry; consult the commit log.
>
> 0.0.28 through 0.0.37 were released before the release workflow cut this
> file (#572), so their changes are listed under `[0.0.38]` (#584).
>
> **Migration note.** Module packages ship models, not Alembic revisions.
> Revision IDs cited below (for example `b1153e9c7b62` or `d3e9a5b7c124`) are
> reference migrations in this repository's `host/migrations/versions/`.
> Downstream apps autogenerate their own revision after bumping pins and apply
> any manual changes autogenerate cannot detect; see
> `docs/database/migrations.md` and `docs/guide/upgrading.md`.

## [Unreleased]

### Added

- New auth provider module `simple_module_next_identity`: sign-in through a [Next-Identity Server](https://sajanv88.github.io/next-identity-server/) with its `nextidp` SDK. Sessions are stored server-side in the app's database, renewals are coordinated across workers with a lease, the server can end sessions with back-channel logout, and its JWT access tokens are accepted as bearer tokens when `api_audience` is set. Admins are named by verified email (`admin_emails`). Select it with `SM_AUTH_PROVIDER=NextIdentity`; migration `c7e4a9d1f852` creates its tables on the new `next_identity` branch. `smpy new --with next_identity` scaffolds it.

### Changed

- **Dependency:** `uv.lock` moves `anyio` from 4.15.1 to 4.16.0, which `nextidp` requires.

## [0.0.55] — 2026-12-23

### Added

- CLI: `smpy migrations autogenerate -m ...` writes one unscoped revision for every module's schema changes and picks the head itself (the host's `initial` branch, or `--head`, with a dependency on the other heads so an empty database runs them first), so the upgrade flow no longer stops at `Multiple heads are present` in apps that own a module. It says when the revision came out empty and can be deleted.
- CLI: `smpy new --no-sample` scaffolds a workspace without the sample `hello` module; `docs/guide/project-structure.md` gains a "Removing a module" recipe.
- Testing: `sm_test_multi_tenant = false` under `[tool.pytest.ini_options]` makes the `settings` fixture follow an app without tenancy. The default stays `multi_tenant=True`; `smpy new` writes the option when scaffolding without `--tenancy`.
- Docs: `docs/guide/upgrading.md` lists the scaffold-owned files and how to diff them against a fresh scaffold of the new version.

### Changed

- Framework: the import-path shims for `simple_module_{core,db,hosting,inertia,test}` stay until `0.1.0`, and at least until 2027-03-22, instead of being removed in `0.0.55`. Shims now live for at least one minor version and 90 days; see `docs/framework/deprecations.md` (#1496).
- **Behaviour change:** `smpy new --with oidc|keycloak` leaves out the preset's `users` module (and says so), so the host's auth provider really is the one asked for instead of Users being installed and dropped at boot. Name `users` in `--with` to keep both.
- **Behaviour change:** the scaffolded landing page links to the active auth provider's login URL and to the shared `homeUrl` instead of `/users/login` and `/dashboard/`, and hides the button when there is nowhere to go.
- **Behaviour change:** `simple_module_test` redirects `file_storage`'s default `./uploads` root to a per-test temp directory, so tests no longer write into the app's `uploads/`; an explicit `fs_root_path` is respected.
- CLI: `smpy migrations new` says to run `make migrate` when the database is behind head, or `smpy migrations status` when it holds revisions the scripts do not have, and to use `uv run smpy ...` when Alembic is not importable, instead of a raw Alembic error or `Invalid value`.
- CLI: `smpy add` reports a missing path, an unknown git ref (listing tags and branches) and failed git calls as one `ERROR:` line, without a traceback. A module dependency cycle ends `smpy` with one line naming each edge and whether it is `depends_on` or `optional_depends_on`; `CircularDependencyError.edges` carries them.
- CLI: `smpy create-host` next steps are `make install`, `uv run smpy migrations new initial`, `make migrate`, `make dev`, and `--with Settings` no longer declares `simple_module_settings` twice.
- CLI: `smpy settings import-from-env` no longer warns that it ignores a variable it just stored, and reminds you to restart a running app. `smpy users create-admin --help` no longer marks the prompted `--password` as required.
- Scaffold: `.gitignore` covers `*.db-wal`, `*.db-shm` and `uploads/`; a flat app skips `cli/` in `ty`, and apps without the sample module get `tests/test_smoke.py`, so `make lint` and `make test` pass in a fresh app; `smpy add <path>` keeps the comment above `[tool.pytest.ini_options]` where it was.
- Tenants: the active organisation is shown in the topbar (and the mobile bar) with a switcher, filled by the `tenants` module through `topbar.actions` while `multi_tenant` is on. One organisation shows its name, several give a menu (a switch opens the app's home page, or `/tenants/` when it has none), none gives a create-or-join link. It asks before discarding unsaved changes. Its data is the new `orgSwitcher` shared prop.
- UI: `Table` takes `stacked` and `TableCell` takes `label`, so rows become cards below `sm` instead of scrolling sideways; the Members table uses it. See `docs/frontend/pages.md`.
- UI: `confirmLeave` and `leaveApproved` in `hooks/useLeaveGuard` ask about unsaved changes before a request that makes the page stale, then leave without a second prompt.
- Sharing: `ShareDialog` takes `resourceLabel` for the title, description and the trigger's accessible name.
- Settings: `SettingDefinition` takes a plain `label` for the tenant settings row title.
- API tokens: the scope picker groups scopes by permission group and shows catalogue labels.

### Changed

- Tenants: the "Organisation settings" menu entry shows only while a key is `tenant_overridable`. The invitation toast says "Invitation created" when nothing was emailed. `POST /api/tenants/` with an API token answers `token_cannot_create_tenant`, no longer `self_service_disabled`. Platform admins on `/admin/sharing/` and `/admin/api-tokens/` get an explanation and a link to Tenants.

- Doctor: six new diagnostics for mistakes that used to pass silently (`SM039`–`SM044`):
  - `SM039` (`make doctor`): a model column or table with no revision, found by the same comparison `alembic check` makes, with the `smpy migrations new <module> -m "..."` command to run.
  - `SM040`: a `RequiresPermission` or menu permission key no module registered, with a "did you mean". `SM042`: a mutating `/api` route gated only by a `*.view`/`*.read` permission.
  - `SM041`: two modules with the same `route_prefix`, `view_prefix`, `admin_view_prefix` or permission key.
  - `SM043`: a `NAVBAR` menu item with `requires_auth=True` that anonymous visitors never see. `SM044`: a menu icon name `NavIcon` cannot draw; the list is in `docs/framework/menus.md`.
- UI: `FormError` shows the validation error that belongs to no single field (`errors.general`), such as one from a `model_validator`.

### Changed

- **Behaviour change:** form validation errors are worded for end users and translated (`ui.validation.*`, en/de/es) instead of showing Pydantic's English text and "Value error, " prefix. This applies to Inertia form posts and to `apiResult().fieldErrors`; JSON 422 bodies are unchanged. `validation_errors_to_dict(exc, request)` takes the request to pick the language. The settings module's `settings.validation.*` keys moved to `ui.validation.*`: move any text override of them.
- UI: `useApiErrorToast` tells a signed-in user whose session has ended to sign in again, with a button, instead of toasting "Not authenticated". A 401 with another reason still shows that reason.
- UI: a long name without spaces wraps in `ConfirmActionDialog` instead of pushing its buttons off the screen.
- CLI: scaffolded Create and Edit pages show server validation errors and use the UI kit; Browse asks before deleting.
- Diagnostics: `SM038` (`make doctor` and dev boot) warns when `multi_tenant` is on and one of the app's own modules (a workspace member, editable or local-path install) maps a table with no tenant scope. Child tables of a scoped table in the same module and models with `__tenant_scope__ = "global"` are not flagged.
- CLI: `smpy create-module --tenancy/--no-tenancy` (default: follow the app's `SM_MULTI_TENANT`) and `make new-module ARGS=--tenancy`. Works in `--flat` apps too.

### Changed

- CLI / Scaffolding: in a multi-tenant app the sample `hello` module and `smpy create-module` modules are tenant-scoped: `MultiTenantMixin`, `require_tenant()` on the routers, `tenant_role` permission mappings and an isolation test. Output for non-tenant apps is unchanged.
- Hosting / Tenants: the default `require_tenant()` raises `TenantRequired` (an `HTTPException`); with the `tenants` module a signed-in user's page `GET`/`HEAD` is redirected to `/tenants/?reason=tenant_required` instead of a bare 403. `/api`, mutations, anonymous requests, an explicit `on_missing` or `detail`, and hosts without `tenants` keep the 403.
- **Behaviour change:** Users: assigning, inviting or creating a user with a role name that does not exist returns 422 instead of silently dropping the role. A bulk invite reports it for each address.
- Users: startup creates the role row for every role a module names in `registry.map_role(...)`, so it can be assigned without manual SQL. `tenant:<role>` names are skipped.
- CLI / Scaffolding / Hosting: improve scaffolded app and module DX (#1466):
  - `DX-13`: `sync-js-deps` now checks whether `client_app` is actually a member of the nearest `package.json` `workspaces` list (including globs and `!` negations) before passing `--workspace`, and both `sync-js-deps` and `smpy module verify` pass `--workspaces=false` when running `npm install` in a non-member nested `client_app` (such as `.smpy/verify-host/client_app`).
  - `DX-02`: add a `typecheck-js` target (`smpy host typecheck`) to workspace and flat scaffold `Makefile`s and run it from `make lint` whenever `node_modules/.bin/tsc` is installed.
  - `DX-05` / `NEW-03` / `NEW-04`: migrate `host/client_app/vite.config.ts` and the scaffolded `vite.config.ts` from deprecated `rollupOptions.output.advancedChunks` to Vite 8 / Rolldown `rolldownOptions.output.codeSplitting`, enable `build.emptyOutDir: true`, and split `react-vendor`, `radix-vendor`, `vendor` (excluding `@simple-module-py/*`), and lower-priority `ui` chunks so the host production build emits zero deprecation/`emptyOutDir` warnings and stays under Vite's 500 kB chunk warning threshold.
  - `DX-06`: set `app_name` in scaffolded `host/main.py` to the title-cased app display name (`invoice-manager` → `Invoice Manager`) and include `.python-version` (`3.12`) in workspace and flat scaffolds.
  - `DX-04`: seed `SM_PUBLIC_BASE_URL=http://localhost:8000` in scaffolded `.env.example` / `.env` so local `make doctor` and account-email origin checks start clean without `SM035`.
  - `DX-14` / `NEW-06`: default `WEB_CONCURRENCY` to `1` on SQLite apps (in `host/main.py`, scaffolded `main.py`, `docker-compose.yml`, and `docker/host.Dockerfile` for both workspace and flat SQLite scaffolds) while keeping `2` on PostgreSQL, and document the per-database default in scaffold READMEs.
  - `DOC-02` / `NEW-10`: update scaffolded workspace `README.md` and `Landing.tsx` to reference `host/client_app/pages/Landing.tsx`, document `smpy create-module` directly, drop the redundant `smpy add` step, include `cli/` in the workspace `README.md` directory tree when scaffolded, and link authenticated users to `/dashboard/`.
  - `NEW-07`: move `@simple-module-py/vite-plugin`'s build lifecycle hook from `prepare` to `prepack` (building the workspace plugin from the private root `package.json` `prepare` script, and passing `--ignore-scripts` during release lockfile-only version bumps), exclude `src/**/*.test.*` from `@simple-module-py/i18n`'s published tarball, and enforce both in `scripts/check_metadata.py`.
  - `NEW-08`: strip caller `VIRTUAL_ENV` from `smpy module verify` child subprocess environments targeting `.smpy/verify-host`, and run Vite directly (`npm exec --no -- vite build`) in the final verify step so `simple_module_hosting typecheck` runs once instead of twice.
- Docs / Skills: sync documentation and shipped agent skills with `v0.0.54` and the `#1466` DX audit updates (`DX-02`, `DX-08`, `DX-11`, `DX-12` documentation plus `DOC-01`, `DOC-03`, `DOC-04`, `DX-01`, `DX-07`, `NEW-10`):
  - `DOC-01` / `DX-07`: update `docs/frontend/shared-props.md` and `docs/framework/menus.md` with the current `SharedProps` interface, `SharedPropsProvider` registration, `menu_registry.get_for_request(...)`, typed `apiResult(api.POST(...))` toasts, and `badge_prop` / shared-prop namespace collision guidance (`<module>Badge.<metric>`).
  - `DOC-03` / `DX-01` / `NEW-10`: align `docs/guide/{first-module,quickstart,installation,upgrading,project-structure}.md`, `docs/reference/make-commands.md`, `docs/frontend/extensions.md`, and `skills/simple-module-{creating,cli}/SKILL.md` with the current module/workspace scaffold (`cli/`, `.python-version`, 17-module `smpy new` catalog, `MobileBar` dark-surface `topbar.actions` token scoping), trailing-slash endpoints, bare `smpy new` / `smpy create-host` vs in-project `uv run smpy`, and `host/` vs flat `uvicorn` invocation.
  - `DOC-04`: update `docs/reference/make-commands.md`, `docs/frontend/pages.md`, `docs/database/{models,mixins,migrations}.md`, `docs/framework/{permissions,lifecycle}.md`, `docs/frontend/extensions.md`, `docs/reference/diagnostic-codes.md`, `docs/testing/{fixtures,overview}.md`, and `skills/simple-module-{testing,doctor,registries}/SKILL.md` (`PageShell` and `@simple-module-py/ui` components, `vitest.config.mts`, `session.execute`, `AwareDateTime`, `GUID`, `SoftDeleteMixin`, `smpy migrations new`, `make typecheck-js`, `PermissionCatalogue`, `/admin/permissions/`, `/users/me`, and `SM001–SM037`).

### Fixed

- DB: the tenant and soft-delete filters now cover a table read through `tablesample()` (of a table or a model) or a parenthesised join (`join.self_group()`), and a subquery, CTE or whole row (`table_valued()`) that a select of entities names only in its `WHERE`. They also cover the left side of `join_from()` / `outerjoin_from()` and the joins of a statement whose columns `with_only_columns()` replaced, such as a count over a joined query. **Behaviour change**: an alias over a join of scoped tables, and `aliased(Model, …)` over a parenthesised join or an aliased subquery that the filter cannot scope, raise `TenantIsolationError`; select from the tables or a subquery, or build the selectable from ORM entities.
- DB: the tenant filter now covers a subquery or CTE that an `UPDATE` or `DELETE` joins in through its columns (`update(t).values(name=sq.c.name).where(sq.c.id == t.c.id)`), an `UPDATE` / `DELETE` in a CTE included. The tenant and soft-delete filters now cover an `insert().from_select()` source, or a CTE added to an insert, built from ORM entities, as they did a Core one.
- DB: the tenant and soft-delete filters now cover an entity that only an explicit `orm.join()` / `orm.outerjoin()` in `select_from()` names; one over a subquery that does not select the scope's column (`tenant_id`, `is_deleted`) raises `TenantIsolationError`. A `FULL` `.join()` / `.outerjoin()` onto an ORM entity now filters that entity's unmatched rows too, and keeps the rows it pads. A Core `a.join(b, full=True)` keeps its unmatched rows, as `outerjoin(full=True)` did, and `select(a.outerjoin(b))` no longer names a table twice.
- DB: joining an alias of a tenant-scoped or soft-deletable model (`select(Node).join(child := aliased(Node), …)`) now applies the tenant and soft-delete filters to the alias itself, for every join type. A join to an alias whose model is not otherwise in the statement no longer fails with a SQL error.
- DB: **Behaviour change**: a `with_loader_criteria()` option whose subquery reads a tenant-scoped or soft-deletable table through Core raises `TenantIsolationError`; build the subquery from ORM entities.
- CLI: `smpy add` and `smpy update` no longer print a credential from a git URL. Every error line is scrubbed, a malformed git spec is refused without being quoted, and a git failure during `smpy update` is one `ERROR:` line instead of a traceback that holds the URL.
- Tenants: switching organisation now clears the browser's Inertia history, as signing out does. Before, Back showed the old organisation's data, and a form sent from there wrote to the new organisation.
- Mail: **behaviour change** `MailMessage.to` must now be exactly one mailbox, like `reply_to`: address lists, groups, malformed addresses and control characters raise `ValueError` at construction and when a durable payload is restored. Send one message per recipient; an outbox row already queued with an address list is marked `dead` at delivery. `parse_mailbox` also turns the stdlib parser's crashes (for example on `guide@`-style input) into `ValueError` (#1467), and recipient, reply-to and sender domains must be plain host names (IDN and IP address literals still work), at most 254 address characters and 320 in total. Address headers are rebuilt from their parsed parts, so comments are dropped and display names are quoted where needed.
- Mail: the `console` backend outside development logs "the mail backend is 'console' ... set Settings -> Modules -> Mail -> backend to 'smtp'" instead of blaming a missing transport, and the mail module warns once at boot in production when `console` is selected. Bodies are still never logged there.
- Scaffold: compose `worker` and `beat` no longer inherit the web `HEALTHCHECK` (worker pings Celery, beat disables it), so they stop reporting `unhealthy`.
- Scaffold: `make worker` runs `--concurrency=$(WORKER_CONCURRENCY)` (default 2) instead of one process per CPU.
- Background tasks: the built-in beat entries (`sweep_stuck_tasks`, `purge_old_executions`, `sweep_outbox`) expire after three of their own intervals, and at least 15 minutes, so a worker outage no longer replays every missed sweep on restart. Expired outbox sweeps are not added to the task history.
- Scaffold: the SQLite `docker-compose.yml` reads `SM_COMPOSE_DATABASE_URL` from `.env` for `app`, `worker` and `beat` (default: the SQLite volume), and its comment no longer claims migrations are dialect-frozen.
- Hosting / Testing: SM012 no longer warns for a module whose `register_settings` only adds definitions to the Settings registry, and `build_test_app` names a missing `depends_on` module instead of raising `KeyError`.
- Docs: fix the `feature_flags`, `settings` (`SettingsDep` import) and `api_tokens` pages; add guidance on handlers that write, two modules that talk both ways, mirroring task state in a domain row, shared React helpers in `ui/`, public forms that send mail, `forget_resource` when deleting shared rows, reading another module's table, depending on another in-repo module, `IntegrityError` to 409, and moving from SQLite to Postgres.
- Doctor: `SM036` no longer blames a module for a database error when the database is down (it is a warning that names the exception class, never its text), and the `SM011` suggestion is `smpy migrations new <module> -m "..."` instead of a `make migration` command the scaffolded Makefile rejects.
- CLI: `uv build` after `smpy module verify` no longer makes a wheel without the module's code. Verify left links to the module under `.smpy/`, which Hatch followed. Run verify again with this version, or delete `.smpy/`, before building.
- CLI: a module's prebuilt `static/dist/` assets are now in the wheel `uv build` makes. Existing modules: move `artifacts` from `[tool.hatch.build.targets.wheel]` to `[tool.hatch.build]`. `smpy module build` warns until you do.
- CLI / Testing: a module scaffolded with `--standalone` passes its own tests and lint. It gets pytest and Ruff settings, and `simple_module_test` uses a built-in stub host when the tests run outside any host.
- CLI: `smpy module verify` refreshes the module's `pages/api.generated.ts`, and `smpy openapi gen-types --module <name>` works for a module installed from a source directory outside the app. Installed wheels are still never written to.
- CLI: the scaffolded `publish.yml` builds and publishes in separate jobs, so tests and dependencies never run with permission to publish. `smpy add` explains that it does not take a built `.whl` or `.tar.gz`.
- Site lock: the password page follows the visitor's language (en, de, es) instead of always being English.
- i18n: `request_translator()` and `TranslatorDep` read the visitor's language from the request when `LocaleMiddleware` has not run, including a custom `i18n_cookie_name`. New `Translator.locale_of(key)` tells which language a text comes from.
- Site lock (**behaviour change**): the password page shows the app's name, logo and favicon, which it used to hide. While the site is locked, `GET` requests for those uploaded images are let through.
- Branding: a tenant with one logo gets it from the dark logo URL too, instead of a 404.
- Hosting: an expired or broken signed link shows a translated page that says which it is, instead of "Invalid URL signature". `RequiresSignedUrl` raises `SignedUrlDenied` (still a 403), which a module can handle to offer a new link. `build_signed_url(..., require_origin=True)` raises instead of returning a bare path.
- Hosting: the page for 429 and 413 responses is fully translated, and a 429 says how long to wait. JSON responses are unchanged.
- UI: pages with a server-side `Head(title=...)` no longer show the app name twice in the browser tab.
- UI: the public layout's mobile menu now has the language switcher when more than one locale is configured.
- CLI: after deleting a module, the command printed by `smpy gen` works in scaffolded apps: their `gen-i18n` and `gen` targets now pass `ARGS`. Existing apps need `$(ARGS)` added to `gen-i18n` in their `Makefile`.
- Background tasks: a task sent with `enqueue_after_commit` belongs to the user who started it again. With a real broker the owner was lost, so `GET /api/background_tasks/tasks/{task_id}/status` answered 404 to that user (#1481).
- `simple_module_db` and `simple_module_test` now require `sqlalchemy<2.1` (was `<3`). On 2.1, upserts inside a tenant context raised `ValueError` and a cross-module foreign key failed at boot with `AttributeError`. Hosts without `simple_module_users`, `simple_module_permissions` or `simple_module_api_tokens` (Keycloak/OIDC-only, `smpy create-host`, standalone modules) resolved to 2.1. Support for 2.1 is tracked in #1476. Releases up to 0.0.54 still allow `<3`: add `sqlalchemy<2.1` to your own dependencies until you upgrade.
- CLI / Scaffolding: remove `from __future__ import annotations` from the module `models.py.tpl` scaffold so SQLModel `Relationship` forward references configure cleanly (`DX-11`, #1466), and replace `session.get()` + un-flushed `session.delete()` in `service.py.tpl` with `select(...).where(...)` and `await self.db.flush()` so `SoftDeleteMixin` hides deleted rows immediately in the same session (`DX-12`, #1466).
- Testing / CLI / Hosting / OpenAPI (#1466):
  - `DX-09`: `simple_module_test.db._schema._create_all_tables` now resolves cross-module SQL foreign keys on original mapped tables (cached via `resolve_foreign_keys_if_changed`) and creates all module tables in a single topologically sorted DDL pass while preserving each module base's metadata events, standalone sequences, `.ddl_if(...)` rules, and per-module table ownership so ORM flushes and `create_all` succeed without `NoReferencedTableError`; `_ensure_models_imported` shares `simple_module_db.schema._metadata.import_module_models` and re-raises inner `ModuleNotFoundError`s inside `<pkg>.models`.
  - `DX-08`: `smpy migrations new` now passes `--depends-on <dep>@head` when creating a new module branch root whose `ModuleMeta.depends_on` targets existing branch labels (matching both package and normalized metadata names), fails loudly if module discovery errors or dependency labels are ambiguous, and sets `SM_MIGRATION_TARGET_MODULE` during autogenerate so `simple_module_hosting.boot.migrations_env.run_migrations` scopes `include_object` to that module's tables when its `Base` defines tables.
  - `DX-10`: `build_test_app(module, *extra_modules, register_settings=True)` now accepts multiple modules (`app.state.modules`), sets test-safe `app.state.boot_settings`, sorts modules in dependency order, and invokes `run_register_settings(app, ordered)` by default.
  - `DX-03`: branding asset routes (`serve_logo`, `serve_logo_dark`, `serve_favicon`) and `file_storage` binary/streaming download and thumbnail routes (`file_thumbnail`, `download_file`, `public_thumbnail`, `public_file`, `public_file_named`) now declare `response_class=Response` with explicit binary `200` schemas (`image/*`, `image/webp`, `*/*`), `206`/`416` range responses and `302`/`304` responses where applicable, eliminating `untyped response` warnings in `smpy openapi gen-types`.
  - `NEW-01`: `simple_module_hosting.boot.app_builder.create_app` and `simple_module_test.app.app_factory.build_test_app` now import enabled modules' conventional `models` submodules and bind cross-module foreign keys via `resolve_cross_module_foreign_keys()`, while lifespan startup and deferred startup replay re-resolve foreign keys before startup hooks and between successive hooks so ORM flushes succeed without `NoReferencedTableError` outside `_create_all_tables`.
  - `NEW-02`: `simple_module_hosting` now declares `python-multipart>=0.0.18,<0.1` as a runtime dependency because `i18n_routes.py` uses FastAPI `Form(...)`, allowing minimal hosts (including `smpy module verify`) without `users`/`file_storage` to boot cleanly.
- Audit log / Permissions / DB: add ref-counted `suppress_audit(session)` and `is_audit_suppressed(session)` in `simple_module_db` and wrap `PermissionsModule.on_startup` admin permission backfill so boot-time seeding writes no `audit_log` rows; hide redundant truncated composite-PK `<CopyableId>` when a resolved entity label is shown (`title` still carries the full key); omit the `Tenant` filter and table column in single-tenant mode (`multi_tenant` prop); and add `aria-labelledby` wiring on `<SelectTrigger>` filter controls (#1466, `UI-04`).
- Hosting / Users / UI: humanize `/setup` connection labels (`host.database` → `Database`, `background_tasks.redis` → `Redis`, plus clean dotted-key fallback), return FastAPI-compatible 422 `detail` arrays from `users` setup validation, filter blank validation messages while keeping the last nonblank message per field in `apiResult` / `partitionValidationErrors`, and place field-level 422 errors beneath their matching `<Input>` with `aria-invalid` and `aria-describedby` in `StepForm` (#1466, `UI-01`).
- UI: remove the default fallback to hardcoded `BRAND_FOOTER_LINKS` in `BrandingFooter` and omit `<nav>` when no footer links are configured (#1466, `UI-02`).
- UI: move `Toaster` notifications to `bottom-right` across `SidebarLayout`, `PublicLayout`, and `AuthCardShell`, and suppress `topbar.actions` in `MobileBar` when `PageShell.mobileAction` is present (#1466, `UI-03`).
- Users / Branding / Settings: associate the login `remember` checkbox with `#remember-label` and an enlarged label hit target, add `aria-label` to `ImageDropzones` file inputs, stack `LoginCopyField` inputs vertically so the tagline input gets full row width, and make the active module / managed-module / empty-state heading the single `<h1>` in `ModulesEdit` (#1466, `UI-05`).
- UI: add `"box"` to `NavIcon` (`ICON_MAP`) (#1466, `UI-06`).
- API tokens: hide `TokenPagination` when on the first page with no more results (`offset === 0 && !has_more`) and omit it on `/admin/api-tokens/` when `tenant_required` is true (#1466, `UI-07`).
- UI: scope dark sidebar surface tokens (`--background`, `--foreground`, `--primary`, `--primary-foreground`, `--secondary*`, `--muted*`, `--accent*`, `--border`, `--color-border`, `--input`, `--ring`, `--color-primary-text*`, and `text-app-sidebar-text`) on `MobileBar`'s `topbar.actions` container so light-mode `Button` variants, links, and icons maintain crisp light-on-dark contrast without leaking into portaled popovers (#1466, `NEW-05`).
- Users / Permissions / Audit log: suppress audit capture for boot- and bootstrap-seeded built-in `Role` rows (`ensure_user_role`, `ensure_admin_role`, demo `_role_row`), register a batched `Role` `AuditLink` label resolver in `UsersModule` (`users_role` → role name), and attach `/admin/permissions/roles/{id}/edit` via `AuditLinkRegistry.attach_url_template` in `PermissionsModule` so `Role` audit rows display clickable role names instead of raw truncated UUIDs (#1466, `NEW-09`).

## [0.0.54] — 2026-12-14

### Added

- UI / Menus: add the ordered `topbar.actions` extension slot (`slots.topbarActions` in `@simple-module-py/ui/extensions`), rendered before `LocaleSwitcher` in `AppTopbar` and in `MobileBar`, and optional `MenuItem.badge_prop` (serialized as `badgeProp`, also supported by `MenuRegistry.override`) so sidebar items can display a compact positive-integer badge (capped at `99+`) from Inertia shared props (#1395).
- Background tasks / Core / Tenants / Hosting: add `worker_user_directory()` and `worker_tenant_member_ids(db, tenant_id, user_ids=None)` in `background_tasks` (and `background_tasks.worker.principals`), backed by `PrincipalRegistry.tenant_members` (registered by `TenantsModule.register_principal_builder`) and `merge_host_settings(provision_secret_key=False)`, so Celery workers and durable handlers can resolve `DirectoryUser` records and tenant memberships from hydrated host settings without building a FastAPI app, lifespan, or secret key (#1396).
- Mail: optional `MailAttachment.content_id` (1–255 ASCII chars, unique per message) for inline (`cid:`) image attachments. `SmtpMailSender` places inline attachments in a `multipart/related; type="text/html"` part alongside the HTML body with `Content-ID: <id>` and `Content-Disposition: inline` (or inline under `multipart/mixed` for text-only messages) while keeping regular attachments in `multipart/mixed`, `ConsoleMailSender` logs the `cid:` metadata without content, and durable outbox payloads round-trip `content_id` with backward-compatible defaults (#1421).

### Changed

- PostgreSQL returns connections before password verification and admin response rendering. User and audit lists fetch a populated page in one query and leave existing transactions intact (#1442).
- The host and newly scaffolded apps now start two Uvicorn workers by default in Docker, Compose and non-reloading Python launches. Set `WEB_CONCURRENCY=1` to retain one worker.
- PostgreSQL 14+ closes idle web and worker sessions outside transactions after 30 seconds (#1442). Set `SM_DB_IDLE_SESSION_TIMEOUT_MS=0` before upgrading older servers or using PgBouncer transaction pooling.
- PostgreSQL web pools now retain up to 4 connections per worker and allow 6 extra during bursts (#1442). Two workers retain up to 8 and can open 20. To restore the previous limits set `SM_DB_POOL_SIZE=10` and `SM_DB_MAX_OVERFLOW=20`.
- Menus: `get_for_user` resolves each menu group once per render and computes ad-hoc group order in one pass, and `MenuRegistry.groups()` caches its sorted list (cleared by `add_group` / `override_group`). Menu rendering benchmarks are about 2.7× faster at ~70 items and 7× faster at ~470 items (#1400).

### Fixed

- PostgreSQL now defers independent read checkouts until the first query and releases later reads when a session is finalized again. Buffered pages, file downloads and audit CSV batches can return connections before doing other work. The PostgreSQL test run checks for outstanding checkouts after teardown (#1442).
- Users: concurrent requests share one database read per uncached role or account summary. The Users page no longer waits for a second connection while holding one (#1442).
- Background tasks: `worker_loop_cache()` and `worker_session_factory()` now resolve the running outbox loop's cache when called from inside `run_on_worker_loop(...)` instead of spawning a second idle loop thread and engine, nested `run_on_worker_loop(...)` calls now trigger the re-entrancy guard without leaking a thread, and `background_tasks.outbox.worker.run_with_worker_session(make)` acquires the calling thread's session factory and runs `make(factory)` on its worker loop (#1433).
- Core / Settings / Users: **behaviour change** — lenient settings hydration (`construct_leniently` / `build_settings(..., lenient=True)`) now records dropped fields (including parse failures) on `DbBackedSettings` instances and invokes `on_lenient_drop(dropped)` so security restrictions can fail closed instead of silently widening access to permissive defaults. `UsersSettings` now fails closed on invalid or unparseable stored generic OIDC restrictions (`oauth_oidc_entra_require_member_claim`, `oauth_oidc_allowed_issuers`, `oauth_oidc_associate_by_email`), disabling the generic OIDC provider with an error log while keeping the rest of the app booting so an admin can sign in locally and fix the settings; settings save preserves dropped rows during unchanged-default cleanup, and reload publishes `SettingsReloaded` when the dropped-field map changes (#1404).
- Users: `POST /api/users/admin` now includes an `X-Error-Field: password` response header on HTTP 400 password-policy rejections (keeping the 400 status and `detail` string unchanged), and the admin Add people → Create account form attaches those errors inline to the Password input with `aria-invalid="true"` and `aria-describedby` instead of rendering them only as a form-level error (#1390).
- Hosting: `RedisWindowStore.from_url` now uses `BlockingConnectionPool` with a bounded default 0.5s wait (and optional `max_connections`/`pool_timeout`), and treats local pool saturation (`MaxConnectionsError` or `"No connection available."`) as a single-request per-worker fallback without tripping the 5-second Redis outage circuit breaker (#1422).
- DB: file-backed SQLite engines now disable pysqlite's implicit deferred transactions (`isolation_level = None`) and emit `BEGIN IMMEDIATE` on transaction start by default (`init_db(..., sqlite_begin_immediate=True)`), so read-then-write transactions wait on `busy_timeout` instead of failing immediately with `SQLITE_BUSY_SNAPSHOT` ("database is locked") when another writer commits between the read and write; read-only `AUTOCOMMIT` sessions skip `BEGIN IMMEDIATE` and `:memory:` / `StaticPool` engines retain deferred transactions (#1407).
- Background tasks: `enqueue_after_commit` now captures the caller thread's effective Celery app, unwraps `@shared_task` proxies, clones unbound `Signature`s so cached dispatch state stays per-enqueue without mutating caller-owned signatures or canvas children, and binds that app on the publishing thread, while host lifecycle installs and restores (and the worker runner installs for the worker process lifetime) the configured app as Celery's process-wide default — preventing publishes from falling back to Celery's unconfigured `amqp://localhost` default app or routing `@shared_task` messages to the `celery` queue (#1401, #1419).
- Users: `oauth_oidc_entra_require_member_claim` no longer silently does nothing without an issuer allowlist. Saving it now fails unless `oauth_oidc_allowed_issuers` pins an Entra tenant GUID issuer; a previously stored invalid combination is ignored at boot with an error log naming the setting, and the sign-in gate also applies strict mode when only the flag is set (#1402). **Behaviour change** for apps that enabled strict mode without an allowlist: re-save the settings with the tenant issuer.
- UI: **behaviour change** — command palette searches trim surrounding spaces, rank exact labels before word-prefix matches, and match group names without unrelated fuzzy results while retaining fuzzy label search (#1398).
- UI: keep the mobile admin drawer trigger beside page back links, leave a tappable backdrop beside the drawer, and compact its header in landscape to give scrolling navigation more space (#1399).

## [0.0.53] — 2026-12-05

### Added

- Menus: registered menu groups (`MenuGroup`, `registry.add_group`/`override_group`) with a canonical set — sidebar `content`, `engagement`, `organisation`; admin sidebar `access`, `appearance`, `data`, `system` — one level of nesting through `MenuItem.key` / `MenuItem.parent`, and host overrides (`registry.override(key_or_predicate, hidden=…, group=…, order=…, label=…)`) applied to static and provider items. Payload items carry `key`, `groupKey` and `children`; a new `menuGroups` shared prop lists visible groups in display order. See `docs/framework/menus.md`.
- UI: collapsible sidebar groups (state kept in `localStorage` under `sm.nav.collapsed.<section>`, the current page's group always open), nested entries under their parent with a disclosure toggle, longest-prefix active-entry matching, `<ModuleTabs />` to render a parent and its children as page tabs, and child entries in the command palette.
- Diagnostics: `SM037` (dev boot and Doctor screen) warns about an `AdminSurface` URL registered outside the admin sidebar, an admin-sidebar entry outside `/admin/`, a group that matches no registered group, a broken `parent`, or a duplicate menu `key`.
- Users: add opt-in DB-backed `oauth_oidc_entra_require_member_claim` (default `False`) for generic OIDC, requiring an explicit `acct=0` member claim at the existing allowed-Entra-issuer guest gate; configure the optional ID-token claim in the Entra app registration before enabling (#1382).
- Users, Permissions, Tenants: export cache-invalidation channel names through module contracts (`users.contracts.SESSION_VERSION_CHANNEL`, `permissions.contracts.USER_GRANTS_CHANNEL` / `ROLE_GRANTS_CHANNEL`, `tenants.contracts.MEMBERSHIP_CHANNEL` / `HOSTS_CHANNEL`), so modules reacting to revocation import them instead of repeating string literals; the wire names are unchanged (#1376).
- UI: expose response `headers: Headers` on both success and failure variants of `ApiResult<T>` returned by `apiFetch` and `apiResult`, including typed client calls; network failures (`status: 0`) return empty headers (#1365).
- File storage: new `s3_addressing_style` setting (`auto` | `path` | `virtual`, default `auto`, env name `SM_FILE_STORAGE_S3_ADDRESSING_STYLE` for `smpy settings import-from-env`) passed to botocore as `Config(s3={"addressing_style": ...})`, so on-prem stores such as MinIO or NetApp StorageGRID can pin path-style buckets; the S3 CSP `connect-src` origins follow the chosen style (#1366).
- Hosting / CLI: add `python -m simple_module_hosting gen --for-build` for module JS dependency sync, i18n keys and page manifests without the development CLI. Share the frontend step order with incremental `smpy gen`; keep API types as a development/commit-time step. Container templates and the reference image use the runtime command (#1368).
- Users: add DB-backed `oauth_oidc_allowed_issuers` and opt-in `oauth_oidc_trust_email_from_issuer` for generic OIDC sign-ins, with exact validated issuer matching and settings validation refusing empty or multi-tenant Entra email-trust policies. Defaults preserve the existing issuer and email policy (#1370).

### Changed

- Menus: **behaviour change** — `MenuItem.order` now sorts within the item's group, and groups are placed by their registered order instead of their lowest item. Ungrouped items render first. Legacy group labels (`"System"`, `"Access"`, `"Content"`) resolve case-insensitively onto the canonical groups; other strings become ad-hoc groups placed after the registered ones. Framework modules now register keys and canonical group keys.
- Hosting: **behaviour change** — `GET /health/ready` answers 503 (same JSON body) when the aggregate status of probe-safe checks is `unhealthy`, allowing readiness probes configured for this endpoint to detect failure from the HTTP status; `healthy` and `degraded` stay 200. `/health/live` and the Docker healthchecks targeting `/health` are unchanged (#1369).

### Fixed

- File storage: build CSP `connect-src` from the running S3 backend's boot settings, keeping presigned uploads working after saving restart-required endpoint, bucket, region or addressing-style changes and before restarting (#1375).
- UI: the command palette opens only on Ctrl/⌘+K, no longer on Ctrl/⌘+Shift+K or Ctrl+Alt+K, so it does not open together with the chat drawer (Ctrl/⌘+Shift+K) (#1385).
- Users: the admin **Add people → Create account** form shows a 422 validation message (for example a reserved email domain) on the field it names, instead of the generic "Failed to create user"; editing the field clears it (#1383).
- i18n: `configureI18n` / `updateI18n` no longer overwrite `<html lang>` while the server-rendered page marks it with `data-shell-lang`, so public pages that declare their own content language keep it for a visitor whose UI locale differs. The first Inertia visit to another path drops the marker and resyncs `lang` (#1381).
- Background tasks: defer eager SQLite execution-history writes to one ordered background thread when an event loop is running, preventing signal handlers from freezing concurrent requests while waiting for SQLite's write lock. Failure events publish after history commits. Shutdown drains writes and signal events before teardown and again after durable deliveries; submissions rejected during shutdown fall back to synchronous writes (#1378).
- Hosting / Inertia: JSON validation errors containing non-finite floats (`NaN`, `Infinity`, `-Infinity`, `1e999`) now return the usual 422 instead of a 500; `sanitize_error_payload` replaces non-finite floats in echoed `input`/`ctx` with `"NaN"`/`"Infinity"`/`"-Infinity"`. Inertia form submissions keep their redirect with flashed field errors (#1364).
- Background tasks: each thread's worker outbox engine now caps its default pool of 1 + 2 overflow connections by `SM_BG_TASKS_DB_POOL_SIZE` / `SM_BG_TASKS_DB_MAX_OVERFLOW`. The deployment guide explains how to budget these pools alongside the sync signals and app pools under a per-role Postgres `CONNECTION LIMIT`. In-process durable delivery reuses the app pool; the web-side signals engine already honoured these settings (#1367).
- Vite plugin: default production builds and previews to `base: '/static/dist/'` so bundled font URLs and lazy-import preloads resolve under the host's static mount. Respect explicit bases and keep development unchanged; host and scaffold configs inherit the shared default (#1372).
- Users: generic OIDC refuses an Entra ID token whose `tid` does not match its issuer's tenant and, once `oauth_oidc_allowed_issuers` is set, Entra guests (`acct`, `#EXT#` names, a foreign `idp`); with no allowlist guests sign in as before. It reuses the Microsoft provider's ID-token/nonce validation and guest checks, and Microsoft email trust also recognises the `acct` guest claim. Issuer email trust applies only when `email_verified` is absent, never to a present null or malformed value (#1370).

## [0.0.52] — 2026-12-02

### Added

- CLI: add `--version` / `-V` option to `smpy` to print the installed `simple_module_cli` version (`smpy <version>`) and exit 0 (#1347).
- Core / Hosting: support request-aware CSP providers (`provider(app, request)` alongside backwards-compatible `provider(app)`) and per-response `add_csp_source(request, directive, source)` / `add_csp_sources(request, pairs)` / `get_csp_sources(request)` helpers (exported from `simple_module_core` and `simple_module_core.web.csp`) so modules can allow per-resource external origins for a single response without leaking across requests; reject CR/LF in CSP source tokens (#1357).
- Core / Hosting / CLI / Testing: add zero-infra periodic schedules — `ScheduledJob`, `ScheduleContext`, `ScheduleRunResult`, `ScheduleRegistry` (`app.state.sm.schedules`), and `ModuleBase.register_schedules(registry)` with strict `0 < timeout < ttl` validation and explicit `platform` / `per_tenant` scoping; hosting runner (`simple_module_hosting.scheduling`) with fail-closed leases, `asyncio.timeout` cooperative timeouts, fresh `correlation_id`, cleared `current_user_id`, isolated `ExecutionContext` (`sm_context`), strict `no_tenant()` / `tenant_context()` isolation (`active_tenants(app)`), per-tenant error isolation, Sentry reporting, and a `probe=False` `hosting.scheduler` health check; opt-in `SM_IN_PROCESS_SCHEDULER` lifespan runner (refusing `InProcessLeaseBackend` in production, clamping sub-30s intervals on SQLite, applying jitter, and enforcing a 5s aggregate shutdown timeout before `on_shutdown` / `engine.dispose()`); `smpy schedule list [--json]` and `smpy schedule run [--job NAME]` CLI commands; and deterministic `await run_schedule(app, name)` in `simple_module_test` (#1349).
- Core / Testing: add a `ContextVar`-scoped `set_clock`/`reset_clock` hook in `simple_module_core.runtime.datetimes.utcnow()` (refusing activation when `SM_ENVIRONMENT` is outside `development`/`testing`, and reset in `reset_process_state()`) and ship `clock` (`TestClock`), `override_flags` (`FlagOverrides`), and `captured_tasks` (`CapturedTasks`) fixtures in `simple_module_test` with automatic teardown cleanup (#1349).
- Core / Hosting: add HMAC signed and temporary signed URL primitives (`sign_url`, `sign_temporary_url`, `verify_signed_url`, `SignedUrlError`, `SignedUrlVerification` in `simple_module_core.runtime.signed_urls`, HKDF-derived via `b"simple-module/v1/core/signed-url"` with mandatory `purpose`, key rotation, canonical query signing, and configurable max TTL cap) plus hosting integration (`RequiresSignedUrl`, `build_signed_url`, `build_temporary_signed_url`, `GATE_SIGNED_URL` for `SM031`/OpenAPI/`token_guard` ambient token demotion or refusal, and `Referrer-Policy: no-referrer` + `Cache-Control: private, no-store` response headers) (#1349).
- CLI: add `--json` output to `smpy doctor`, `smpy migrations status`, and `smpy module list`, emitting a single allowlisted JSON document to `stdout`, routing logs/warnings to `stderr`, scrubbing URL userinfo and credential-like values, and preserving non-zero exit codes on errors (#1349).
- Core: `warn_ignored_env_vars` (invoked automatically at boot by `ModuleSettingsRegistry.register` for `DbBackedSettings` subclasses) logs one warning per leftover `SM_<MODULE>_*` environment variable without logging its value, naming the DB setting to configure instead (#1329).
- Hosting: `HostSettings.csp_frame_src` (`SM_CSP_FRAME_SRC`, live runtime setting accepting a JSON array or comma-separated origins) allows permitting external iframe embed origins in CSP `frame-src` (`'self' blob: <origins>`) without weakening `script-src` or `default-src` (#1331).
- Inertia / Hosting: `HostSettings.inertia_encrypt_history` (`SM_INERTIA_ENCRYPT_HISTORY`, default `true`, live runtime setting), `InertiaConfig.encrypt_history`, `inertia.encrypt_history(enabled=...)`, and per-response `inertia.render(..., encrypt_history=True|False|None)` allow opting out of (or back into) Inertia history encryption host-wide or per page, with `history.state` guidance added to `docs/frontend/inertia.md` (#1334).
- Users: add `oauth_microsoft_display_name` (default `"Microsoft"`) on `UsersSettings` so apps can customize the Microsoft sign-in button label, matching `oauth_oidc_display_name` (#1338).
- Branding / Users / UI: let apps brand the stock login page without overriding it — add optional `login_heading` and `login_tagline` fields to `BrandingSettings` (shared as `branding.loginHeading` / `branding.loginTagline` and editable at `/admin/branding` and per tenant), add a `LoginAside` layout override on `LayoutComponents` (`registry.registerLayout('LoginAside', ...)`), and export `LoginForm`, `WaitingOnYou`, `DemoSignIn`, `useLoginState`, and `signIn` from `@simple-module-py/users/ui` (`modules/users/users/ui/index.ts`) (#1340).
- Hosting: `HostSettings.logout_redirect_url` (`SM_LOGOUT_REDIRECT_URL`, blank by default) configures the post-logout destination for local Users sign-out; when unset, `logout_redirect_url(app)` redirects to `/` if the host serves a root route and falls back to `/users/login` otherwise (#1330).
- Users / Docs: document the app upgrade workflow across framework versions and the schema changes Alembic autogenerate misses (partial/expression indexes such as `ix_users_user_email_lower` gaining `WHERE email IS NOT NULL`, and pre-migration uniqueness checks), and export reusable Alembic helpers `check_unique_oauth_identities(op)` and `recreate_user_email_lower_index(op, *, partial=True)` from `users.contracts.migrations` (#1333).
- Users / Core: `UserDirectory.search(..., exclude_roles=...)` (implemented in SQL via `NOT EXISTS` in `UsersDirectory.search` before `LIMIT` is applied; accepted as a no-op by `NullUserDirectory` and OIDC/Keycloak `CacheDirectory`, which do not store roles) lets callers exclude users holding specified roles without post-limit filtering (#1313).
- DB / Resource Access: add batched `resolve_can_map(session, policy, principal, model, rows, actions=...)` and single-row `resolve_can(...)` helpers in `simple_module_db.queries.resource_policy` to serialize per-row `dict[str, bool]` UI ability hints for Inertia props without N+1 queries, omitting unviewable rows (preserving the 404-vs-403 existence-oracle invariant) and falling back to batched `policy.filter()` queries so external `sharing` grants stay truthful (#1349).
- Core / Hosting / BackgroundTasks: add unified `ExecutionContext` (`sm_context` and `execution_context` in `simple_module_core.runtime.context`) with bounded primitive `public` vs strictly in-memory `hidden` bags and read-only authority projections (`tenant_id`, `user_id`, `all_tenants`, `correlation_id`), plus `@request_once` per-request async memoization (`simple_module_core.runtime.memo`) keyed on `(tenant_id, all_tenants, user_id, fn, args_key)` with concurrent in-flight deduplication and safe non-request no-op behavior. Scoped in raw ASGI middleware, scrubbed into `JsonFormatter`, retained log sinks, and Sentry `contexts.execution`, unified with `background_tasks` log context (**Behaviour change:** `bind_task_context(...)` now backs onto `sm_context.public` and rejects reserved authority keys such as `tenant_id`, non-primitive values, and entries exceeding the 32-key / 4 KiB cap), and propagated across Outbox and Celery headers without overriding tenant/owner authority (#1349).

### Changed

- i18n / Docs: bump `react-i18next` from 17.x to 18.x in `@simple-module-py/i18n`, raising the minimum supported Node.js prerequisite in `docs/guide/installation.md` from Node.js 20+ to Node.js 22.12+ (matching Vite 8.4's `>=22.12.0` requirement on Node 22).
- Users: **Behaviour change:** OAuth signups under `allow_signup` (for providers not in `oauth_signup_providers`) now receive `signup_default_role` instead of the hard-coded `user` role, matching local self-signup (#1332).

### Fixed

- Users: validate `oauth_trusted_email_domains` entries in `normalize_domain` as bare DNS hostnames after IDNA encoding, rejecting URLs, paths, ports, queries, fragments, whitespace, empty labels, leading/trailing hyphens, and oversized labels/domains (#1336).
- Users: mark OAuth provider links in `LoginForm` with `data-native-link` so `startSpaLinkInterception` does not intercept provider redirects as Inertia XHRs and trigger CSP `connect-src 'self'` errors (#1339).
- Settings UI: field descriptions now render reST double-backtick (`` ``code`` ``) and Markdown single-backtick (`` `code` ``) spans as inline `<code>` elements instead of literal backticks (#1330).
- UI / CLI scaffold: `--font-display` now falls back to `"DM Sans"` before system fonts, and the scaffolded `templates/index.html` now loads `Sora` and `JetBrains Mono` alongside `DM Sans` and sets `<html lang="{{ request.state.locale or 'en' }}">` (#1330).
- i18n: `configureI18n` and `updateI18n` now synchronize `document.documentElement.lang` with the active locale on boot and Inertia locale switches (#1330).
- Users: `POST /users/logout` now uses `logout_redirect_url(app)` so hosts without a `/` route do not 404 after sign-out, and `GET /users/login` redirects already signed-in users (unless displaying a recognized `oauth_error`) in `?next=` → saved session destination → `login_redirect_url` order, guarding against self-redirects and falling back to `/users/me` when the host default resolves to `/` without a root route (#1330).
- Users: invalidate the cached browser-session `user_ctx` on `PATCH /api/users/me` and on `PATCH /api/users/admin/{user_id}` when editing the currently signed-in user, so shared `auth.user` props reflect updated name and email on the next request (#1314).
- Users: unify `MAX_FULL_NAME_LENGTH` to 200 characters across server schemas and client inputs, trim leading/trailing whitespace, and reject blank, whitespace-only, or over-limit `full_name` values with 422 field errors instead of storing blank strings or returning 500 (`AcceptInviteRequest` keeps the admin-supplied pre-filled name when left blank) (#1315, #1335).
- Users: render Profile page card titles (`Details`, `Password`, `Sessions`, `Preferences`) as `<h2>` headings under the `<h1>` page title so the heading hierarchy no longer skips a level (#1316).
- Users: display inline 422 field validation errors for `email` and `full_name` on the admin user edit Details card instead of collapsing them into a generic failure banner (#1337).
- Users: mark the Profile page `full_name` field `required`, display the 200-character limit hint linked via `aria-describedby`, and sync the input to the server-trimmed name on save (#1346).
- Users: add typed OpenAPI responses to built-in auth routes (`TokenRevokeResponse` on `DELETE /api/users/auth/token`, `302`/`303` `RedirectResponse` on OAuth `/login` and `303` on `/callback`, and `{"type": "null"}` on stock `fastapi-users` reset/verify endpoints) so `smpy gen` emits zero `untyped response` warnings for `users` (#1348).

### Removed

- Auth: remove the deprecated `Request` calling convention on `auth.contracts.events.session_logout_event` (scheduled for removal in `0.0.52`); pass the validated session `UserContext | None` directly (#1129).

## [0.0.51] — 2026-11-29

### Added

- `ModuleBase.doctor_diagnostics(database_url)`: an optional, read-only override through which a module adds findings to `make doctor` / `smpy doctor` (never run at boot). A hook that raises or returns something other than `Diagnostic` objects is reported as `SM036` (ERROR) without its exception text, and Doctor continues with the other modules. The `users` module uses it for `SM035` (WARNING): no `users.base_url`, `host.public_base_url` or `host.forwarded_host_allowlist`, so account emails have no origin (#1126).
- CLI: `smpy fix-imports` rewrites imports of the framework paths deprecated by the domain-area layout moves (`import`, `from … import`, `from pkg import moved_module`, attribute chains and dotted strings) to their new area paths; `--check` fails CI while old paths remain and `--diff` previews. The rename table is generated from the registered shims by `scripts/gen_import_renames.py` (#1148).
- CLI / Hosting: `smpy new` now scaffolds a `cli/` project CLI package (as a sibling uv workspace member wired to `simple_module_remote`) and includes `simple_module_api_tokens` by default (`--no-cli` to opt out, `--cli-name` to override the command name), adds `make cli-schema` / `make ci-cli-schema-fresh` targets and CI/release workflows, adds idempotent `smpy add cli` (never overwrites edited files and reports `api_tokens` setup steps when missing), and adds `smpy openapi export --app <module:factory>` to export the real host app offline without a database (#1181).
- Project CLI (`simple_module_remote`): curated command provider interface (`CuratedProvider`, `CuratedContext`, `CuratedError`, required-operation gating with `doctor` reporting for hidden providers, `Provider: <name>` help attribution, `raw` fallback preservation, and `[curated] providers = [...]` allowlisted `simple_module_remote.commands` entry points) plus first-party curated command groups for `users`, `settings` (including `is_secret`-aware `export`/`import` with `0600` output and mask refusal, plus cross-environment `diff`), and `tenants` (#1180).
- ApiTokens / Project CLI: RFC 8628-inspired browser device-approval login (`POST /api/api_tokens/device/start`, `POST /api/api_tokens/device/token`, session-only + CSRF-protected `/api-tokens/device` approval UI, `api_tokens_device_request` table in migration `e7f1b9c3d405`, Fernet-sealed one-time token delivery, bad-code lockout, rate limits, and audit trail) and `smdev login [--no-browser]` with automatic `whoami` verification and best-effort `schema sync` (#1179).
- Users: generic OIDC (`oauth_oidc_*`) now uses S256 PKCE, nonce, and JWKS-validated ID tokens with issuer-scoped `(oauth_name, issuer, account_id)` linking, adds `oauth_oidc_associate_by_email` (default `true`) to disable email-based account linking, makes `User.email` and `OAuthAccount.account_email` nullable with a partial unique `lower(email)` index (`WHERE email IS NOT NULL`, migration `d3e9a5b7c124`), adds idempotent `users.contracts.ensure_oauth_user(...) -> UUID` for pre-creating OAuth-linked users without placeholder emails, and backfills `User.email` from verified IdP email claims on sign-in when unset (#1222, #1278).
- Hosting / UI: `HostSettings.expose_required_permission` (`"always"`, `"admin_only"`, `"never"`) controls whether 403 responses and error pages expose the missing permission string; `@simple-module-py/ui` `LayoutComponents` now supports `AppLayout` and `ErrorLayout` overrides (used by `ErrorShell` and `users/pages/Profile.tsx` via `AppShellLayout`) (#1253, #1232).
- Users: `/users/login?next=...` now honors validated same-origin `next` query targets via `safe_next_or_none` (#1232).
- Frontend / CLI: module pages can now import host-owned UI components via `#host/*` (resolved to `host/client_app/` by `@simple-module-py/vite-plugin`, scaffolded in `host/client_app/tsconfig.json` by `smpy new`, and injected into generated module tsconfigs by `smpy gen` / `smpy host typecheck` when missing), documented in `docs/module-authoring.md` (#1223).
- OIDC: `oidc.contracts.ensure_oidc_user(session, issuer, subject, *, email=None, full_name=None, user_id=None) -> UUID` idempotently reserves a stable framework UUID for an `(issuer, subject)` pair before the user's first OIDC sign-in (#1218).
- Users: `users.contracts.allow_demo_write(app, method, pattern)` and `users.contracts.allow_demo_write_predicate(app, predicate)` let hosts and modules allow demo accounts to write to specific routes or resources while keeping the rest of the instance read-only; `auth` `principal_guards` now accept async callables as well as sync ones (#1216).
- Hosting / Core: `CspSourceRegistry.exempt_prefix(prefix, *, exempt_frame_options=False)` lets a module take ownership of the `Content-Security-Policy` (and optionally `X-Frame-Options`) for a route prefix such as `/p/`, while `SecurityHeadersMiddleware` keeps `X-Content-Type-Options: nosniff`, `Referrer-Policy`, and HSTS enforced (#1284).
- File storage: `runResumable`, `findSession`, and `discardSession` in `resumable-upload.ts` now accept an optional `base` URL (defaulting to `/api/file-storage/uploads` with trailing slashes stripped) so modules wrapping resumable uploads behind their own routes can reuse the client (#1292).
- Sharing: `ShareDialog` now supports controlled `open` / `onOpenChange` props and a `trigger` prop (`null` to omit the trigger, a custom `ReactNode`, or `undefined` for the default button) so host pages can open it programmatically (#1293).
- File storage: `StorageBackend.put_many(items, *, max_concurrency=16)` and `delete_many(keys)` (with `PutItem` exported from `file_storage.contracts`), reusing a single `aioboto3` S3 client context per batch and chunking S3 `DeleteObjects` in batches of up to 1,000 keys (#1304).

### Changed

- Framework: move the planned removal version for the 143 domain-area layout compatibility shims (`simple_module_{core,db,hosting,inertia,test}`) from `0.0.52` to `0.0.55` (#1148).
- Hosting: `login_redirect_url` now falls back to `/` when the Dashboard module is not installed instead of picking the first arbitrary module view prefix (#1232).
- Inertia / Hosting: authenticated HTML responses now emit `Cache-Control: private, no-store` (with `ETag` removed) and authenticated Inertia pages enable `encryptHistory` by default so signed-in pages are not restorable via Back after logout (#1232).
- UI: darken `--input` border contrast in light and dark themes to meet WCAG 1.4.11 (≥ 3:1), expand touch targets on `Input`, `Checkbox`, and `RadioGroupItem`, and prevent horizontal overflow in `SidebarLayout` at 200% zoom (#1232).
- OIDC: **Behaviour change:** `OidcSettings.role_mapping` now defaults to `{}` instead of `{"admin": "admin", "user": "user"}` so no shared-IdP role grants application privileges until explicitly mapped (#1217).
- **Behaviour change:** account emails (including companion verification emails for HTTP-initiated single and bulk invites) fall back to the resolved request origin when the host is allowlisted and both configured origins are blank. Non-loopback HTTP requires a trusted proxy peer (#1126, #1136).
- `ForwardedHostMiddleware` and the allowlist now accept bracketed IPv6 hosts (`[2001:db8::1]:8443`) and reject ports above 65535 and values with trailing characters (#1126).

### Fixed

- Project CLI engine (#1182, #1208): support `limit`/`offset` and `page`/`page_size` pagination styles in `--all`/`--limit`, make `--all --dry-run` print the first page request, validate `format: uuid` path and query parameters client-side, support array-index paths (`a.0.b=val`, up to 1000, no negatives), `@file` schema coercion, and `\@` literal `@` escaping in `--set`, add `--clear-tenant` and `--tenant ""` on `env add`, harden `config.toml`/`credentials.toml` atomic writes (`secrets` suffix, directory `fsync`, `O_NONBLOCK` FIFO read protection), reject decoded NUL and whitespace in path parameters, never re-attach `Authorization` after a redirect leaves `/api/`, resolve `$ref` on array `items` for enum choices, disambiguate colliding query option flags, treat `*/xml` and `*+xml` responses as text, and point 401/403 hints at `<CLI>_TOKEN` when the token came from the environment.
- Project CLI engine (#1241): a 403 that explains a refused action no longer suggests logging in again; the `schema sync` hint appears only for a route or method mismatch (404 with no detail or the router's exact `Not Found`, 405) or a 422 for a missing or unknown field; a generated command's `--help` lists up to 40 top-level JSON body fields (`*` = required); the schema fingerprint hashes content, so the bundled and live copies of one schema match; `login` to a configured environment makes it current when none is (a config that cannot be written only warns).
- Audit log CSV export adds `auth_kind` and `token_id` columns after `tenant_id` (#1242).
- Users: enforce `MAX_FULL_NAME_LENGTH = 255` on `full_name` across user input schemas (`SelfProfileUpdate`, `UserUpdate`, `UserCreate`, `UserInvite`, `UserAdminCreate`, `UserDetailsUpdate`, `AcceptInviteRequest`) so oversized names return 422 instead of a database truncation error, surface inline field errors on `ProfileDetailsCard`, and pluralize the Add people email chip counter (`1 address` vs `N addresses`) (#1282, #1283).
- Branding: validate non-empty `app_name` client-side on `/admin/branding` with an inline alert and disabled Publish button (#1283).
- Settings: extract pydantic numeric bounds (`ge`/`le`/`gt`/`lt`) into module settings metadata, wire HTML `min`/`max` and client-side range validation with Save disabled on invalid values, and add upper/lower bounds on host and background-tasks database pool settings (#1283).
- UI: `InlineBanner` warning tone descriptions now use full-opacity `text-amber-800` instead of `text-amber-800/80` in light mode to meet WCAG AA color contrast (#1301).
- Hosting: `SM012` no longer warns when a module's `register_settings(app)` only registers a file access policy for the module via `register_file_access_policy(...)` (#1296).
- Testing / CLI: set `asyncio_default_fixture_loop_scope = "function"` in root `pyproject.toml` and `smpy new` workspace/host `pyproject.toml` templates to silence `pytest-asyncio`'s `PytestDeprecationWarning` (#1291).
- File storage / Background tasks: non-eager `enqueue_after_commit` publishes (including multipart upload checksum scheduling) now offload off the event loop with a bounded timeout, `retry=False`, and `max_retries=0` so an unreachable or stalled broker logs a warning instead of hanging upload completion or blocking the event loop (#1288).
- File storage: generic `/api/file-storage/uploads/{id}*` routes now refuse module-owned upload sessions (`owner_module` set) with 404 so only the owning module can resume, upload parts for, complete, or abort them (#1289).
- **Behaviour change:** `useLeaveGuard` confirms browser Back/Forward navigation with the same prompt as link visits; when the Navigation API is available, cancelling a same-document traversal prevents it before history index or `popstate` changes (falling back to `popstate` capture for non-cancelable same-document traversals or browsers without the Navigation API), suppresses Inertia remounts on hash-only traversals, and avoids duplicate prompts on recovery reloads (#1174).

### Security

- **Behaviour change:** `ForwardedHostMiddleware` no longer widens a `trusted_proxy` CIDR that has host bits set (`10.0.0.5/24` used to trust all of `10.0.0.0/24`). Such an entry now trusts no peer, matching uvicorn's `ProxyHeadersMiddleware`, and boot logs a WARNING naming the intended network. Write the network address (`10.0.0.0/24`) instead.

### Security

- **Behaviour change:** `ForwardedHostMiddleware` no longer widens a `trusted_proxy` CIDR that has host bits set (`10.0.0.5/24` used to trust all of `10.0.0.0/24`). Such an entry now trusts no peer, matching uvicorn's `ProxyHeadersMiddleware`, and boot logs a WARNING naming the intended network. Write the network address (`10.0.0.0/24`) instead.

## [0.0.50] — 2026-11-28

### Added

- File storage: `file_storage.contracts.store_path` accepts `owner_module` (private uploads, `public=False`), `file_storage.contracts.delete_file(file_id)` provides synchronous worker-side soft-delete with best-effort post-commit object removal, `file_storage.contracts` lazily re-exports `UploadSessionService`, and `UploadSessionService.create(..., owner_module=...)` persists `owner_module` on `UploadSession` (migration `c2d8f4a91e30`) and applies it on `complete()` with matching policy checks (#1277, #1285).
- File storage: `file_storage.contracts` now re-exports `FileStorageService` and `get_file_storage_service` for module-owned upload routes, with lazy imports to avoid import cycles (#1231).
- Hosting: `build_host_app(..., app_name="Acme")` and `create_app(..., app_name="Acme")` supply an app-local default for the API title, branding, Inertia titles and users' account emails. Environment and DB overrides retain priority; scaffolded hosts pass their project name (#1225).
- User directories: `search(..., match_email=False)` matches full names before the result limit, and every built-in provider supports case-insensitive exact `find_by_email`. The optional `EmailLookupUserDirectory` protocol supplies the lookup default without changing legacy structural conformance; default search behavior is unchanged. Third-party `UserDirectory` implementations keep working at runtime; to stay statically conformant they should accept the new keyword-only `match_email: bool = True` parameter on `search` (#1227).

- Hosting: `api_equivalent(method, path)` / `api_exempt(reason)` view-route markers (`simple_module_hosting.auth.api_equivalent`) and `view_route_offenders(app)`; every shipped non-GET view route, and the module scaffold's form actions, now names the token-reachable `/api` route(s) that do the same (one per scope) or why none may (#1178). `POST /api/dashboard/doctor/rerun` deliberately accepts the delegable `dashboard.doctor` permission, while the `/admin/doctor` page needs the `admin` role
- API-token reach for the project CLI (#1178): `RequiresCsrf` skips the CSRF check for token principals (PAT and service key; cookie sessions stay protected, and session dicts never carry token fields); tenant list (`GET /api/tenants/`, pinned to the token's tenant) and create (`POST /api/tenants/`, needs `tenants.platform.manage` even with self-service on) admit tokens, while switch, leave and accept stay session-only; principals carry `token_id`, and audit rows record `auth_kind` and `token_id` (migration `c5e8a1f3d702`); a token cannot suspend its own tenant (409 `cannot_suspend_own_tenant`), other platform tenant routes stay reachable by platform-admin tokens.
- New token-capable API routes (#1178): `POST` settings test-connection (needs `settings.view` and `settings.edit`), users admin detail, roles and linked sign-ins under `/api/users/admin/...`, dashboard doctor (`dashboard.doctor`), and sharing admin (`/api/sharing/admin/shares`).
- `GET /api/_meta/openapi` returns the live OpenAPI document with `ETag`/`If-None-Match` for callers holding the new `host.openapi.read` permission (admins have it) (#1178). `smdev schema sync` caches it per environment, and `--schema live|bundled` picks the command source; a live schema can only add confirmations. See `docs/guide/project-cli.md` (Live schema and Credential matrix).
- Settings editor redesign: every field has a translated label, help text and choice labels (new `settings_form` locale section per module, English and German; host settings in the `hosting` catalog with Spanish too), grouped cards, a source badge on each field (Default / Overridden / Set by environment / Write-only / Unsaved; an untouched switch at its default shows none) instead of the env-var column, a sticky save bar with Discard, and a module dropdown on phones. `mail` and `site_lock` now ship locale files. Module authors: see `docs/framework/settings.md` § Labels and help in the settings editor. **Behaviour change:** the editor no longer shows `SM_*` names for DB-only settings, and text inputs are no longer monospace.
- `simple_module_remote`: a client-only engine that generates a project CLI (environments, origin-bound credentials, guarded HTTP, generated commands) from an OpenAPI schema, and `smdev` (`host_cli/`), the dev host's CLI built on it with a bundled schema (`make cli-schema`, checked by `make ci-cli-schema-fresh`). See `docs/guide/project-cli.md` and `docs/framework/remote-cli.md`.
- `GET /api/_meta/whoami` also returns `tenant_slug` when a module owning tenants publishes `app.state.tenant_slug` (`simple_module_core.access.tenancy.tenant_slug`); the `tenants` module does (#1205). `GATE_SESSION` (`simple_module_hosting.auth.token_guard`) marks a dependency that refuses tokens itself, so such routes export `x-sm-token: false`; the `api_tokens` management routes use it (#1185). `file_storage` declares the octet-stream body of `PUT .../parts/{part_no}` in OpenAPI (#1188).
- `smdev` / `simple_module_remote` QA fixes (#1186, #1187, #1189, #1190, #1191, #1194, #1195, #1196, #1199, #1200, #1201, #1202, #1203, #1205, #1206): `-o id` falls back to `name`/`key`/`slug`/`email` and refuses unsafe identifiers; a required all-optional body is sent as `{}`; NaN/Infinity and malformed tokens are refused; `env remove` deletes stored logins; invalid redirect URLs fail cleanly; non-JSON GET bodies stream; empty path values are refused; `<CLI>_URL` defines an unconfigured env for CI; same-origin redirects under `/api/` keep the token; `--tenant` takes a slug or id and stored logins are checked against the tenant their token is pinned to. See `docs/guide/project-cli.md`.
- `smdev` / `simple_module_remote` polish and hardening (#1192, #1197, #1204, #1207): sanitise-then-redact error text, URL/tenant/env-name validation, guarded redirect hops (no plain http, link-local, metadata or private targets), exact protected-environment confirmation, `--out ''` refused, 429 wait notice, bidi stripping; empty-table and `--columns` handling, CSV with `-o` refused, `204` note, quiet broken pipe, nullable enum choices, group descriptions, `--version`, click's default help for a bare group, `--tenant` ignored with a note on single-tenant servers, `logout` of nothing exits 1, and documentation of install, tokens, output defaults, `api`, `raw` and the banner.
- `smdev` retest fixes (#1189, #1197, #1209): numbers that overflow to infinity are refused, environment URLs are stored canonical and reject empty userinfo, a single-tenant login uses the plain slot, banners name a tenant by slug, `doctor` shows `slug (id)`, the stored-login warning only appears when a login exists, "No active organisation" is treated as a tenant reason, and OS errors name the file and reason.
- `smdev` re-ship review fixes: tokens are never re-attached to redirect URLs with encoded traversal or parser-ambiguous paths, `GET /api/_meta/whoami` returns `tenant_slug` only for the validated request tenant, server tenant identities are validated, error and hint text is sanitised before redaction, config URLs are validated before normalising, `-o id` refuses unrenderable bodies, required raw bodies need `--body-file`, repeated `--set` builds arrays, and keyring `env remove` is more robust.
- `smdev` re-ship pass 2: keyring logins are serialised with a lock file and the index is written before the credential, a failed keyring deletion keeps the environment and fails `env remove`, repeated `--set` array accumulation stops when the field is replaced, `-o id`/`-q` fail on empty responses, the framework's token refusal text is a session-only hint, and responses of any `*/*+json` type are rendered as JSON.
- `smdev`: the keyring lock fails closed where `fcntl` exists, and `api` on a session-only schema route gives the session-only hint.
- Hosting adds `x-sm-token` to each published OpenAPI operation and `GET /api/_meta/whoami` for signed-in callers, including API tokens. Published `HEAD` operations now carry the same `security` and `x-sm-token` annotations as the other methods.
- Core audit-link registry: `AuditLink.for_model(..., user_id_field=...)` declares linked user ownership for target-user filtering; the link retains its model for live ownership lookups (#1166).
- `@simple-module-py/ui`: `useLeaveGuard` accepts an optional fourth `allowVisit` predicate to skip the Inertia leave prompt for visits that preserve unsaved fields; `ConfirmActionDialog` forwards `onCloseAutoFocus`; `SectionTitle` forwards `ref` and `tabIndex` to its heading (#1149).
- Users admin: remove individual linked OAuth sign-ins with confirmation and audit capture; warn about duplicate links per provider and explain how to sign in again when removing the last link (#1149).

- Users, Keycloak, and OIDC publish an in-process `UserLoggedOut` event after authenticated session logout (#1125).
- Regression coverage for Docker runtime/Compose invariants, the documented temporary-database migration roundtrip, and shared pytest configuration (#1088, #1089, #1090).

### Changed

- **Behaviour change:** mail `smtp_from` requires one valid mailbox with a local part and domain, persists the value with surrounding whitespace trimmed, and rejects blank values, address lists, header injection and values over 254 address characters or 320 total with a field-level 422. Invalid stored senders are logged and ignored during hydration, falling back to `no-reply@localhost` without deleting rows or discarding other settings (#1239).
- **Behaviour change:** `smpy new --with` and the wizard offer all 17 published modules, including `oidc`, `audit_log`, `keycloak`, `mail`, `sharing`, `api_tokens` and `branding`; `full` includes them all. Catalog requirements now match each module's `depends_on`, so optional ordering dependencies are no longer added to the scaffold's direct dependency list; package dependencies can still install them transitively. Multiple installed auth providers use the existing `SM_AUTH_PROVIDER` selection (#1213).
- **Behaviour change:** Settings API mutations (`POST /api/settings/`, `PUT`/`DELETE /api/settings/{setting_id}`, the system/tenant/user scoped `PUT`/`DELETE` routes, and `PUT`/`DELETE /api/settings/modules/...`) now also require `settings.view`, as the admin pages always did; a token or role holding only `settings.create`/`edit`/`delete` gets `403` (#1178)
- **Behaviour change:** `background_tasks` supports `SM_BG_TASKS_BROKER_URL` and `SM_BG_TASKS_RESULT_BACKEND` as non-deprecated per-field overrides for separate Redis databases or other transports. Only an override equal to the configured `SM_REDIS_URL` logs a redundant-setting INFO hint; production localhost checks and env → DB → default precedence are preserved (#1214).
- Keycloak and OIDC share internal browser-session resolution while preserving each provider's validation and renewal rules (#1169).
- **Behaviour change:** tenant `public_base_url` shares user `base_url` validation: blank or an absolute HTTP(S) URL without credentials, query strings or fragments, trimmed and persisted normalized, with path prefixes allowed. Both fields now enforce a 2,083-character limit. Invalid stored tenant URLs fall back to the blank default without deleting the rows. Tenant invitation lifetime help is English-only, and range/type errors name `invitation_ttl_hours` and its 1–720 hour range (#1175).
- **Behaviour change:** tenant `subdomain_base` now trims whitespace, lowercases and validates hostnames (maximum 253 characters); user `base_url` trims whitespace and requires an absolute HTTP(S) URL without credentials. Empty values remain allowed. Previously accepted invalid values are now rejected on save with a field-level 422. Invalid stored values are logged and ignored during hydration, falling back to the empty default; the database rows are not deleted. Settings saves persist normalized strings for these two fields. The tenant invitation lifetime description now states the 1–720 hour range (#1157).
- **Behaviour change:** Users refuses duplicate OAuth identities `(oauth_name, account_id)` with a database unique constraint (revision `b1153e9c7b62`, #1153). SM033 and the migration list every conflicting identity and affected user email/ID, directing administrators to remove extra links through the previous app version's admin user Edit page (Linked sign-ins → Remove). Errors refuse boot outside development; no links are removed automatically. Lost insert races return the existing `OAUTH_ACCOUNT_LINKED_ELSEWHERE` error.
- **Behaviour change:** Users refuses duplicate OAuth identities `(oauth_name, account_id)` with a database unique constraint (revision `b1153e9c7b62`, #1153). SM033 and the migration list up to 20 conflicting links and affected user emails/IDs, flagging further conflicts and directing administrators to remove extra links through the previous app version's admin user Edit page (Linked sign-ins → Remove). Errors refuse boot outside development; no links are removed automatically. Lost insert races return the existing `OAUTH_ACCOUNT_LINKED_ELSEWHERE` error.
- **Behaviour change:** mail exposes DB-backed `smtp_tls_mode` (`auto`, `starttls`, `implicit`); `auto` retains implicit TLS on 465 and STARTTLS elsewhere. Deployments that previously used implicit TLS on custom ports must select `implicit`; `smtp_tls=false` disables TLS in every mode (#1099).
- **Behaviour change:** worker images use a separate non-root runtime without build tools or uv; web and worker images copy only their runtime artifacts (#1088).

### Deprecated

- The former flat `simple_module_test._schema`, `database`, `fixtures`, `inertia`, `layout`, `mail`, `session_cookie`, `setup_wizard` and `tenant_client` paths are deprecated in favor of their `app`, `db`, `web` and `fakes` area paths. All 9 compatibility aliases warn on import and carry `remove_in="0.0.52"`; package-root exports, including the `inertia_page` callable, are unchanged.

- The former flat `simple_module_hosting.*` submodule paths are deprecated in favor of the `boot`, `config`, `pipeline`, `rate_limit`, `auth`, `error_handling`, `frontend`, `i18n`, `observability` and `locking` areas. All 50 compatibility aliases warn on import and carry `remove_in="0.0.52"`; package-root exports and lazy loading are unchanged.

- The former flat `simple_module_db.*` submodule paths are deprecated in favor of the `engine`, `models`, `scoping`, `auditing`, `schema` and `queries` areas. All 32 compatibility aliases warn on import and carry `remove_in="0.0.52"`; package-root exports and the tenant cleanup durable handler wire name are unchanged.

- The former flat `simple_module_core.*` submodule paths (including `migration_support`) are deprecated in favor of the `modules`, `access`, `eventing`, `settings`, `web`, `localization`, `mailer`, `runtime` and `migrations` area paths. All 51 compatibility aliases warn on import and carry `remove_in="0.0.52"`; package-root exports and durable event wire names are unchanged.

- `simple_module_inertia.response` is deprecated in favor of `simple_module_inertia.protocol.response` (and package-root `simple_module_inertia.InertiaResponse`); the compatibility shim emits `DeprecationWarning` on import and will be removed in `0.0.52`.

### Security

- **Behaviour change:** file storage confines object and multipart filesystem I/O to opened directory descriptors on supported platforms, refuses to traverse symlinks below the configured root, and opens reads before returning their streams. Directory swaps cannot redirect these operations outside the opened store. Windows and platforms without the required APIs retain the documented path-based fallback (#1269).
- **Behaviour change:** File storage rejects unsafe filesystem shards and Windows drive keys, confines resolved object paths (including symlinks) to the storage root, and excludes invalid or escaped paths from stale-object listing. Existing valid key paths and sharding remain unchanged (#1266).
- **Behaviour change:** SMTP delivery and mail **Test connection** refuse hosts with any link-local, metadata, unspecified, multicast or reserved/broadcast DNS answer, checking embedded IPv4 endpoints in mapped IPv6, NAT64, 6to4 and Teredo addresses. Connections use a vetted IP while preserving TLS hostname verification; loopback, private relays and NAT64 translations of allowed IPv4 destinations remain allowed (#1228).
- **Behaviour change:** Users login bootstrap credentials and click-to-fill buttons are available only to loopback clients in development. Non-loopback, missing or invalid client addresses, and any request carrying `Forwarded`, `X-Real-IP`, or `X-Forwarded-*` receive no credentials in HTML or Inertia JSON props. Partial reloads clear previously received credentials when the request becomes ineligible, and login responses use `Cache-Control: private, no-store`. Local proxies must preserve a forwarding header to be distinguished from local browsers (#1229).
- **Behaviour change:** refuse OAuth sign-in by verified email when the local account already has a different identity from the same provider, preserving its existing links and roles (#1128). This applies to every provider, including GitHub and Google: a user who recreates their provider account is refused until the old link is removed. The refusal is logged at WARNING with the provider and local user id.
- Mask JSON-encoded secret settings (embedded URL credentials and sensitive dict keys) consistently in `conceals_secret`, `Setting.__audit_redact_row__`, and Settings API `is_secret` discovery (#1064).
- Validate incoming `X-Correlation-ID` headers in `CorrelationIdMiddleware` for bounded length and safe token characters (#1065).
- Reject ASCII control characters in `file_storage` media types and `branding` image normalization, preserve validated MIME parameters while falling back safely on downloads, sanitize generated storage key suffixes, and enforce canonical `is_relative_to` confinement in `FilesystemBackend._resolve` (#1069).

### Fixed

- Core: `resolve_project_root` inspects `cwd` even when `cwd == $HOME` before stopping upward traversal, and the scaffolded Dockerfiles (`host.Dockerfile`, `host-flat.Dockerfile`) pin `SM_PROJECT_ROOT=/app` in the runtime stage so framework root discovery and relative SQLite URLs resolve to `/app` when the runtime user's home is `/app` (#1281).
- Database: raise `simple_module_db`'s `sqlmodel` floor to `>=0.0.45,<0.1` so `UTCDateTime` is guaranteed available on upgrades (#1280).
- **Behaviour change:** single-tenant resource principals, permission grant sources, and request feature-flag helpers use the install's tenant ID (`default_tenant`, otherwise `DEFAULT_TENANT_ID`), so tenant flag overrides for `"default"` apply without extra configuration. Headless principals use the same ID; database stamping, unbound read scope, and multi-tenant resolution are unchanged (#1261).

- Hosting and settings: error responses replace lone Unicode surrogates with U+FFFD while preserving validation payload fields, so malformed string input keeps its 422 status. Browser error pages, maintenance responses, standalone Inertia validation and form errors use the same sanitization (#1258).

- Settings editor: focus new secret inputs, distinguish unset secrets (including empty typed secrets) from stored values, announce only one JSON field error, replace invalid module deep links with the fallback, and keep the active module in rail search results (#1237).

- Settings: translate common validation errors in English and German with constraint values; preserve custom validator and unknown error messages (#1238).
- **Behaviour change:** UI: Sheet and Dialog close buttons have a 44px minimum hit area on all screens around their 16px icons, accept `closeButtonClassName` overrides, and use translated labels; the optional Dialog footer close label is translated too (#1254).
- **Behaviour change:** UI: `ConfirmActionDialog` restores focus to its opener after Escape, Cancel or confirmation, while preserving caller-provided focus handling and safely handling removed or unfocusable openers (#1255).
- Settings: drop locale keys no page uses (`settings.modules.back_link`, `no_fields`, `secret_badge`, `table.*`) (#1233).

- **Behaviour change:** Host GZip negotiation honors `Accept-Encoding` quality values across repeated fields, case-insensitive `gzip`/`x-gzip` tokens and wildcard fallback. Explicit `q=0` and malformed quality values refuse the coding; size thresholds, media exclusions and `Vary` behavior are unchanged (#1243).
- **Behaviour change:** `useDrawerA11y` accepts an optional fourth `{ desktopQuery }` argument for custom layout breakpoints, retaining the 64rem default and stable subscriptions for inline options. Modal drawers lock body scrolling and restore the previous style on close, desktop transition or unmount. The hook and options type are available from the UI package root and existing subpath (#1224).
- **Behaviour change:** Users keeps configured generic OIDC sign-in visible after failed boot discovery and retries on demand with exponential backoff (30 seconds to 10 minutes) and shared retries per worker. Unavailable providers return HTTP 503 to API callers or the existing friendly browser error; discovery recovery needs no restart, settings reload resets retries, and boot warnings redact secrets (#1226).
- **Behaviour change:** Doctor resolves imported page constants and module aliases, including relative imports within the scanned package. Unresolved render targets downgrade SM003 to informational findings instead of false unused-page warnings; SM004 still warns about resolved targets with missing pages (#1219).
- **Behaviour change:** `@simple-module-py/ui` imports its own modules through relative paths, so Vite 8.4 (Rolldown 1.3) optimises it without `INVALID_EXTERNAL_ID`; fresh `smpy new` apps (workspace and flat layouts) and the dev host now require Vite `^8.4.0` (#1212, #1245).
- Admin shell: improve primary text/button contrast, close the mobile drawer on Inertia navigation, reserve sidebar footer space, enlarge narrow/coarse touch targets, fit feature flags at tablet widths, wrap long user headings, use consistent section headings, and label search fields and the drawer toggle (#1184).
- Mail leaves pinned SMTP sockets under asyncio transport ownership after connection, preventing descriptor reuse during deferred shutdown; failed authentication always closes the SMTP client (#1228).

- **Behaviour change:** ORM audit capture records `<computed by database>` as the new value of a field updated with a SQL expression (for example a `session_version` bump) instead of the SQL text, so such updates stay on record; expression-valued fields on create are omitted. Role-assignment audit labels show `role · user email` for readers with `users.manage`, and the audit UI shows the marker as translated text (#1172).
- Audit log: index target-user history lookups by `(entity_type, entity_id)` to avoid scanning every entry of the same entity type (#1166; migration `819d8c5714a5`).
- **Behaviour change:** Keycloak and OIDC logout publish `UserLoggedOut` from the validated browser session even when an Authorization bearer token identifies the same or a different user. Identity capture uses local validation only and never renews tokens or calls the IdP; expired sessions publish no event, and cleanup revokes the original refresh token. Identity-capture failures are logged while logout cleanup continues (#1162).
- Users admin: keep Recent activity scoped to actions by the user, clarify its empty state, and always show separate links to all activity by the user and changes to the account (BUG-001, #1166).
- Audit log: add a `target_user_id` filter and removable chip for entries about a user, including registered linked OAuth accounts and role assignments; the users Edit page links separately to actor and target-user history (#1166).
- Settings validation errors and invalid-JSON hints are linked to their controls and announced (#1156).
- Settings secrets stay masked while editing, with Show/Hide and Cancel controls; secret controls lock during saves so Cancel cannot restore a stale mask (#1158).
- **Behaviour change:** Settings warns before discarding drafts, prevents repeated saves, reports empty module searches, and preserves the selected module in `?module=` URLs (#1159).
- Admin shell: wrap long doctor paths, enlarge touch targets and small text on narrow screens, label navigation, remove the nested settings main landmark and hidden search heading, improve dark muted-text contrast, name field Revert actions, and restore user-dialog focus (#1154, #1160, #1163).
- Users admin: removing linked sign-ins preserves unsaved details without a leave prompt, restores keyboard focus without stealing it on later renders, scopes empty-card retention to the edited user, and refreshes stale links after a 404 removal response (#1149).
- Keycloak user-cache writes tolerate malformed profile claims without losing the cached identity at sign-in. Missing or malformed emails preserve the last known address (empty for new identities); explicit null or empty `preferred_username` claims still clear the cached name (#1146).
- Settings controls announce their field descriptions through `aria-describedby`, including boolean descriptions in the trailing column (#1138).
- **Behaviour change:** Users logout publishes `UserLoggedOut` for the validated browser session even when an Authorization bearer token identifies the same or a different user. A bearer token without a valid browser session publishes no logout event. `session_logout_event` accepts the validated session `UserContext`; passing a `Request` positionally or through `request=` remains supported with a `DeprecationWarning` until removal in `0.0.52` (#1129).
- **Behaviour change:** file_storage public-file `HEAD` answers from metadata on S3 instead of redirecting to a GET-signed URL (#1139). Thumbnail `HEAD` reads cached size metadata without buffering bytes and probes cold sources without decoding or generating a variant; unknown variant lengths are omitted (#1140).
- During sign-in, bearer authentication, and session refresh, Keycloak principals default to an empty email when the email claim provides no string value and an empty name when neither `preferred_username` nor `name` provides a non-empty string (#1143).
- core: `EventBus.publish` runs sync subscribers inside its isolation: a raising sync handler is logged and the remaining handlers still run, and a sync handler that returns `None` no longer breaks the dispatch (#1134).
- Browser sessions now restore null email and name values as empty strings. Legacy session emails stored as `"None"` also restore as empty strings (#1133).
- file_storage: `HEAD` on a public file URL (and its thumbnail) answers like `GET` without a body, instead of `401`, so link checkers and download tools see public files (#1131).
- Skip host GZip compression for partial responses and already-compressed media types, preserving range headers and byte offsets (#1127).
- Preserve a response’s own Referrer-Policy and omit the host default on 304 responses so caches retain the existing policy (#1061).
- Settings descriptions for boolean fields remain visible when a stored override or secret hint occupies the trailing column (#1062).
- Plain SPA links to prefetched non-Inertia HTML pages perform a full page navigation instead of showing Inertia's invalid-response modal; retain the fallback through prefetched callback replay (#1101, #1094).
- Downloads preserve validated RFC 9110 quoted MIME parameters, including quoted charsets, for full, ranged and presigned responses while inline-content checks stay strict (#1100).
- Module settings updates and field resets acquire the same per-package PostgreSQL transaction advisory lock before reading overrides, keeping validation and writes serialized through commit (#1103).
- Repo Compose worker and beat explicitly pin the legacy broker and result-backend variables alongside `SM_REDIS_URL` to `redis://redis:6379/4`, overriding host `.env` localhost values and restoring upgrade compatibility after #1095 (#1097).
- Malformed Referer URLs fall back to `/`, including demo-guard Inertia refusals, instead of raising a server error (#1098).
- Overlapping app lifespans share ownership of process-global lease backends, closing each backend only after its last active owner exits while preserving replacement cleanup and engine disposal (#1102).
- Rebuild lease ownership after a fork, and skip closing a backend that a lifespan started during another app's shutdown has re-acquired (#1102).
- Clear `_AUDIT_PENDING_KEY` before flush and on `after_soft_rollback` so rolled-back savepoints never leak phantom audit records to a subsequent flush (#1066).
- Forward all active custom `ScopeFilter.bypass_option` flags during `bulk_audit._prefetch_ids` (#1067).
- Honor `__audit_exclude__` when logging hard-delete events (`db.entity.deleted`) (#1068).
- Service API tokens lose their principal and permissions when their pinned tenant is missing or inactive (#1070).
- Invite acceptance rejects disabled and external accounts before changing passwords or verification; previews require matching account identity and an eligible, unverified account (#1071).
- Demo refusals validate return URLs, and OIDC/Keycloak logout refuses browser requests marked cross-site through the shared hosting origin guard (#1072).
- SMTP uses STARTTLS on port 587, implicit TLS on port 465, and explicitly disables both when TLS is switched off (#1073).
- Site-lock session fingerprints use the application secret, and unlock attempt buckets have a bounded capacity with expired-first eviction (#1074).
- Clearing a module setting validates the resulting configuration before deleting its override; invalid and environment-pinned resets return field-level 422 errors (#1075).
- Keycloak startup normalizes trailing server URL slashes, and connection settings declare their restart requirement (#1076).
- Concurrent feature-flag override creation recovers from unique-key conflicts inside a savepoint without losing other transaction writes (#1077).
- Tenant search treats percent signs, underscores, and backslashes as literal characters (#1078).
- File upload and deletion events publish after successful database commit, allowing handlers to observe durable state (#1079).
- Serialize deferred startup, including settings hydration and secret persistence, and shut down successfully started modules in reverse dependency order even after deferred replay (#1080).
- Resolve the project root when creating each app so late `SM_PROJECT_ROOT` changes apply to static assets, templates and i18n (#1081).
- Keep Inertia version-conflict locations same-origin by escaping leading path separators, preserve all `Vary` fields and wildcard semantics, reject non-finite HTML JSON values, and allow rendering without session middleware (#1082).
- Normalize database lease connectivity and resource-unavailability failures while preserving SQL/schema errors, keep Redis lease clients per live event loop with cross-loop cleanup, and close active and replaced lease backends and startup-installed rate-limit stores during lifespan teardown (#1083).
- Wheel-installed module domain areas now contribute Tailwind sources and resolve host npm imports with package path boundaries (#1084).
- The permissions wheel declares its auth and SQLAlchemy user database dependencies (#1085).
- Shared UI owns offline translations, follows document dark mode for toasts, mounts toasts in public/auth layouts, respects SPA exclusion boundaries, clears completed navigation state, and skips leave prompts for prefetches (#1086).
- New app scaffolds use the production asset base and labelled migrations, install the tenant provider with `--tenancy`, and honor explicit entry-point selectors during generation (#1087).
- Beat health checks no longer require a worker inspect responder; Compose invokes Celery directly and shares `SM_REDIS_URL` for broker and results (#1088).
- Exclude dotenv paths from Biome, correct the migration example and secret/permissions/CLI/diagnostic guidance, and deduplicate the 0.0.48 release notes (#1089).
- Disable the anyio pytest plugin in shared addopts and register its compatibility marker so async tests use pytest-asyncio consistently (#1090).

### Removed

- **Behaviour change:** removed `SM_USERS_RESET_PASSWORD_TOKEN_SECRET` and `SM_USERS_VERIFICATION_TOKEN_SECRET`. Users derives both signing keys from the resolved host root. Reissue outstanding links signed with legacy overrides (#969).
- Removed the `smpy package-update` alias. Use `uv run smpy update` (#984).
- Removed the legacy `PERM_*` constants from api_tokens, audit_log, background_tasks, branding, dashboard, feature_flags, permissions, settings, sharing and users. Import `Permissions` from each module's `core.constants` and use its members for the same permission keys (#1037).

## [0.0.49] — 2026-11-20

### Added

- Settings env import supports repeatable `--only` package and `--prefix` filters, prints stored names without values, and runs as `python -m settings import-from-env` without the developer CLI (#1056).
- `MailMessage.headers` carries validated custom headers through SMTP and durable outbox delivery. Routing, MIME, authentication and delivery trace headers are reserved; the SMTP envelope uses only the configured From and message To addresses. Previously queued payloads without headers remain valid (#1053).
- Users `signup_default_role` selects the existing role granted to local self-signups (default `user`); blank or missing roles grant nothing (#1055).

### Fixed

- **Behaviour change:** settings env import validates the entire selected batch before writing and exits non-zero with value-free errors if validation fails. Variables outside registered DB fields, including env-only bootstrap credentials and process wiring, are explicitly skipped; no env-only field marker exists, so DB-readable background-task and Keycloak settings remain eligible. Standalone Typer invocation preserves the `import-from-env` subcommand (#1056).
- SMTP mail includes UTC `Date` and unique `Message-ID` headers, using the configured sender's domain when parseable (#1053).
- SMTP preserves long `List-Unsubscribe` URLs within the 998-character line limit without RFC 2047 encoding, while retaining encoded non-ASCII headers and SMTPUTF8 support for internationalized mailboxes (#1053).
- SMTP refolds long UTF-8 headers to respect the 998-byte wire-line limit (#1053).
- Store OAuth access and refresh tokens as unbounded TEXT so long Microsoft Entra tokens can sign in on Postgres; migration `a1054e9c7b62` widens both columns (#1054).
- **Behaviour change:** When reusing a schema, PostgreSQL test fixtures empty model tables with one `TRUNCATE ... RESTART IDENTITY RESTRICT`, so row-level `DELETE` triggers cannot block between-test resets. Foreign-key references from tables outside the reset list reject the reset, and lock waits fail after five seconds. Unowned public-schema sequences still restart at 1; statement-level `TRUNCATE` triggers still apply (#1052).

### Removed

- **Behaviour change:** removed the Makefile `SM_TEST_PG_URL` fallback and the host/scaffold `SM_VITE_PORT` fallback; both names are now ignored. Use `SM_TEST_DATABASE_URL` for Postgres tests and `uv run smpy dev --port 8201 --vite-port 5201` or `SM_VITE_DEV_URL` for development. Without `SM_VITE_DEV_URL`, Vite defaults to `http://localhost:5050` (#985, #983).

## [0.0.48] — 2026-11-19

### Added

- Module middleware can target `before_session`, `default` or `after_tenant` stages (`after="tenant"` runs inside Tenant and Locale). Host `customize(app)` can replace middleware with an explicit subclass implementation while retaining its position and constructor defaults. Only GZip, RequestLogging and ServerTiming can be disabled; security layers refuse disabling. Existing hook signatures and the default pipeline remain unchanged (#955).

- One frontend extension registry discovers module `ui/extensions.ts(x)` entries and runs registrations before app startup. Modules can contribute ordered, permission-aware user edit panels and tenant settings sections, replace the user menu/topbar, add navigation icons, and register settings controls selected by a field's `control` hint. Existing defaults remain unchanged without registrations (#956, #957, #966).
- Portable module-local typed i18n keys and app-owned catalog augmentation. Standalone module scaffolds use translated keys; generation no longer modifies installed npm packages. Central exports and older custom namespace imports remain compatible through app-owned manifest registration (#958).
- `@simple-module-py/vite-plugin` now owns module asset aliases, hoisted bare-import resolution, dependency optimization and generated-i18n digest invalidation (#959, #1003). Host and app scaffolds use it; existing copied configs remain supported. See [migration instructions](docs/frontend/module-tooling-migration.md).

- Registries expose explicit public-route removal, code role-grant revocation, rate-rule and resource-type replacement, event unsubscription/durable rebinding, and shared Inertia prop replacement. Both app factories accept `customize(app)` after all module registration hooks and before outer middleware assembly. Code revocation leaves explicit DB grants intact; ordinary additions keep their existing behavior (#954).
- Modules can register custom `ScopeFilter` policies through `simple_module_db.register_scope`, sharing tenant/soft-delete coverage across ORM/Core reads, relationship and mapped secondary tables, and scoped writes. Policies support context variables/callables, independent bypass options, fail-closed handling and optional insert stamping. Built-in tenant and soft-delete semantics are unchanged (#968).
- Mail transport providers register named factories through `mail.contracts`, with built-in console/SMTP transports and provider-owned DB settings shared by web startup, settings reloads and durable worker resolution. The admin backend selector lists registered transports. **Behaviour change:** unknown transports fail outside development; explicit `install_mail_sender` overrides survive settings reloads (#962).
- Users exposes `register_oauth_provider` through `users.contracts`. App-scoped provider factories survive settings reloads; startup and reload derive OAuth clients and login buttons from the same registry. Custom buttons support translated labels and shared UI icons; built-in callback URLs and sign-in policies are unchanged (#964).
- Auth-provider modules declare the public `ModuleMeta.provides_auth` capability for selection and SM020/SM021 diagnostics. Users, Keycloak and OIDC use it. SM020 warns when a module object exposes the provider protocol shape without declaring it; provider objects created inside hooks cannot be detected statically (#960).
- `create_app` and `build_host_app` accept a prebuilt `DatabaseState` or a synchronous settings-to-state factory for custom engines and session routing. Supplied states and factory results remain caller-owned; lifespan cleanup only disposes the default engine (#967).

- Modules can declare an `AdminSurface` once for router prefix, admin menu defaults and page layout, without implying permissions. Existing explicit wiring remains supported. `PermissionCatalogue` string enums register through the base permission hook; scaffold variants use one catalogue and verified page literals instead of `PAGE_*` aliases (#988).
- Sharing subject providers with built-in user and tenant-role recipients, typed
  discovery and dialog selection, and single-query SQL membership checks (#963).

- **Behaviour change:** never-migrated installs accept one setup form that validates administrator credentials, applies migrations under the existing lock, and creates the first administrator (#987). A failed creation after migration returns to the administrator form; existing database upgrades and external identity providers retain their migration flow. Module setup actions can opt into this composition with a schema-free validator.

- Mail messages accept an optional validated `reply_to` mailbox, including display names and quoted commas, delivered as SMTP `Reply-To`, included in console/fallback logs, preserved by the durable outbox, and exposed by `captured_mail`. SMTP address headers use IDNA for internationalized domains. Previously queued payloads without the field remain valid (#1025).

- File storage supports module-owned file access policies through `simple_module_core.file_access`, with `ResourcePolicy` SQL filtering and a never-publishable option. Generic metadata, bytes, thumbnails, publication, deletion, list counts and browse facets honor the policy; untagged files keep their existing uploader/manage rules. **Behaviour change:** tagged files with missing policies, and already-public files whose policy forbids publishing, are hidden by generic routes. Apply migration `f999a1b2c3d4` on `file_storage@head` (#999).

- `await simple_module_db.principal_for(session, user_id, tenant_id)` builds a live resource principal without a request or FastAPI app. Workers read registered directory, membership and grants through the caller's session; pending writes flush under the original tenant before lookup changes context. Requests share pure principal composition while retaining their existing membership, direct-grant and role-overlay caches (#1005).

- Modules can register catch-all views with `register_fallback_routes(router)`, mounted at `view_prefix` in dependency order after ordinary routes, host routers and static/SPA mounts. `create_app(..., routers=...)` and `build_host_app(..., routers=...)` keep host routes ahead of fallbacks (#1022).
- Mail messages support validated file attachments with a 10 MiB combined size cap, SMTP MIME delivery, metadata-only console/fallback logging, durable base64 JSON round-trips, and attachment inspection through `captured_mail`; existing queued messages without attachments remain valid (#1006).
- Path-filtered production Docker image smoke checks build and boot the root image, then require HTTP 200 from health and a frontend asset found in the rendered page. Failures block `pr-checks` (#1009).
- Sharing ships a reusable `ShareDialog` and `useShares` hook, with a policy-authorized, tenant-filtered and rate-limited user picker (#990).

### Changed

- Migrate the remaining module permissions to `PermissionCatalogue`, preserving keys, registry metadata, role mappings and deprecated imported constants; no behaviour change (#1037).

- **Behaviour change:** background_tasks derives its default Redis invalidation channel from a race-safe, database-stored `host.installation_id`, shared by web and Celery bootstraps and independent of secret rotation. No new migration or channel env configuration is needed. Explicit channels retain env → DB precedence. Before migrations, default broadcasting waits for setup. A deprecated two-way legacy global channel bridge preserves rolling upgrades until removal in **0.1.0**; global traffic can still cross installations during this transition (#986).

- **Behaviour change:** one root secret signs sessions and derives purpose-separated Users password-reset and email-verification keys with HKDF-SHA256 (#969). No secret env variable is required: an unset root is generated and stored, an explicit `SM_SECRET_KEY` wins and is never copied to the DB, and Docker no longer replaces a stored root at each start. Scaffolds generate only the root. Explicit non-placeholder `SM_USERS_RESET_PASSWORD_TOKEN_SECRET` / `SM_USERS_VERIFICATION_TOKEN_SECRET` overrides keep existing links valid with a deprecation warning until removal in 0.0.50. Without those overrides, outstanding reset/verification links signed with earlier ephemeral or placeholder keys stop working at upgrade; request new links. Old DB users token-secret settings are ignored. Rotating the root invalidates derived links as well as sessions. External identity-provider, SMTP, S3 and Sentry credentials remain separate.
- **Behaviour change:** `uv run smpy update` updates framework/module pins from PyPI and git, syncs Python and npm lockfiles, then runs `smpy gen`. `smpy package-update` is a deprecated forwarding alias, removed in 0.0.50. In-app `smpy create-module` now wires and installs the workspace member and generates frontend files; its remaining step uses `smpy migrations new <module> -m "init"`, which selects the module's head or creates its first labelled root, followed by `make migrate` and a dev restart. Scaffolded Make aliases use the documented `uv run smpy` surface; existing Python module entry points remain available (#984).

- **Behaviour change:** `smpy openapi gen-types` generates the `api` client alongside types in `pages/api.generated.ts`; import it directly instead of writing a plain `pages/api.ts` wrapper. Custom wrappers are preserved. API token pages now rely on automatic shared CSRF handling. Authenticated partial reloads always include the current `csrfToken`, so rotated tokens reach the client even with `only`/`except` (#982).
- **Behaviour change:** `smpy gen` incrementally prepares pages, i18n keys, module JS dependencies and local API types for install/dev/build and module verify; unchanged runs leave files untouched. Individual generators and unconditional CI freshness checks remain. `smpy dev` generates first, selects a free Vite port and shares its URL with the API, with `--port` / `--vite-port` overrides and cleanup of only its own process groups on exit. Supervised Vite development uses Python’s resolved environment; standalone Vite launches and builds still load mode-specific dotenv files and `VITE_*` variables. `SM_VITE_PORT` remains a deprecated fallback when `SM_VITE_DEV_URL` is absent (removal in 0.0.49). Shared i18n keys and dependency installation cover all installed modules regardless of the runtime allowlist. Shutdown registers spawned children before acting on signals and stops owned process trees on Windows as well as POSIX. `make kill` prints supervisor stop guidance instead of killing processes by name or port. i18n output stays at the current package location pending its export/type integration redesign (#977, #983).

- **Behaviour change:** the test plugin ignores the invoking project's dotenv files before collection, while exported variables and temporary configuration-test files remain usable. The shared settings fixture pins Vite to `http://localhost:5050`. Tests default to importlib mode so basenames may repeat; list support directories in pytest's `pythonpath` when needed. Apps can enforce module layout with `simple_module_test.assert_module_layout` instead of copying the host test. `make test-py-pg` and CI use `SM_TEST_DATABASE_URL`; `SM_TEST_PG_URL` remains a deprecated Makefile fallback for one release, with a warning, and will be removed in 0.0.49 (#985).
- **Behaviour change:** modules need no frontend config files by default (#979). `gen-pages` writes host-owned TypeScript defaults and `smpy host typecheck` checks module sources while honouring authored tsconfigs. New module scaffolds use `smpy module verify` for frontend CI. Declare only extra JS dependencies in an optional package.json; manifests inside the Python package ship automatically. Existing root manifests and npm-name overrides remain supported. Frontend builds check only installed modules, while CI retains exhaustive workspace coverage; namespaced packages and their project-root overrides work too. Standalone static builds resolve Vite from the borrowed host, and Windows source links use native junction creation.

- Host scaffolds delegate boot to `simple_module_hosting.host.build_host_app` and Alembic execution to `simple_module_hosting.migrations_env.run_migrations` (#978). Existing copied files remain supported. To adopt, replace your main.py boot code with `from simple_module_hosting.host import build_host_app; app = build_host_app(__file__, routers=("routes:router",))` and your env.py with `from alembic import context; from simple_module_hosting.migrations_env import run_migrations; run_migrations(context)` (one statement per line). Keep custom mounts after the factory call and read settings from `app.state.sm.settings`; use dotted router paths for packaged hosts and `project_root=` for custom layouts. The factory loads dotenv before settings imports and preserves env → DB → default precedence; restart-required fields and host-owned revision files are unchanged.
- **Behaviour change:** modules discover conventional `web.endpoints.api` / `views` routers and package-root locales without overrides, including namespaced packages (the lowercase last package component is the locale namespace). During discovery, omitted versions come from the entry point's owning distribution; ad-hoc instances keep `1.0.0`, and explicit versions and hooks win. Route and view prefixes keep their empty-string defaults, and built-ins and scaffolds retain their explicit prefixes, preserving all existing URLs, render identities and i18n namespaces (#980).
- **Behaviour change:** blank `users.base_url` and `tenants.public_base_url` inherit `host.public_base_url` for account and invitation links; explicit module origins still win. Users now defaults to blank rather than localhost. Clear an old stored localhost value to inherit the host. Neither emailed nor copied account links derive an origin from the request Host; with no configured origin copied/invitation links remain relative and emails are skipped with an ERROR log naming `host.public_base_url` / `SM_PUBLIC_BASE_URL`. Public password-reset and verification responses remain identical for existing and unknown accounts (#971).
- **Behaviour change:** remove unused `keycloak.admin_role`, `background_tasks.max_retries` and DB users bootstrap fields. Use role mapping, task-owned retry policy and `SM_USERS_BOOTSTRAP_*` env/dotenv provisioning respectively. Legacy stored keys are ignored quietly. Remove the Permissions `RequiresPermission` alias and SiteLock `safe_next` export; import from hosting permissions and core redirect safety respectively (#974, #989).
- **Behaviour change:** use `host.session_cookie_secure` for both session and users auth cookies (restart required) and `host.login_redirect_url` for Users, Keycloak and OIDC. Move stored module cookie/redirect overrides to those host fields; old module values are ignored. Every provider applies the default destination fallback when Dashboard is absent. Configured login destinations must be safe same-site paths; invalid stored values are ignored with a WARNING (#975).
- **Behaviour change:** body-size, public/authenticated rate limits and all six host CORS fields now apply on committed settings reload through an immutable request policy snapshot, without restarting. Module rules and env → DB → default precedence are preserved. Persist custom boot-only `Settings` guard overrides in the host DB settings or environment so they survive hydration (#976).

### Deprecated

- The `_is_auth_provider` module class marker remains a fallback until 0.1.0, with a warning once per legacy class; declare `ModuleMeta(provides_auth=True)` instead (#960).

- API tokens' `PERM_USE`/`PERM_MANAGE` constants remain aliases until removal in 0.0.50; use `api_tokens.core.constants.Permissions` (#988).

### Removed

- **Breaking** / **Behaviour change** (#989): removed the deprecated settings root imports: `settings.registration` and `settings.module_registry` → `simple_module_core.module_settings`; `settings.hydrate` → `simple_module_core.settings_hydrate` (its `hydrate_settings_sync` → `simple_module_db.stored_settings`); `settings.constants` → `settings.core.constants`; `settings.store` → `settings.module_settings.store`; `settings._secrets` → `settings.core._secrets`.
- **Breaking** (#989): removed `auth.web.deps.require_permission` and `permissions.web.deps.RequiresPermission` → `Depends(simple_module_hosting.permissions.RequiresPermission(...))`. Multiple keys retain **any-of** semantics; use separate dependencies to require every key. Removed `permissions.web.deps.invalidate_grants_on_commit` → `PermissionService.set_user_permissions`, which already invalidates on commit.
- **Breaking** (#989): removed `AuthProvider.get_public_paths` support and `simple_module_core.public_routes.legacy_provider_public_paths` → `ModuleBase.register_public_routes` with method-aware registry rules. Auth and maintenance no longer consult provider public paths.
- **Breaking** (#989): removed `register_event_handlers(self, bus)` dispatch and the `app=None` default → `register_event_handlers(self, bus, app)` with an explicit argument on every call. Workers still pass `app=None` deliberately; durable subscriptions must be registered before returning for a missing app. The private hosting `dispatch_event_handlers` bridge is gone; call the hook directly.
- **Breaking** (#989): removed `simple_module_inertia.props.lazy` and the package-root `simple_module_inertia.lazy` export → `optional()`. Removed `ResourceType.shareable_actions` → `ResourceType.share_roles` (for example, `{"edit": (ACTION_VIEW, ACTION_EDIT)}`), and `site_lock.web.page.safe_next` → `simple_module_core.redirect_safety.safe_next`.
- **Breaking** / **Behaviour change** (#989): removed `host.routes_legacy` and its seven redirect prefixes: `/users/admin` → `/admin/users`, `/settings` → `/admin/settings`, `/audit_log` → `/admin/audit-log`, `/feature_flags` → `/admin/feature-flags`, `/branding` → `/admin/branding`, `/permissions` → `/admin/permissions`, `/dashboard/doctor` → `/admin/doctor`. Old bookmarks now return **404**; update saved links. API URLs are unchanged.
- Removed only the deprecation of `ModuleMeta.requires_framework=None`: `None` permanently means **no version constraint**. The live hosting registration and core public-routes, versioning and resources modules remain. The Makefile's 0.0.49 `SM_TEST_PG_URL` fallback and `SM_VITE_PORT` support are unchanged.

### Fixed

- Middleware replacements merge constructor arguments by parameter, so positional overrides of inherited keywords and keyword overrides of inherited positional arguments build without duplicate values and retain unspecified options (#955).

- Frontend extension registrations from wheel-installed and out-of-tree modules resolve host npm dependencies during typechecking and builds; extension sources remain checked by module TypeScript projects (#956).
- CLI-only installs can scaffold modules without hosting installed. Module-local i18n resources compose with app catalogs and shared namespaces without TypeScript interface conflicts. **Behaviour change:** only the app aggregate augments central compatibility keys; standalone modules use their local keys (#958).

- **Behaviour change:** Permissions works with Users, OIDC and Keycloak through a provider-neutral role directory. External role mappings and direct user grants have their own admin entry point; cached claim roles remain explicitly unknown. Users is now only an optional ordering dependency of Permissions (#953).

- Failed mail transport reloads block delivery until construction succeeds, with retries on settings refreshes even when values are unchanged. Admin settings saves check choices after field normalization, preserving inputs such as `cookie_samesite="Strict"` (#962).
- OAuth factory failures disable only the failing provider, so settings reloads still remove disabled providers and refresh login buttons. Custom login labels fall back to the provider display name when their translation is missing (#964).

- **Behaviour change:** module allowlists accept explicit `ep:<entry_point_name>` selectors. Lists containing only explicit selectors skip disabled plugins before import and construction; unqualified items retain metadata-name matching, including name collisions and mixed lists. Unknown explicit selectors fail strict discovery and warn in development. Duplicate selected `meta.name` values fail strict discovery with both distributions in the error; development warns with SM008 and keeps the first entry sorted by distribution name, entry-point name and target. Direct topological sorting also checks duplicates (#961).
- **Behaviour change:** database provider detection rejects unsupported dialects with a credential-safe error naming the dialect, rather than treating every non-PostgreSQL URL as SQLite. Malformed URLs also raise credential-free errors without exposing parser exception chains. Worker engines and Alembic validate supported providers too (#967).

- SM019 includes admin-only routes declared through `AdminSurface` or the legacy admin hook, while permission catalogues still make modules discoverable. Admin layout defaults also match URL-encoded Unicode and spaces in surface prefixes (#988).
- Sharing tenant-role recipient searches match display labels in the request locale as well as role IDs (#963).

- The combined first-run setup card shows the administrator title and description, with a translated note that the database is set up first (#987).

- Development diagnostics abandon output on backpressure or errors. A closed/unwritable capture stream truncates the report and triggers one guarded log attempt (documented best-effort behaviour). Serving-lifespan output runs on a daemon thread with a two-second wait limit, so the event loop and the boot keep going even if stderr blocks; file-stream shutdown isolation is covered by #1031 below. Identical boot findings are attempted once per process with severity/code counts; nonfatal boot findings print only when the app enters its serving lifespan, avoiding generation/reloader-supervisor duplicates. Doctor continues to report every finding to the current stderr on each invocation, including CliRunner capture and repeated calls after app startup (#1024).
- Boot diagnostic reports encode once with the stream encoding and write directly to a duplicated stderr descriptor, so a full blocking pipe cannot hold the interpreter's stderr lock at exit. Pipe records fit within `PIPE_BUF` (512 bytes where undefined), truncating oversized lines at a character boundary and retaining encoded newlines and a single BOM, so concurrent stderr writes cannot split a report's Unicode characters. Files and terminals retain the complete report, advancing past successful short writes. The duplicate is explicitly closed after output or failure, including on Windows consoles. The descriptor's blocking flags remain unchanged; failed isolated writes are abandoned without retrying or logging through the shared stderr. Capture streams and doctor output retain their existing behaviour (#1031).
- Keep installation identity out of generic settings reads, edits and bulk output; disabled background-task broadcasting skips identity provisioning, and new bridge messages are deduplicated before remote handlers run (#986).

- Mail messages reject IDN domains that cannot be encoded in `to` or `reply_to` at construction and durable deserialization, instead of consuming delivery retries (#1025).

- **Security:** ordinary public-subdomain nonmembers receive anonymous resource visibility, including after membership removal; an authenticated account can no longer read its private owned resources in that tenant. This also closes the membership-check gap present on `main`. Platform admins holding the uncapped wildcard retain resource-policy bypass access without membership in an active tenant, on both HTTP and `principal_for`; suspended or missing tenants remain denied. Service credentials retain their separately validated tenant access. Fixed single-tenant request grant sources receive the effective tenant, matching worker principal lookups (#1005).

- ID-only Keycloak/OIDC principal lookups use known membership and grant sources, without guessing token-only roles or claims. HTTP authentication and membership freshness retain their existing cache invalidation/TTL semantics: losing membership preserves account authentication and tenant switching; unauthorized tenant operations return 403 (#1005).
- **Behaviour change:** fallback routes stay behind host routers and mounts added after the builder returns, finalized at startup and before first dispatch for clients without lifespan. Concurrent finalizations preserve ordinary routes. Bare mount URLs keep their GET/HEAD trailing-slash redirects, query strings and deployment root without overriding ordinary routes' method rejection; fallback-only modules retain discovery order for default login destinations (#1022).
- Mail attachment deserialization checks the combined base64 size before decoding and decodes each file once; structured `message/*` and `multipart/*` MIME types are rejected. Outbox list queries and API/Inertia responses omit payloads and attachment content (#1006).

- Limit the `smpy update` PyPI cohort to distributions published with the framework; independently released packages such as `simple_module_images` update individually and cannot block framework updates (#984).
- Named `smpy update` requests keep sibling framework PyPI pins together and refuse partial updates before writes. npm updates respect the host's effective core source, including local overrides of root git sources. First module migration roots explicitly select a configured revision directory when Alembic scans multiple locations (#984).
- Allow Vite-served fonts and images in the development CSP (#997). Scaffold Vite configs ignore cache-only `node_modules` directories when finding the package-manager install root (#998). Development Vite configs include generated i18n contents in Vite's optimizer cache key so changed files invalidate stale bundles even after a failed start, and watch them to restart a running server with fresh pre-bundled i18n (#1003).
- Preserve whitespace stripping for legacy Users token keys, and adopt a persisted root after first-run setup migrations so derived reset and verification links survive restarts and agree across workers (#969).
- Treat blank environment roots as unset, reject blank resolved production roots, and make session signing follow the adopted setup root so post-setup cookies work across workers (#969).

- Sharing candidate searches accept complete emails up to 320 characters and query large tenant member lists in bounded chunks, preserving email order and the final result limit (#990, #991).
- Sharing candidates mask emails and email-derived labels, restrict directory discovery to the active tenant or `sharing.directory_search`, enforce minute/day budgets, and filter eligibility before limiting results. Pending grants survive dialog reopening; bundled dialogs prevent dismissal during mutations. Correct translated search guidance and recipient labels (#990, #991).

- **Behaviour change:** sharing grants reject inactive users and unsupported `subject_type` values with 422; omitted `subject_type` still defaults to `user` (#991).

- Correct scaffold command documentation for flat and workspace layouts, generated frontend files, Doctor checks, and worker queue selection and settings precedence (#992).
- Make the clean-target repo-detection test independent of repository markers above its temporary directory, including `/tmp/.git`; production detection behavior is unchanged (#1001).
- Generated frontend manifests and module TypeScript projects are replaced atomically and only when their content changes, so concurrent readers never see a truncated file (#979).
- Production Docker images serve frontend assets again: derive the host project root from the entry file even without Git or env markers, and mount flat scaffolds' `static/` directory (regression since #978, introduced by #1002).
- **Behaviour change:** generated app, worker and beat Redis connections use only `SM_REDIS_URL`; per-field Celery variables remain overrides for non-Redis transports. The production localhost guard also rejects IPv6 loopback (#970).
- **Behaviour change:** module scaffolds omit empty settings and services plumbing unless `--with-settings` is passed (`make new-module name=orders ARGS=--with-settings`). Remove unused Sharing settings, retain the Settings module configuration used by its registry and tests, and correct DB-backed settings and Inertia page release instructions (#981).
- Host factory boot preserves explicit absolute `SM_PROJECT_ROOT` values while resolving relative overrides before changing directory (#978).
- `make dev` generates i18n keys before starting Vite and the API in both scaffold layouts and the framework repo. `smpy add` installs declared JS dependencies and regenerates keys when the i18n package is present. After a failed install step, `smpy add` and `smpy update` print how to finish the install (#946).
- `smpy doctor` and `make doctor` print a success line with the number of modules checked when there are no findings (#947).
- `smpy openapi export` and `gen-types` use defaults quietly when the host settings table is empty and explain whether a fallback was caused by a missing table or an unreachable database (#948).
- `smpy docker add-worker --modules` accepts top-level Python package names such as `geo` and writes `SM_BG_TASKS_INCLUDE_MODULES`. The command replaces simple worker environment entries and rejects unsupported overrides before writing files. For existing workers, rename `SM_BG_TASKS_WORKER_INCLUDE_MODULES` in the Compose file, replace task paths such as `geo.tasks` with package names, and recreate the worker (#972).
- Boot, Doctor, the setup wizard, and the CLI share Alembic config discovery for flat and workspace hosts. An unavailable history prevents boot outside development. **Behaviour change:** this includes `SM_ENVIRONMENT=testing`, so an app test that points `SM_PROJECT_ROOT` at an empty directory must also provide the Alembic config. The wizard applies migrations only after verifying first-run eligibility (#949).
- Data compatibility findings can give module-specific remediation. `smpy migrations prepare` discovers installed upgrade recipes, validates the generated source, and writes beside the selected head in a scanned revision directory (#950).
- Document the public APIs for registering DB-backed module settings and custom file storage backends (#951).
- **Behaviour change:** `PublicLayout` uses registered navbar items on desktop and mobile. Mobile item activation restores toggle focus when needed; internal GET entries show the active page. The demo host opts into the framework links. The UI package exports `useDrawerA11y` (#952).
- Refresh the environment reference with generated session keys, JSON module allow-lists and the supported host and module variables. Add settings and direct environment-read coverage checks (#973).

## [0.0.47] — 2026-11-16

### Changed

- Docs: the repository's agent guide is now `AGENTS.md`, read by Codex, Cursor and other agents; `CLAUDE.md` imports it and keeps only the Claude Code rules. Both, and the README, were corrected against the code (lint and CI checks, the `/setup` first run, `make migration LABEL=…`, DB-backed settings and the generated `SM_SECRET_KEY`, which modules need `users` under Keycloak, signup as a setting). The README gains a demo GIF, recorded with `scripts/record_readme_demo.py`, and a table of the bundled modules. `make ci-doc-paths` also checks `AGENTS.md`.

### Fixed

- `smpy new` apps keep `simple_module_cli` in the workspace root's `dev` group, so a plain `uv sync` no longer uninstalls it and `uv run smpy` no longer falls through to an older global `smpy`. Inside a project, `smpy` now warns when the project pins the framework to another version than its own (except `new`, `update` and `package-update`), and `smpy doctor` run by a CLI outside the project's venv says so instead of "run it inside a project". Existing apps: add `"simple_module_cli==<version>"` to `[dependency-groups] dev` in the root `pyproject.toml` (#929).
- `make dev` reloads when a `locales/*.json` catalog changes: the app template's `dev-api` (and this repository's) pass `--reload-include '*locales/*.json'`, since uvicorn watches only `*.py`. Existing apps: add that flag to the `uvicorn` line of `dev-api` (#930).
- `smpy add` ends with "If `make dev` is running, restart it" (the module 404s until a restart), and suggests `make migration msg="add <name>"` like `create-module`. `create-module`'s next steps and the landing page say `uv run smpy` (#931).
- `smpy new` retries its `uv sync` once with `--refresh` when it fails, so a uv index cache from before a release no longer breaks the first app made with it; if the retry fails too, the next steps say it was already retried and to wait for PyPI before `make install` (#932).
- **Behaviour change:** `make_process_revision_directives` ignores SQLAlchemy's and Alembic's SQLite warnings about the expression indexes the models declare (the hook re-emits them for new tables and names any the database lacks), and SM026 plus the boot-time note now report only expression indexes the SQLite database does not have by name. A migrated fresh app prints neither (#933).

## [0.0.46] — 2026-11-13

### Changed

- The development type checker and scaffolded apps now use ty 0.0.100. Their configuration uses its renamed attribute rules while preserving the existing SQLModel suppressions; generated apps pin the tested 0.0.100 series (#894).

### Added

- `users`: `oauth_microsoft_discovery_url` points Microsoft sign-in at a local IdP through its discovery document, honoured only when `SM_ENVIRONMENT` is explicitly development or testing (unset does not count; anywhere else it is ignored and `users.oauth.microsoft_discovery_ignored` is logged). `docs/examples/keycloak-entra-realm.json` is a Keycloak realm with Entra-shaped claims (`tid`, `oid`, `upn`) for clicking through the flow before an Entra app exists. `simple_module_test` gains `OidcTestIssuer` and the `oidc_test_issuer` fixture (RSA key, JWKS, discovery document, `sign(claims)`) for testing an OpenID Connect sign-in without an IdP (#879).
- `users`: OAuth sign-ins store the IdP profile on the link: `users_oauth_account` gains `subject`, `username`, `display_name`, `extra` (Microsoft `oid`/`tid`) and `last_sign_in_at` (migration `e480d7dd348f`, users trunk), refreshed on every sign-in and listed under "Linked sign-ins" on the admin Edit user page. A new account takes `full_name` from the IdP's display name; `oauth_sync_profile` (off by default) updates it on later sign-ins. Google sign-in now also requests the People API `names` field for the display name. `OAuthProvider.get_identity` returns an `OAuthIdentity` instead of a tuple (#877).
- `users`: `oauth_trusted_email_domains` (e.g. `{"microsoft": ["iiasa.ac.at"]}`) makes addresses on listed domains count as verified for that provider, exact domain only. Allowed for `microsoft` (a member of a pinned tenant GUID; `upn`/`preferred_username`, or the `email` claim only with `xms_edov`; a token whose `upn` or `preferred_username` carries `#EXT#` is a guest and never trusted) and `oidc` (never over an explicit `email_verified: false`); Google and GitHub are refused because anyone can add an unverified address on any domain there (#878).
- `users`: `oauth_signup_providers` and `oauth_signup_default_role` provision accounts through SSO while local signup stays closed. A first sign-in through a listed provider creates the account when the provider proved the email, whatever `allow_signup` says; the account gets `oauth_signup_default_role`, or no role when it is blank (the default), even with signup open (not the self-signup `user` role), and `admin` is refused. A listed provider without email proof is refused even with signup open. Local registration and its links still follow `allow_signup`, and unlisted providers keep the old rule. The OAuth provider fields moved to `users.core.oauth_settings.OAuthSettings`, which `UsersSettings` inherits (#874).
- `users`: `oauth_microsoft_trust_tenant_upn` (off by default) lets a site that pins `oauth_microsoft_tenant` to one tenant GUID sign in pre-approved staff with Microsoft while self-signup stays closed. A member account's `userPrincipalName` then counts as a verified email, so the first Microsoft sign-in links to an invited or verified local account with that address instead of failing with `OAUTH_USER_ALREADY_EXISTS`. Guest UPNs (`#EXT#`) and empty identities stay unverified, the `mail` attribute is never used, and with `common`, `organizations`, `consumers` or a domain-name tenant the setting has no effect and logs `users.oauth.microsoft_trust_ignored`. Turning it on trusts the tenant's admins, who can set a member's UPN to any address in the tenant's domains (#873).

### Changed

- `users`: Microsoft sign-in is OpenID Connect. It runs authorization-code + PKCE (S256) + nonce on the tenant's v2.0 endpoints and takes the identity from the validated ID token (RS256 against Entra's JWKS, exact issuer, `aud`/`azp`, `exp`/`iat`, nonce) instead of Graph `/me`. A tenant GUID also requires the token's `tid` to match, `organizations` refuses personal accounts and `consumers` accepts only them. The linked account id keeps the value Graph returned, so existing links keep matching; the email is the optional `upn` claim when present, else `preferred_username` (the UPN for members; add the `upn` optional claim if email is an alternate login ID). The trusted-tenant policy (#873) now also treats an `idp` claim naming another issuer as a guest, besides `#EXT#`. The OAuth callback passes the whole token response to `OAuthProvider.get_identity(token, login)` and keeps a per-login PKCE verifier and nonce in the session for providers that use them. **Behaviour change:** the Entra app registration needs the `openid`, `profile` and `email` delegated permissions (usually present by default); Graph `User.Read` is no longer requested. Code that calls `OAuthProvider.get_identity` with an access-token string must pass the token response dict (#876).

### Fixed

- `/admin` works in every app. The admin overview that the sidebar's "Administration" link and the AdminLayout badge open lived only in this repository's host, so an app made by `smpy new` answered 404 there. It now ships with `simple_module_hosting` (`simple_module_hosting.admin_overview`), mounted by `create_app` and registered by `gen-pages` as the `Admin/Overview` page, exactly like the `/setup` wizard; admission is unchanged (an admin, or anyone with an admin sidebar entry). Its strings moved from the `host` namespace to `hosting.admin.*`. An existing app needs nothing beyond upgrading and running `smpy gen-pages` (a dev boot does it); a host that copied this repository's `/admin` route and `pages/Admin.tsx` can delete both, since `create_app`'s route is matched first. `simple_module_hosting.assets.framework_assets()` now returns a list, and `gen-pages` refuses a module whose `ModuleMeta.name` is `Admin` or `Setup`, which would have hidden that module's pages (#914).
- The quickstart matches what a new app does: an anonymous `curl /api/orders` answers 401 (the scaffold guards the API with `orders.*` permissions), the single-file test example names `tests/web/crud/test_orders_crud.py`, and `smpy users create-admin` is shown without `--password`, so it prompts instead of putting a weak password in shell history (#919).
- A `smpy new` app stays installed under plain uv commands. The workspace root now depends on the host (`<app>-host`, a `{ workspace = true }` source), so `uv sync` at the root installs the app instead of uninstalling it. `smpy add … --path host` inside an app, where the host is a workspace member, syncs the whole workspace from the root (`uv sync --all-packages`, as `make install` does) instead of syncing `host/` alone, which removed the root's dev tools and other modules. `smpy create-module` inside an app prints the app's steps (`smpy add`, `make install`, `make migration`, `make migrate`, `make test`, restart `make dev`) instead of `uv sync --extra dev` in the module, which uninstalled the rest of the app; `--no-install` prints `make install`. An existing app can add `dependencies = ["<app>-host"]` and `[tool.uv.sources] <app>-host = { workspace = true }` to its root `pyproject.toml` (#916).
- A module installed while `make dev` runs is reported as such. The reload keeps the import path the server started with, so its package cannot be imported until a restart; discovery used to log `No module named '<x>.module'` with a traceback, as if the module were broken. It now logs that the entry point is installed but its package cannot be imported in this process, and to restart `make dev` (`strict` discovery still refuses it). A missing third-party import inside a module is still reported with its traceback (#915).
- The SQLite expression-index warning is no longer printed on every migration. The revision hook now re-emits the indexes of new tables first and then names only expression indexes that the database does not have and the revision does not create (SQLite records index names even though it cannot reflect their definitions), so a fresh app's initial schema (which creates `ix_users_user_email_lower`) and an unrelated revision print nothing, while an expression index added to an existing table is still reported. The warning, `SM026` and the `migrate` note point to `make migrations-roundtrip-pg` only where the Makefile has it; elsewhere they say to run `make migrate` and `alembic check` against a PostgreSQL `SM_DATABASE_URL` and link the docs. `smpy new` shows the output of `uv sync`, `npm install` and alembic only when a step fails, stops after a failed initial migration, and prints "Next steps" once, at the end, listing the steps still to run (#917).
- The `Browse`, `Create` and `Edit` pages `smpy create-module` (and `smpy new`'s sample `hello` module) generates now read their text from the module's `locales/en.json` through `t(keys.<module>.…)`, like the bundled modules, so editing the catalog or adding `de.json` takes effect; delete errors use `useApiErrorToast`. The host's `gen-i18n` adds the module to `keys` (`make install` and every dev boot run it); `make build` now runs `gen-pages` and `gen-i18n` first, and the app Dockerfiles run `gen-i18n` before `npm run build`, because a bundle built without the app's keys crashes those pages at runtime. An existing app should add the same `gen-i18n` step to its Dockerfile before switching its pages. A `--standalone` module repo keeps literal English pages, since it has no host to generate keys (#918).

### Removed

- **Behaviour change:** the module-layout compatibility aliases that were due in 0.0.46 are gone, so the old import paths now raise `ModuleNotFoundError`; import from the area paths each module's layout entry under [0.0.45] and earlier lists. Removed: `api_tokens.constants`, `api_tokens.resolver`, `api_tokens.service`, `api_tokens.tokens`; `auth.constants`, `auth.deps`, `auth.middleware`, `auth.state`; `background_tasks.celery_app`, `background_tasks.config_guards`, `background_tasks.outbox_transport`, `background_tasks.outbox_worker`, `background_tasks.runner`, `background_tasks.settings`, `background_tasks.sync_db`, `background_tasks.task_routing`, `background_tasks.tenant_context`, `background_tasks.worker_settings`; `branding.constants`, `branding.endpoints.assets`, `branding.images`, `branding.services`, `branding.settings`, `branding.tenant_branding`; `feature_flags.constants`; `file_storage.deps`, `file_storage.downloads`, `file_storage.scope`, `file_storage.service`, `file_storage.settings`, `file_storage.tenant_deletion`, `file_storage.upload_support`; `keycloak.constants`, `keycloak.jwks`, `keycloak.provider`, `keycloak.settings`, `keycloak.tokens`; `mail.constants`, `mail.settings`; `oidc.jwks`, `oidc.provider`, `oidc.settings`; `permissions.deps`, `permissions.group_labels`; `settings.deps`, `settings.endpoints.module_api`, `settings.reload`, `settings.service`, `settings.tenant_scope`, `settings.tenant_view`; `sharing.constants`, `sharing.endpoints.api`, `sharing.policy`; `site_lock.settings`; `tenants.constants`, `tenants.deps`, `tenants.errors`, `tenants.host_resolver`, `tenants.resolver`, `tenants.service`; `users.bootstrap`, `users.constants`, `users.deps`, `users.directory`, `users.middleware`, `users.settings`, `users.state`. The release's deprecation expiry gate refused to build 0.0.46 while they remained.

## [0.0.45] — 2026-11-11

### Fixed

- Apps scaffolded with `smpy new` now keep a separate i18n catalog per tab, as this repo's host has done since #788: every Inertia visit sends `X-SM-I18n`. The logic moved from `host/client_app/i18n.ts` into `@simple-module-py/i18n/inertia` (`bootI18nFromInitialPage`, `subscribeI18nToNavigation(router)`), and the scaffold's `client_app/app.tsx` uses it. An existing app can replace its `router.on('success')` catalog handler with those two calls; without the header the server still falls back to the per-session markers (#871).
- `host/alembic.ini`, both this repo's and the one `smpy new` scaffolds, sets `path_separator = os`. Alembic then splits `prepend_sys_path` and `version_locations` on the OS path separator. Without the setting, an app that adds either option gets a `DeprecationWarning` on every migration command, and a checkout path with a space is split in two. An existing app on Alembic 1.16 or newer can add the same line under `[alembic]` (#872).
- The `simple-module-creating` and `simple-module-conventions` skills, which ship inside `simple_module_cli`, linked the module layout standard as `../../docs/module-layout.md`. That path does not exist in an installed CLI. They now link https://docs.py.simplemodule.dev/module-layout, and a test fails if a shipped skill links a file outside `skills/`. `docs/module-layout.md` gains a "Downstream modules" section on copying this repo's root-layout test (`ALLOWED_ROOT`, `DOMAIN_AREAS`) into an app or a standalone module repo (#875).
- `smpy new` warns when the CLI running it is older than the latest `simple_module_cli` on PyPI. A new app pins the framework to the CLI's own version, and `uvx --from simple_module_cli` quietly reuses a copy installed with `uv tool install`, so an old tool used to scaffold an outdated app without saying so. The warning names both fixes: `uv tool upgrade simple_module_cli`, or `uvx --from simple_module_cli@latest`. The check is best effort, with a 3-second timeout; offline or on any PyPI error it is skipped, and it never blocks the scaffold. A CLI that is itself a pre-release, dev or local build is never warned. The README, the CLI and hosting READMEs and the landing page's copy command now use `uvx --from simple_module_cli@latest`, and the installation and quickstart guides, the docs home and the make-commands reference say how to upgrade an installed CLI, with `pipx upgrade` as the alternative (#899).
- The first-module guidance now agrees with itself. The guides (`docs/index.md`, quickstart, installation, Your first module) wire a new module with `smpy add ../modules/orders --path host`, the command `smpy create-module` prints, which adds it to `host/pyproject.toml` as a workspace source. They used to say `uv add ./modules/orders`, which in a `smpy new` workspace edits the root `pyproject.toml` instead. A flat app uses `smpy add ./modules/orders`. The landing page `smpy new` generates drops the `create-admin` step (the `/setup` wizard already creates the first administrator), lists the wiring and migration steps after `create-module`, and its "Read the docs" button opens the first-module guide on docs.py.simplemodule.dev instead of the GitHub repo. The first-module guide and the `simple-module-conventions` skill note that SQLModel's `Field(regex=...)` is accepted but not enforced on a DTO, and show a `field_validator` instead (#898).
- A fresh app's `make dev` no longer prints Vite errors or warnings, and `npm audit` reports nothing. The `simple_module_settings` wheel no longer ships `ui/components/validation-errors.test.ts`: that test made the host's Vite dependency scan fail with "Failed to run dependency scan … vitest". It now lives in `modules/settings/tests-js/`, and `make ci-build-packages` fails if any wheel contains a JS or TS `*.test.*` or `*.spec.*` file, a `test-dom.tsx` or a `page-tests/` directory. The scaffold's `client_app/vite.config.ts` loads under Vite 8's native config loader: it uses `import.meta.dirname` and `.ts` import extensions, and the template `tsconfig.json` sets `allowImportingTsExtensions`. It also uses `optimizeDeps.rolldownOptions` instead of the deprecated `esbuildOptions`. New apps' root `package.json` overrides `postcss-selector-parser` to `^6.1.5`, which is what `@tailwindcss/typography` pulls in, as this repo does. An existing app can copy `host/client_app/vite.config.ts` and `tsconfig.json` from a new app, and add the override (#900).
- The `Browse`, `Create` and `Edit` pages that `smpy create-module` (and `make new-module`) generates now render inside the app shell: each sets `<Page>.layout = [AuthenticatedLayout]`. Before, they had no sidebar, header or footer, so the module's sidebar entry led to a bare page with no way back. To fix a module generated earlier, add `import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';` and that assignment to each of its pages, or use `AdminLayout` for pages you moved under `/admin` and `ADMIN_SIDEBAR` (#897).
- A fresh `smpy new` app passes its own `make lint`. `host/alembic.ini` gains a `[post_write_hooks]` entry that runs the project's ruff (`check --select I --fix`, then `format`) on every new revision, so the initial-schema revision and each `make migration` output no longer fail `ruff format --check` and `ruff check` (this repo's `host/alembic.ini` has it too); a standalone `smpy create-host` project, which has no workspace root, gets a `dev` dependency group with `ruff` for the hook. `create-module` sorts the `module.py` constants import for any module name (it was unsorted for names that sort before `group`, such as `bookmarks`). The `# ty: ignore[invalid-assignment]` in `contracts/schemas.py` is generated only for a module inside this repo, where ty checks that rule, and new apps pin `ty>=0.0.90,<0.0.100`, since ty 0.0.100 renamed the `unresolved-attribute` rule the scaffold's config names. The hooks use Alembic's `module` runner, so `simple_module_db` and the host template now require `alembic>=1.16.3`. An existing app can copy the `[post_write_hooks]` block from a new app's `host/alembic.ini` (and raise its own `alembic` requirement to `>=1.16.3`), drop the unused ignore comments and pin ty the same way (#896).
- `make doctor` (and `smpy doctor`) now runs the migration checks it documents. It reads `alembic_version` and the table list from `SM_DATABASE_URL` and the heads from the project's `alembic.ini`: `SM010` is an error when the database lacks any head and a warning when it was never migrated or could not be read, and `SM011` reports a module table that a database at every head does not have. A development boot reports `SM011` too once its database is at head (or once the setup wizard has migrated it), and the Doctor screen keeps it on re-run. Doctor now resolves a relative SQLite `SM_DATABASE_URL` against the project root as the app does, so run from `host/` it reads the app's database for `SM033` too. Before, neither code was ever reported. **Behaviour change:** `make doctor` now exits 1 against a dev database that is behind head; run `make migrate` (#895).
- `background_tasks`: `SM_BG_TASKS_BROKER_URL` and `SM_BG_TASKS_RESULT_BACKEND` are reported as deprecated only when they hold a Redis URL (`redis`, `rediss`), the only values `SM_REDIS_URL` can replace. A production host that runs tasks in-process with `memory://` + `cache+memory://`, or uses an AMQP, SQS or `rpc://` transport, no longer logs a warning on every boot that it cannot act on, and the production localhost-broker error no longer calls those vars deprecated for non-Redis values (#868).
- `SecurityHeadersMiddleware` no longer overwrites a `Content-Security-Policy` that a response sets. The app policy is sent beside it as a second header and browsers enforce both, so a page can tighten the policy (for example `frame-ancestors 'none'` on a public page) but never relax it. Before, only a policy containing `sandbox` survived and any other was dropped silently. **Behaviour change:** a response that set a looser policy, relying on it being replaced, now has both policies enforced: remove that header, or make it a policy the page can live with alongside the app policy (#870).
- `alembic check` and SQLite autogenerate no longer report the `file_storage` browse index (`sa.desc(sa.column("created_at"))` instead of `sa.text("created_at DESC")`) or `users_access_token.expires_at` (now `AwareDateTime`) as changed, so the host's `alembic check` on SQLite is clean. `make ci-doctor` now runs `alembic check` against its throwaway SQLite database, and a module index written with `sa.text("col DESC")` is no longer reported as changed on SQLite (#869).
- `background_tasks`: the Redis invalidation listener now opens the connection a publish uses (one `PING` after every successful subscribe), so the first invalidation after boot or after a Redis outage no longer spends part of its 1 s budget connecting. Under load that connect was cancelled and the message was lost; other workers kept the stale value until its TTL (#880).

### Changed

- Faster tests: `simple_module_test` gives every in-memory SQLite engine made through `init_db` with the same dialect options one shared dialect and compiled-statement cache, so a statement compiled in one test is reused by the next instead of being recompiled for every fresh engine. The databases stay separate. The patch is process-wide; set `SM_TEST_SEPARATE_COMPILE_CACHES=1` to skip it. `make test-py` drops from about 250 s to 232 s on 8 workers (test bodies 566 s to 511 s of worker time).
- Faster test fixtures: `simple_module_test` builds the in-memory SQLite schema once per process and copies it into each test's database with SQLite's backup API, instead of running `create_all` for every `app` and `db_session` fixture. A database that already has tables is left alone. `make test-py` drops from 324 s to 256 s on 8 workers, and fixture setup time falls by about a third.
- `simple_module_hosting.migrations.script_directory` reuses the loaded Alembic revision map while the revision files are unchanged (any added, removed or edited file reloads it). Each app boot previously loaded every migration file twice. The background-tasks Celery app also caches its entry-point scan for installed task packages.

## [0.0.44] — 2026-11-06

### Fixed

- Load-test Inertia visits now send the initial page's asset version and cached i18n catalog marker, measuring real page responses instead of version conflicts and repeated catalog downloads. Invalid bootstrap pages stop the simulated user; 409 responses remain failures.

### Changed

- Hosting gates validate their path prefixes once at import via `simple_module_hosting.path_matching.validated_prefixes`; `matches_path` no longer re-checks the trailing slash on every request. Build prefix tuples with `validated_prefixes(...)`. Security headers moved to a private module (import path unchanged) and static headers are applied in one batch.
- Scaffold new modules with `core/` and `web/` areas and mirrored nested Python tests; existing modules migrate individually. See `docs/module-layout.md`.

### Security
- The users session-revocation cache no longer stores a `session_version` read that a revocation raced: a read in flight when "sign out everywhere", a password change or a logout landed could put the old counter back and re-admit the revoked sessions in that worker until the cache TTL expired. Fills now go through `simple_module_core.singleflight.fill` (epoch-checked), and concurrent misses for one account share a single read.
- **Behaviour change:** local browser auth mutations now refuse `Sec-Fetch-Site: cross-site`
  and require the session-bound CSRF token (no Origin/Referer equality check, so TLS proxies work), extending the shared token support (#504).
  Native API clients without browser headers retain their existing workflow.
- **Behaviour change:** local logout retires only the current browser session,
  using the existing account-cache invalidation channel (#318). Migration
  `e805a1b2c3d4` adds expiring session retirement records. Sessions issued before
  the upgrade remain compatible until expiry or next sign-in.
- **Audit hardening:** audit entries no longer record credential values.
  Redacted fields retain change indicators using `[redacted]`; credential
  primary-key identities are masked too. Migration `b8d4f2a6c901` redacts
  historical credential entries and, conservatively, all historical settings
  values. Downgrading does not restore these values. Operators should rotate
  credentials saved through the settings UI on earlier versions, and handle
  existing backups and audit exports according to their retention policies.
- Entity update/delete log events mask primary keys that are themselves
  credentials (session and refresh tokens), as the audit trail does.

### Removed
- `settings.constants.SENSITIVE_KEYS`; the set now lives in
  `simple_module_core.secret_fields.SENSITIVE_KEYS`.
- **Behaviour change (#687):** delegated permission edits are bounded by
  platform-level access. Global user and role permission writes require
  platform-level `permissions.manage`; tenant-role mappings do not contribute
  to delegation or target-access checks. API-token scope caps still apply;
  unscoped platform admins remain unrestricted.
- The release workflow passes dispatch inputs to its scripts through the
  environment instead of templating them into shell source, and runs
  read-only except for the publish jobs (OIDC) and `finalize` (push + GitHub
  Release).

### Added
- `SM034` diagnostic (WARNING, `make doctor` and dev boot) for a
  `subscribe_durable(...)` call without `name=`: the default name is the import
  path, so moving the handler strands undelivered outbox rows. `permissions` and
  `tenants` pin their user-cleanup handlers to their existing names (#847).
- Development responses carry a `Server-Timing` header with the request's app
  time, database time and SQL statement count (`app;dur=…, db;dur=…;desc="N
  queries"`), so an N+1 shows in the browser's network panel. Never sent
  outside development. `simple_module_db.query_stats` (`install_query_stats`,
  `track_queries`) exposes the same count to tests.
- `simple-module-page-perf` skill: `scripts/page_audit` signs in, finds every
  page from the menus and two levels of links, and reports server time, SQL
  statements, payload and prop sizes, deferred props, client-side navigation
  time, LCP, CLS, JS bytes, DOM size, console errors, phone-width overflow and
  basic UX checks against budgets. Install with
  `smpy skills add simple-module-page-perf`.
- `docs/frontend/performance.md`: how to build pages that are fast and feel
  fast (server, client, loading/empty/error states, layout shift, polling,
  prefetch) and how to pin a page's query count in a test.


- **Breaking:** tenant member lists now use server pagination (`page` / `per_page`, default 25, maximum 200). The current-members API returns `{items, total, page, per_page, pages}` instead of an array; the Members page provides navigation and retains its page after mutations. `TenantService.list_members(tenant_id, params)` now takes `PageParams` and returns `Page[Membership]` instead of a list.
- Cache env-supplied settings fields per class and default API version discovery per process; changes to environment, dotenv, or secret sources require a restart.
- Pre-serialize shared Inertia i18n catalogs per locale, audience, and catalog load, preserving page JSON bytes and HTML escaping.
- Reduce background task polling and list reads to their required columns; count task history separately from paginated reads and index newest-first, nulls-last ordering (migration `c5d8e2f1a903`, 2026-11-05 performance review).
- Scaffold new modules with `core/` and `web/` areas and mirrored nested Python tests; existing modules migrate individually. See `docs/module-layout.md`.
- `OidcAuthProvider` and `KeycloakAuthProvider` gain a public `sign_in_from_claims(request, claims)`; the OIDC and Keycloak login callbacks call it instead of the private `_identity`/`_upsert_user_cache`/`_claims_to_user_context` helpers (#848). The OIDC variant returns `(UserContext, identity)` and raises the new `IdentityUnavailableError` when the user cache refuses the identity. No behaviour change.
- Scaffold new modules with `core/` and `web/` areas and mirrored nested Python tests; existing modules migrate individually. See `docs/module-layout.md`. Moved modules log under their new paths (for example `mail.delivery.sender`), so logging config that names an old logger needs the new name.
- `mail` follows the module layout: `mail.core.{constants,settings,state,data_compatibility}` and `mail.delivery.{sender,runtime}`. `mail.settings` and `mail.constants` still import, with a `DeprecationWarning`, until 0.0.46.
- `site_lock` follows the module layout: `site_lock.core.{constants,settings,state}` and `site_lock.web.{middleware,page,rate_limit}` (the unlock template moves with the page). `site_lock.settings` still imports, with a `DeprecationWarning`, until 0.0.46.
- `sharing` follows the module layout: `sharing.core.{constants,settings,services,service,policy,audience,tenant_cleanup,user_cleanup}`, `sharing.web.{deps,present,endpoints}`, and the page components and types move to `ui/`. `sharing.policy`, `sharing.constants` and `sharing.endpoints.api` still import, with a `DeprecationWarning`, until 0.0.46; new code imports `sharing.core.policy`.
- `background_tasks` follows the module layout: `background_tasks.core.*` (constants, settings, services, config guards, health, invalidation, `sync_db`, tracking), `background_tasks.worker.*` (`celery_app`, `runner`, signals, task routing, heartbeats, worker settings, fleet inspection), `background_tasks.{executions,outbox,logs,web}.*`; the page components and TS helpers move to `ui/`. `background_tasks.{runner,celery_app,settings,sync_db,tenant_context,config_guards,task_routing,worker_settings,outbox_transport,outbox_worker}` still import, with a `DeprecationWarning`, until 0.0.46, so existing `scripts/run_worker.py` files keep working. Celery task names, durable event and handler names and the package-root exports are unchanged; module-name loggers move with their modules.
- `users` follows the module layout: `users.core.*` (constants, settings, state, errors, exceptions, administrators, bootstrap, startup, data compatibility, directory, audit, roles cache, setup), `users.accounts.*` (backend, DB adapter, manager, registration, provider, token storage and strategy, credentials, reset and session revocation, session-version cache) and `users.web.{deps,shared_props}`; the `failureMessage` and `signIn` helpers move to `ui/utils/`. `users.constants`, `users.settings`, `users.state`, `users.bootstrap`, `users.deps`, `users.directory` and `users.middleware` (the `auth.web.middleware` re-export) still import, with a `DeprecationWarning`, until 0.0.46. Durable names, permission names, i18n keys and settings keys are unchanged; loggers named from `__name__` change with the module path.
- `dashboard` follows the module layout: `dashboard.core.constants`, `dashboard.web.{endpoints,stats,doctor}`, and the page components move from `pages/components/` to `ui/components/`. Nothing outside the module imported the old paths, so no aliases remain.
- `feature_flags` follows the module layout: `feature_flags.core.{constants,service,invalidation,tenant_cleanup}`, `feature_flags.web.{deps,endpoints}`, and the page components and types move to `ui/`. `feature_flags.constants` still imports, with a `DeprecationWarning`, until 0.0.46.
- `keycloak` follows the module layout: `keycloak.core.{constants,settings,state}`, `keycloak.identity.{provider,oidc,renewal,directory,persistence,tokens,jwks}` and `keycloak.web.endpoints`. `keycloak.{constants,settings,provider,jwks,tokens}` still import, with a `DeprecationWarning`, until 0.0.46.
- `oidc` follows the module layout: `oidc.core.{constants,settings,presets,state,runtime}`, `oidc.identity.{provider,client,discovery,renewal,directory,persistence,tokens,jwks}` and `oidc.web.endpoints`. `oidc.{settings,provider,jwks}` still import, with a `DeprecationWarning`, until 0.0.46; other old `oidc.*` paths are gone.
- `api_tokens` follows the module layout: `api_tokens.core.{constants,settings,services,tenant_cleanup,user_cleanup}`, `api_tokens.credentials.{format,scopes,owner,service,resolver,audit}` (`tokens.py` is now `credentials/format.py`), `api_tokens.web.{deps,endpoints}`, and the page components and types move to `ui/`. `api_tokens.{constants,service,resolver,tokens}` still import, with a `DeprecationWarning`, until 0.0.46.
- `branding` follows the module layout: `branding.core.{constants,settings,services,service,presets,tenant_definitions,tenant_branding}`, `branding.assets.{images,reaper}`, `branding.web.{deps,shared_props,endpoints}`, and the form components move from `components/` to `ui/components/`. `branding.{constants,settings,services,tenant_branding,images}` and `branding.endpoints.assets` still import, with a `DeprecationWarning`, until 0.0.46.
- `permissions` follows the module layout: `permissions.core.{constants,service,group_labels,write_safety}`, `permissions.grants.{source,role_invalidation,user_cleanup}` (`grants.py` is now `grants/source.py`), `permissions.web.{deps,endpoints}`, and the page components move from `pages/components/` to `ui/components/`. `permissions.deps` and `permissions.group_labels` still import, with a `DeprecationWarning`, until 0.0.46. The durable handler name `permissions.user_cleanup.purge_user_grants` is unchanged.
- `settings` follows the module layout: `settings.core.{constants,settings,services,errors,exceptions,env_vars,service,invalidation,tenant_scope,tenant_view,...}`, `settings.module_settings.{discovery,props,store,reload}` (`_module_settings.py` is now `module_settings/discovery.py`, `_module_settings_props.py` is `module_settings/props.py`), `settings.web.{deps,browse_query,known_keys,endpoints}`, and the page components move from `pages/components/` to `ui/components/`. `settings.service`, `settings.reload`, `settings.deps`, `settings.tenant_scope`, `settings.tenant_view` and `settings.endpoints.module_api` still import, with a `DeprecationWarning`, until 0.0.46, and `settings.store`, `settings.constants` and `settings._secrets` until 0.1.0 (the release their re-exports were already promised for); `settings.errors`, `settings.exceptions`, `settings.services`, `settings.settings`, `settings.env_vars`, `settings.invalidation`, `settings.known_keys`, `settings.browse_query` and `settings.endpoints.{api,views,tenant_api}` moved with no alias. The deprecated `settings.hydrate`, `settings.module_registry` and `settings.registration` re-exports (#500) are unchanged. Permission names, i18n keys, the `settings.values` invalidation channel and `app.state.settings` are unchanged.
- `audit_log` follows the module layout: `audit_log.core.{constants,settings,services,capture}`, `audit_log.entries.{service,filters,resolve,activity,export}`, `audit_log.web.{deps,endpoints}`, and the page components move from `pages/components/` to `ui/components/`. The `simple_module.audit_sinks` entry point now targets `audit_log.core.capture:audit_callback`. Nothing outside the module imported the old paths, so no aliases remain.
- `auth` follows the module layout: `auth.core.{constants,state}` and `auth.web.{deps,middleware}`; `auth.oidc_common` stays as a declared domain area. `auth.constants`, `auth.state`, `auth.deps` and `auth.middleware` still import, with a `DeprecationWarning`, until 0.0.46.
- `tenants` follows the module layout: `tenants.core.{constants,settings,services,errors,service,user_cleanup}` (with the membership, owner-guard and deletion helpers), `tenants.resolution.{resolver,host_resolver,token_tenant}`, `tenants.invitations.{service,mail}`, `tenants.web.{deps,shared_props,endpoints}`, and the page components and hooks move to `ui/components` and `ui/hooks`. The invitation mail template moves to `invitations/templates/invitation.txt`. `tenants.constants`, `tenants.errors`, `tenants.host_resolver`, `tenants.resolver`, `tenants.service` and `tenants.deps` still import, with a `DeprecationWarning`, until 0.0.46. The durable handler names `tenants.user_cleanup.purge_user_memberships` and `tenants.send_invitation_email` are unchanged.
- `file_storage` follows the module layout: `file_storage.core.{constants,settings,services,errors,scope,format,health,audit_labels,tenant_cache,tenant_deletion,object_reaper,worker,worker_support}`, `file_storage.files.*`, `file_storage.multipart.{sessions,guards,support,checksum}`, `file_storage.backends.guard`, `file_storage.web.{deps,serving,cors,csp,cookieless,body_limits,endpoints}`, and the page components, hook and helpers move to `ui/`. `file_storage.settings`, `.service`, `.deps`, `.scope`, `.downloads`, `.upload_support` and `.tenant_deletion` still import, with a `DeprecationWarning`, until 0.0.46; the other old flat paths (`.constants`, `.errors`, `.services`, `.endpoints.*`, `.upload_guards`, `.uploads`, `.checksum`, `.worker`, `.cors`, `.csp` and so on) have no alias. The durable `TenantStorageCleanupRequested` event key and its handler names, and the Celery task names, are unchanged.


- Coalesce concurrent tenant membership and permission grant cache misses. In-flight invalidation retries against fresh authorization data; failures and cancellation release waiting readers. Cache unknown tenant subdomains for five seconds and drop the new slug's host lookups (on a new `tenants.hosts` invalidation channel, so no user id is read as a slug) and the owner's memberships after committed tenant creation; other users' caches are not cleared. Services built outside request dependencies pass `invalidate_hosts=make_host_invalidator(app)` beside `invalidate=make_invalidator(app)`. Retries after concurrent invalidation are bounded to three reads (2026-11-05 local performance review).
- Offload S3 server-upload spool I/O, wait for in-flight I/O during cancellation, and reuse one client per multipart upload. Index the default tenant file browse order (migration `f6c2d4e8b109`; local performance review, 2026-11-05).
- Users password creation, forgot-password fingerprints, reset verification and
  password updates offload hashing to worker threads, keeping unrelated async
  requests responsive during registration and bulk invites. Password policy,
  single-use reset tokens and atomic credential revocation are preserved.
- Admin user state totals and role options use a 30-second per-worker cache.
  A committed user, role or membership write evicts this worker's entry; the
  admin service's write paths (create, invite, delete, disable, enable, mark
  verified, set roles) also publish `users.admin_summary` once after commit so
  other workers evict theirs. Other writes (logins, lockout counters, password
  changes) publish nothing and rely on the TTL.
  List DTOs skip redundant validation of trusted database values; role options
  select only the required columns, and managers share one password helper.
- Users: `on_commit` callbacks queued before a fastapi-users adapter commit
  (user create, update, delete through the manager) now run after that commit;
  they used to be discarded when the request session was finalized.
- Include module `ui/` sources in wheel-installed Tailwind scanning and the asset manifest; retain legacy `components/` support.
- Background tasks: the executions list (when empty) and the Workers page no
  longer wait out the broker's ~1 s inspect timeout before rendering. The
  worker poll is now a deferred prop: the list shows *Checking for workers…*
  in the empty state and Workers shows skeleton cards until the broker
  answers (server time about 1,050 ms → 15–20 ms). **Behaviour change:**
  `worker_presence` and `snapshot` are no longer in the first Inertia
  response; they arrive in the deferred `workers` group.
- Background tasks pages linked to `/admin/background-tasks` without its
  trailing slash, so every "back to executions" click cost a redirect.
- Query tracking stops at block exit even for inherited child tasks; Workers
  Refresh can recover a missing deferred snapshot. Page audits count UTF-8 prop
  bytes, fail unexpected redirects, measure CLS with session windows and enforce
  a positive page cap on initial paths as well as crawled pages (#825).

## [0.0.43] — 2026-11-04

### Added
- `simple_module_test.InertiaPage` and `inertia_page()` parse HTML/JSON pages,
  provide chained prop assertions, and load partial/deferred props (#779).
- Inertia v3 protocol coverage and known gaps in the adapter README (#780).

### Changed
- Inertia responses that carry the shared i18n catalog (every first page load)
  render about 1.9 ms faster (measured with the 48 KB English catalog): the
  prop resolver tests scalars before its dynamic-prop check, and plain-JSON
  pages skip `jsonable_encoder`.
- **Breaking (production CSP, #785):** `script-src`/`script-src-elem` are now
  `'self' 'nonce-<per-request>' 'strict-dynamic'` (plus `'wasm-unsafe-eval'`
  for WebAssembly) instead of `'unsafe-inline' 'unsafe-eval'`. The host and
  scaffolded templates, the Inertia entry tags and SPA-mount shells carry the
  nonce. Upgrade: custom templates must put
  `nonce="{{ request.state.csp_nonce }}"` on every executable `<script>`
  (inline or external); inline event handlers (`onclick=`), `eval`/`new
  Function` and scripts injected without a nonce-bearing parent no longer run;
  a module that set its own `content_security_policy` should keep the nonce
  token. Origins added with `register_csp_sources("script-src", ...)` are ignored by
  CSP3 browsers under `'strict-dynamic'`: load such scripts from a nonced entry or
  give the `<script src>` tag the nonce. Development keeps the permissive Vite policy. A 304 carries no CSP
  header, so a cached document keeps the policy its nonce matches.
- **Behaviour change (#785):** a response CSP containing `sandbox` (file_storage
  downloads) is sent beside the app policy, so browsers enforce both: such
  responses now also get the app's `frame-ancestors 'self'`, so they cannot be
  framed by other origins.
- `simple_module_hosting[redis]` and `simple_module_background_tasks` accept
  `redis` 7 and 8 (`redis>=5,<9`); the lockfile moves to redis 8.1.0 with
  kombu 5.7.0, the first stable kombu that supports it (#665).
- OIDC and Keycloak share provider-neutral protocol helpers in
  `auth.oidc_common`. **Keycloak hardening:** required JWT claims and a 10-second
  clock leeway, last-good RSA JWKS
  retention, S256 PKCE, stale/replayed callback handling (303 when signed in,
  419 otherwise), refresh identity matching, a 30-second transient refresh
  back-off and a refresh-token cookie-size cap. Provider routes, settings,
  session encryption and cache schemas remain unchanged; no migration (#741).
  Keycloak sign-ins started before the upgrade lack a PKCE verifier; their
  callback answers 419 ("sign in again") and the login must be restarted.
  Keycloak keeps accepting tokens whose `aud` includes extra audiences such as
  `account` or whose `azp` is another client (only `oidc` pins both).

### Fixed
- **Behaviour change:** an Inertia form submission (POST/PUT/PATCH/DELETE)
  whose request body fails FastAPI request validation now redirects back (303) with
  one error per field, scoped by `X-Inertia-Error-Bag`, instead of rendering
  the 422 "invalid parameters" Error page over the form. GETs and non-Inertia
  requests, and invalid path/query values, keep the 422 page / JSON.
- **Behaviour change (#807):** a failed request commit aborts the original
  response and its background tasks before returning a JSON 500, preventing
  follow-up writes from persisting after the failure. The 500 is still sent
  when inner middleware or a dependency teardown swallows the abort.
- **Behaviour change (#808):** read-only request finalization releases the
  connection without expiring loaded ORM attributes, keeping them usable in
  streaming bodies and background tasks without implicit async IO.
- **Behaviour change (#809):** write markers follow savepoint release and
  rollback; requests whose only writes were rolled back no longer commit or
  run outer `on_commit` callbacks. A commit issued mid-request still runs the
  request's `on_commit` callbacks at finalization, and `mark_written` no longer
  begins a transaction.
- Bulk-DML audit prefetch preserves statement options, including loader criteria,
  so it records only the rows selected by the UPDATE or DELETE (#810).
- ORM restores now emit `restored` audit entries with translated action labels
  and ORM primary-key updates include the old and new key in their diffs
  (behaviour change: both used to leave no entry) (#811).
- Tenant and soft-delete scoping in `simple_module_db` now also applies to:
  relationships whose `secondary` is the table of a mapped `MultiTenantMixin` /
  `SoftDeleteMixin` model (a bare association `Table` is not filtered), in
  `joinedload()`, `selectinload()`, `subqueryload()` and joins through the
  relationship (lazy loads already were; writes through it skip the
  soft-delete condition, like every write); Core statements on
  `Model.__table__` run before any ORM use has configured the mappers; and
  sessions on a derived engine (`engine.execution_options(...)`), bound per
  model (`binds={...}`) or routing through an overridden `get_bind()`, which
  now keep the engine's strict mode, fallback tenant and audit sink.
  `simple_module_db` now requires SQLAlchemy 2.0.2 or later.
- **Behaviour change:** these shapes now raise `TenantIsolationError`:
  - flushing an UPDATE or DELETE of an object the session did not load or
    insert (`make_transient_to_detached()`, `merge(load=False)`, a detached
    object passed to `session.add()`) whose row belongs to another tenant —
    its `tenant_id` is read from the table first (only for such objects; a
    found owner is read once, a missing row is read again on the next flush);
  - `aliased(Model, <subquery or CTE>)` whose selectable reads a tenant-scoped
    or soft-deletable table through Core, other than the entity's own table
    (or the entity's own table with `GROUP BY`, `HAVING`, a window function
    or any function other than a row-wise one such as `lower`), unless inside `all_tenants()` (with
    `include_deleted=True`); build the selectable from ORM entities instead.
    The same holds for `aliased(Model, <join>)` whose join holds a scoped
    table other than the entity's own, and for `aliased(Model, text(…).columns(…))`
    (bare, subquery or CTE) on a tenant-scoped or soft-deletable `Model`.
- `subqueryload()` on a relationship between tenant-scoped or soft-deletable
  models no longer fails with a duplicate `anon_1` alias (#816).
- Tenant scoping in `simple_module_db` now applies to more statement shapes:
  ORM bulk UPDATE by primary key (`session.execute(update(Model), rows)`),
  `update().ordered_values()` (assigning `tenant_id` raises like `.values()`),
  subqueries in an insert's `.values()` / multi-row values / `RETURNING` /
  `on_conflict_do_update()` `set_` and `where` (whatever the insert's target;
  strict mode with no tenant raises), UPDATE / DELETE embedded as a CTE, UPDATE / DELETE on an aliased Core
  table, and a table read only through an UPDATE's `SET` values (`UPDATE … FROM`).
- **Behaviour change:** these shapes now raise `TenantIsolationError`:
  - an INSERT into a tenant table embedded in another statement (as a CTE, or
    attached with `add_cte()`), unless inside `all_tenants()`; this includes
    single-tenant installs, because such rows can be neither checked nor stamped;
  - SQLite `INSERT OR REPLACE` into a tenant table while a tenant is bound (use
    `on_conflict_do_update()`);
  - `Session.bulk_save_objects()`, `bulk_insert_mappings()` and
    `bulk_update_mappings()` on a `MultiTenantMixin` model while a tenant is bound
    or strict mode is on, unless inside `all_tenants()` (use
    `session.execute(insert(Model), rows)` / `update(Model)`).

  A single-tenant install with nothing bound keeps running the last two. See
  `docs/framework/multi-tenancy.md`.
- Alembic autogenerate now emits newly modeled foreign keys on existing tables
  while preserving migration-only reflected foreign keys (#812). A foreign key
  with the same columns and target but changed options (`ondelete`, `deferrable`)
  is emitted as a drop plus a create; on SQLite wrap those ops in `op.batch_alter_table(...)` by hand.
- **Behaviour change:** StrEnum migration rendering preserves configured labels and enum storage options,
  keeping runtime reads/writes and generated constraints consistent; a plain
  `StrEnum` field now renders SQLAlchemy's member-name labels, matching what the
  model binds (#813).
- Metadata discovery propagates missing dependencies inside models modules instead
  of silently producing an incomplete schema (#814).
- **Behaviour change:** doctor data compatibility checks use framework DB sessions with soft-delete and
  strict tenant filters; installation-wide checks must opt into `all_tenants()` (#815).
- **Behaviour change:** `LocaleMiddleware` never picks a language the browser
  sends with `q=0` ("not acceptable"), including through a regional tag such
  as `es-MX;q=0` and when `q` follows another parameter or is spelled `Q`;
  `q=nan` and negative weights are ignored and weights above 1 count as 1
  (#792).
- **Behaviour change:** `RedactionFilter` on ordinary logging handlers masks
  secrets in tracebacks and stack information, including exception text not
  yet formatted when the filter runs (#789).
- **Behaviour change (#788):** Inertia visits report each tab's cached catalog
  with `X-SM-I18n`; locale/audience mismatches resend messages, and raw requests
  no longer advance legacy session markers. Clients reload a missing locale once.
- **Behaviour change (#790):** The standalone adapter owns Inertia header
  detection and cache protection (`private, no-store`, no ETag, `Vary: X-Inertia`).
  Hosting's duplicate cache middleware is removed; document caching is preserved.
- **Behaviour change (#791):** Layout props and module providers resolve once
  when a page or error page needs them; JSON APIs/downloads skip that work.
  Permission resolution remains eager. Direct layout readers can await
  `resolve_inertia_shared(request)` (from `simple_module_hosting.inertia_deps`) before using `request.state.inertia_shared`.
- **Behaviour change:** Inertia GETs with a missing asset-version header now
  receive 409 when the server version is non-empty; version conflicts include
  both `X-Inertia-Location` and the current `X-Inertia-Version` (#774).
- **Behaviour change:** Inertia middleware rewrites 302/307 redirects after
  PUT/PATCH/DELETE/QUERY to 303, fragment redirects to empty 409 responses with
  `X-Inertia-Redirect` (except prefetch), and empty 200 responses to safe back
  redirects. Standalone HTML and Inertia responses vary on `X-Inertia` (#775).
- **Behaviour change:** initial Inertia HTML embeds the page JSON only in the v3
  `<script data-page="app">` element; the duplicate legacy
  `<div id="app" data-page='…'>` attribute is gone, which halves a typical
  first-load document (#778). Anything reading that attribute must read the
  script element instead.
- A non-`GET` request (an Inertia `PUT`/`PATCH`/`DELETE`, a form `POST`) whose
  session expired no longer becomes the post-login target: signing back in replayed its URL as a
  `GET` and hit a 405. Sign-in now returns to the same-site page the mutation
  was sent from.
- **Behaviour change:** Inertia validation errors use the top-level form field
  and keep its first message, including union, list and nested-model errors
  (#776). Form-action redirects now scope errors under `X-Inertia-Error-Bag`
  when present (#777). Both go through the new `errors_from_validation` and
  `scope_errors` helpers exported by `simple_module_inertia`. No migration.
- Settings override Create/Edit forms show model-level validation errors
  (flashed under `errors.general`, e.g. a tenant/user scope without a
  `scope_id`) instead of silently bouncing back to the form.
- **Behaviour changes:** Inertia v3 prop resolution retains cached once-prop
  metadata on full visits (#768), refreshes requested once props on partial
  reloads (#769), labels scroll data at `<prop>.data` by default (use
  `wrapper=None` for root merging) and honours reset headers and arguments
  (#770). Partial reloads restrict merge/once metadata to selected paths
  (#771) and filter dotted paths inside plain dictionaries before running
  loaders (#772). `defer(..., rescue=True)` logs loader failures, omits failed
  props and reports their paths in `rescuedProps` (#773). An `optional()` or
  `defer()` nested inside a plain dict prop is now skipped on full visits and
  announced at its dotted path (`deferredProps: {"default": ["stats.daily"]}`)
  instead of resolving eagerly; one inside a list item or a loader's returned
  value still resolves eagerly. A `scroll()` whose value is a bare list merges
  at the prop root.
- Rejecting an invitation password leaves the invitation usable for a corrected
  retry. Acceptance now validates the password first, then writes verification
  and the new password in one update; error responses are unchanged.
  `UserManager.on_after_verify` now fires after the password is set, followed by
  `on_after_update` (#763). No migration.
- Custom background task bases retain tenant validation and caller tenant/owner
  stamping in eager mode, preserving custom `apply_async` overrides and default
  headers. Incompatible bases fail clearly at registration (#765). No migration.
- `smpy package-update` selects the latest release in PEP 440 order and promotes
  RC pins to final releases without downgrading existing pins (#766).
- `smpy package-update` respects exact and glob uv workspace exclusions, leaving
  excluded project manifests unchanged (#767). No migration.
- Users: creating the first administrator in the setup wizard refreshes the
  cached role list (new `users.roles` invalidation channel; reaches other workers
  where the Redis transport is installed), so the admin user screens offer the
  Admin role without a restart.
- Users: the setup administrator step and last-administrator guard now share
  one definition of an active administrator: an active, enabled Admin-role
  holder (`is_superuser` alone grants no permissions). **Behaviour change:** the
  `users.administrator` setup step is complete once any local account exists,
  and the first-administrator action requires an empty users table; an install with accounts but no administrator
  recovers with `smpy users create-admin` rather than through `/setup`.
- Hosting: first-run detection requires a never-migrated database on which no
  other required setup step is already complete, and now includes installs
  whose only required setup step is migrations. Pending steps on a database
  with migration history no longer qualify as first run (#784).
- Auth and hosting: **behaviour change:** framework public paths are matched
  exactly or by `/`-terminated prefix (so e.g. `/healthz` or `/api/docs.json`
  are no longer anonymous), keeping similarly named module paths subject to
  authentication, maintenance mode and anonymous rate limits.
- Hosting: readiness and setup connection probes have a five-second deadline
  per check. Timeouts report "timed out"; raised exceptions are logged and
  return only their class name, including database connection failures (#786).
- Setup migrations lock and migrate the app's resolved database, including in
  newly scaffolded hosts, when it differs from `SM_DATABASE_URL` (#782). Hosts
  scaffolded earlier keep their own `migrations/env.py`: read
  `config.attributes.get(ALEMBIC_DATABASE_URL_ATTRIBUTE)` (from
  `simple_module_hosting.migrations`) before falling back to `Settings()`.
- Explicit bootstrap process settings survive the pre-app settings merge,
  including production environment, module selection and Redis (#783).
- **Behaviour change** (`hosting`): runtime host settings discover the same
  project `.env` as boot settings; a field set there now pins the value over a
  stored DB override and refuses admin-UI edits, like a process env var (#793).
- **Behaviour change** (`core`, `hosting`): lease and semaphore acquisition
  bounds backend calls by the wait deadline; Redis uses finite socket timeouts
  without retries, and connectivity failures return not-acquired or log failed
  release without masking body errors (#787); `wait=0` now allows one attempt up
  to 1 s.
- **Behaviour change** (`auth`, `oidc`): a generic-OIDC browser session created
  before #750 (no authority marker) is adopted only when the issuer recorded in
  its `oidc_identity` matches the discovered issuer (#764). A session from a
  previously configured issuer, or one whose issuer cannot be read, must sign in
  again; same-issuer sessions stay signed in. Keycloak is unaffected. No
  migration.
- Tenant-scoped SQLite/Postgres upsert conflict updates now preserve `tenant_id`
  ownership and restrict updates to the bound tenant, retaining the caller's
  conflict predicate and explicit `all_tenants()` bypass (#749). No migration.
- SQLite storage quota and tenant seat admissions now acquire a writer lock
  before counting, held through commit, including upload reservations and
  invitations. Stale WAL snapshots and lock timeouts return a retryable
  `409` (`file_storage.storage_busy` / tenant `admission_conflict`), rather than
  a 500, before any upload is assembled or cleaned up;
  Postgres advisory/row locking is unchanged (#753). No migration.
- Background task tenant, owner and log reset tokens are execution-local and
  nesting-safe, including overlapping task UUIDs: a worker task with no tenant
  or owner on its message runs unbound (or as the configured `default_tenant`)
  instead of inheriting an earlier execution's tenant and owner; an in-process
  run (`apply()`, eager mode) keeps its caller's binding (#751).
- Tenant-header mismatches now raise before the configured Celery app sends a
  message through `apply_async`, `delay`, signatures or `send_task`, instead of
  being swallowed by the publish signal; eager runs (`task_always_eager`) are
  validated too and run with the caller's tenant and owner (#752).
- Background task arguments and worker request metadata preserve Kombu JSON
  type envelopes in execution history; retries decode datetime, UUID and Decimal
  arguments back to their original types. No migration is needed (#754).
- `smpy package-update` leaves manifests unchanged when all available PyPI
  releases are excluded prereleases or yanked, instead of falling back to the
  unvalidated summary version (#756).
- `smpy update` preserves git dependencies' compatibility ceilings and excluded
  releases across repeated updates, and selects tags within `~=` and `==X.*`
  ranges; a tag the declared policy excludes is skipped with a message rather
  than pinned. **Behaviour change:** following PEP 440, an exclusive `<1.1.0`
  no longer admits `1.1.0` pre-release tags (#757).
- Bind OIDC and Keycloak browser principals and shared renewal outcomes to a
  short hash of provider, issuer and client ID (#750). **Behaviour change:**
  sessions from another provider or configuration must sign in again. Unmarked
  cookies are upgraded only with a key that the selected provider's own sign-in
  writes (its identity key, or for earlier Keycloak cookies its sealed refresh
  token). No migration.
- Preserve existing discovery authorization-endpoint query parameters when
  adding `client_id`, PKCE and other authorization fields (#755).
- OIDC and Keycloak serialize rotating refresh grants with a per-session framework
  lease and share sealed cookie outcomes for 30 seconds, preventing parallel
  expiry requests from signing each other out (#738). **Behaviour change:**
  signed-in sessions receive an opaque id; waiters adopt the renewed cookie,
  a waiter that finds nothing leaves its cookie untouched, and logout clears the
  session's shared outcome. Apply migration
  `a738c2e4f601` (`auth@head`, new `auth` branch) for the SQLite/Postgres
  outcome table before upgrading — hosts with their own migration history must
  add it, or renewal fails closed (logged); no Redis is required.
- OIDC logout attempts refresh-token revocation before clearing the session when
  discovery advertises a revocation endpoint; revocation failures still complete
  local and RP-initiated logout without logging tokens or response bodies (#739).
- Background task publishes wait for the root commit and discard callbacks from
  rolled-back savepoints, including released child savepoints (#729).
- Successful background tasks normalize results with Kombu's JSON encoder before
  storage, so datetime results no longer undo success tracking and become stuck
  (#733).
- Background task retention clears retry links to expired executions before
  deletion, preserving recent retries and allowing execution, outbox and log
  cleanup to complete with foreign keys enforced; no migration (#734).
- **Behaviour change:** strict tenant-scoped inserts require a bound tenant even
  when an explicit `tenant_id` is supplied, across ORM flushes, statement values,
  bulk parameters and multi-VALUES inserts. Explicit cross-tenant bypasses remain
  supported; no migration (#728). Code that opens a session before binding the
  tenant (`with sync_session() as db, tenant_context(t):`) now raises at commit,
  because the flush runs after the tenant context has exited: bind the tenant
  first (`with tenant_context(t), sync_session() as db:`), or wrap a deliberate
  cross-tenant seed in `all_tenants()`.
- Git module updates preserve dependency extras and environment markers when
  advancing the version floor and tag; markers are excluded from version-range
  matching (#735).
- Concurrent permission-module startups no longer fail on a unique constraint
  while adding missing administrator grants: the insert runs in a savepoint and
  a worker that lost the race re-reads and inserts only what is still missing
  (#732).
- Direct permission-grant caches are kept per application, and bus
  invalidations clear only their own app's cache, so co-hosted apps on different
  databases no longer share grants for the same user id (#736).
- Self-service password changes persist the new password and credential revocation
  atomically; failed revocation leaves the old password and credentials intact,
  while successful changes preserve the changing browser's access (#730).
- **Behaviour change:** registrations normalize email to lowercase and concurrent
  case-variant signups return one account and one duplicate-account error (#731).
  Migration `e731a1b2c3d4` makes `lower(email)` unique; migration and boot checks
  report existing conflicts (masked, with the query that lists them) and refuse
  to proceed until operators resolve them.
  Admin email edits, `smpy users create-admin` and the demo seeder store
  lowercase emails too, and an edit that loses a race answers as a duplicate
  email rather than a 500.
  No accounts are automatically merged or deleted.
- Browser and bearer password logins offload real and dummy password work to
  worker threads instead of blocking the event loop (#737).

### Added
- OIDC code exchange, refresh and revocation support `client_secret_basic` when
  discovery omits `client_secret_post` from its supported methods; absent method
  metadata preserves `client_secret_post` authentication (#740). No migration.
- Generic OIDC auth provider with Keycloak discovery and single-tenant Entra
  presets, configurable claims/roles, cached user directory, English/German UI,
  and opt-in bearer `api_audience`, limited to `client_id` plus
  `api_allowed_client_ids` (#192). Migration `c9d2e4f6a810` creates the
  identity cache on the new independent `oidc` branch (`upgrade heads`).
  **Behaviour:** Entra identities use issuer + `oid`; `tid` never selects an app
  tenant, tenant-claim trust defaults off and memberships alone grant tenant roles.
  Login uses S256 PKCE and bounded sessions with encrypted refresh tokens;
  providers omitting `id_token` on refresh sign users out at expiry. Logout clears
  local state and optionally redirects to the IdP without `id_token_hint`, so
  remote SSO logout depends on the provider. The unused access token's `at_hash`
  is not checked. Entra tenant-independent discovery is unsupported; discovery
  failure refuses boot outside development.

## [0.0.42] — 2026-10-31

### Added
- Per-resource-type sharing roles and implied actions (`ResourceType.share_roles`),
  including delegated share management: a role implying `ACTION_SHARE` may list,
  grant and revoke shares on that resource. Default view/edit roles remain
  unchanged; no migration (#707).
- Tenant-scoped sync file worker contracts (`store_path`, `open_local`, and
  `presigned_url`), reusing worker settings/pools, upload validation and hashing,
  with commit compensation and `FileUploaded` publication after commit (#708).
- **Behaviour change:** S3 server-side uploads (including browser single-request
  ones) above `direct_upload_threshold_bytes` now use bounded multipart, including
  unknown-length streams, with size/part bounds and abort on failure; the S3
  credentials need `s3:AbortMultipartUpload` (#708).
- **Behaviour change:** module data compatibility checks run before startup and in
  Doctor (`SM033`); legacy bearer-token storage refuses boot outside development,
  while obsolete mail settings warn (#711). `smpy migrations prepare` writes
  frozen host-owned recipes for mail namespace changes (`d7b3a9e5c1f2`) and token
  invalidation/column changes (`a626b1c8d023`), without applying migrations. `smpy doctor` is a new alias for `make doctor`
  on scaffolded hosts.
- Users auth emails support ordered host template directories through the
  restart-required DB setting `mail_template_dirs`, with per-file bundled
  fallback and optional autoescaped HTML alternatives (#712).
- Background-task resource references and resource-policy status visibility (#709);
  migration `b31a70971001` adds nullable resource columns and a paired-reference constraint.
- **Behaviour change:** configurable task execution tracking (`full`, `terminal`,
  `failures`, `off`) and DB-backed `track_publish` for worker-first tracking (#710).
  Defaults preserve existing tracking; reduced modes retain tenant/owner context.
- Public durable delivery context (`in_delivery()` and `IN_DELIVERY`), inherited
  by handler child tasks and reset after delivery (#682).
- Transactional, tenant-scoped `sharing.contracts.forget_resource` for resource
  owners purging shared resources (#683).
- Public `simple_module_hosting.render_error_page` with standard JSON/Inertia
  negotiation, status and header preservation (#684).
- Public `background_tasks.sync_db.worker_tenancy` and `WorkerTenancy` snapshot,
  distinguishing an unconfigured worker from single-tenant operation (#685).

### Deprecated
- `ResourceType.shareable_actions`, for removal in 0.1.0; use `share_roles`.
  **Behaviour change:** it now defaults to `None`, not `("view", "edit")`, so
  read `share_roles` instead. Legacy values that are not lowercase role ids of at
  most 32 characters now fail at registration (#707).

### Fixed
- Two connections opening a fresh SQLite file at the same time no longer fail
  with "database is locked": switching the file to WAL needs an exclusive lock
  that SQLite refuses at once instead of waiting out `busy_timeout`. A
  connection now skips the switch when the file is already in WAL, and retries a
  lost switch until `busy_timeout` runs out.
- `file_storage_stored_file.size_bytes` is now `BIGINT` (migration `f5b1c3e8a207`,
  which also gives `file_storage` its own branch label): on PostgreSQL it was a
  32-bit `INTEGER`, so a file of 2 GiB or more failed on insert (#708).
- A cancelled one-shot upload's metadata write now also deletes the uploaded
  object (#708).
- **Behaviour change:** bare UI borders now use the theme border colour in light
  and dark themes, including pseudo-elements. Use `border-current` to retain the
  previous foreground-coloured look; explicit border colour utilities still win (#714).
- `smpy package-update` now includes Python dependency groups and optional extras,
  plus root/member and client-app `@simple-module-py/*` pins. npm updates follow
  the selected core release, preserve pin style and skip unavailable releases;
  all manifest changes are planned before writing, including dry runs (#715).
- Deprecate `auth.deps.require_permission` for removal in 0.1.0; recommend
  `RequiresPermission` and enforce the removal release in the shim ledger (#698).
- **Behaviour change:** gate Files and Branding navigation by their page
  permissions instead of hardcoded roles (#698).
- Clear deleted tenants' feature-flag registry overrides locally and on remote
  tenant-deletion invalidations, preserving other scopes (#639, #698).
- Keep unexpected bulk-invite exception details in logs and return a generic
  failure message instead of exposing SQL and parameters (#698).
- **Behaviour change:** align audit-log JSON list actor search and inclusive
  end-of-day filtering with the browse screen and CSV export (#698).
- Start database lease TTLs after locking each slot on Postgres, and recheck expiry after
  lock waits when refreshing or releasing (#698).
- File storage: cancellation during upload-session lookup prevents transport from
  starting; clearing completed upload rows releases their retained files (#695, #588).
- **Behaviour change:** password resets revoke all browser sessions, access tokens
  and refresh tokens, sharing revocation with password changes and sign-out-everywhere (#686).
- Defer single admin create/invite events and invitation-related emails until the
  request commits; failed commits deliver neither mail nor ordinary events (#692, #627).
- **Behaviour change:** permission managers may only add keys they hold and cannot
  edit stronger users; scoped admin tokens obey their permission ceiling. Both
  API and Inertia writes return a refusal reason (#687, following #624 and #653).
- Permission service user-grant writes now invalidate caches after commit for
  every caller, including cross-worker delivery with an app; deprecate the
  endpoint invalidation helper for removal in 0.1.0 (#687, #621).
- Docker: exclude `.env*` (except `.env.example`), private keys, credentials
  and secrets directories from reference and scaffold image build contexts (#688).
- **Behaviour change:** reference and scaffold images keep default filesystem
  uploads under `/app/data/uploads` on the persistent app volume, including
  Postgres scaffolds and their storage workers. Existing uploads must be copied
  into the volume before replacing old containers (#689).
- Load-test cookie seeding resolves the server's stored session-signing key
  through `merge_host_settings()`, preserving explicit environment overrides (#697).
- DB: stamp tenant destinations in INSERT ... SELECT without appending VALUES;
  validate explicit tenant literals and retain strict isolation and source scoping (#693).
- Inertia: honor custom once-prop keys in client exclusions, skipping loaders
  and values on full and partial requests (#694).
- **Behaviour change:** generic settings API and Browse mutations reject registered
  module keys and point to their validated editor; stop suggesting them (#690).
- Mark storage backend construction fields as requiring coordinated web/worker
  restart; document multipart draining and connection-check behaviour (#691).
- Show Revert immediately after saving a defaulted module field while preserving
  drafts and the saved confirmation (#696).

## [0.0.41] — 2026-10-25

### Fixed
- Users: show password policy reasons on the reset screen instead of suggesting
  that a valid link expired; allow retry with the same token (#667).
- Settings: size module field rows by the editor card width, stack controls in narrow
  cards, and wrap long field/ENV identifiers to prevent collapsed inputs and horizontal
  overflow with two sidebars (#669).
- Restore keyboard focus to the Search command palette's opener after dismissal, including Ctrl/Cmd+K toggles, without stealing focus after command navigation (#668).
- Raise shared muted sidebar text contrast above 4.5:1 on both the default and
  hover backgrounds in light and dark modes, preserving secondary text hierarchy (#670).

## [0.0.40] — 2026-10-24

### Fixed
- **Behaviour change:** evict expired site-lock attempt buckets, paginate personal/admin API token lists
  (default and maximum API page size 100, with `limit`/`offset`), preserve revoke-all
  across pages, and recover concurrent duplicate share grants without a 500 (#640).
- Share UTC timestamp helpers across sharing, tenants, background tasks, API tokens
  and users (#640).
- Background tasks: serialize eager outbox dispatches so chained deliveries do not
  overlap on shared in-memory SQLite connections or trip another handler's commit
  guard during tenant teardown (#655).
- Api tokens: durably purge a deleted user's personal tokens across all tenants
  on `UserDeleted`, preserving service keys and other users' tokens (#657).
- Users: cap refresh-token families at a DB-configurable 90 days, refusing refreshes
  and revoking/pruning aged families while preserving reuse evidence for live families (#656).
- Users admin actions show translated server refusal details instead of generic errors;
  unknown details retain the existing fallback (#653).
- Users: GET and PATCH `/api/users/me` now accept bearer access tokens from
  `/api/users/auth/token` alongside browser sessions (#658).
- Users: redirect refused OAuth/OIDC browser sign-ins to login with translated English
  and German messages; preserve JSON errors for API callers (#654).
- Users: publish deletion, disabling and new role assignments transactionally through
  the durable outbox (inline cleanup without background tasks). Deletion purges tenant
  memberships, shares to the user and direct permission grants; tenants left without
  an owner are suspended. Existing roles no longer emit `RoleAssigned` (#627).
  `UserDeleted` now lives in `simple_module_core.user_events` (still re-exported from
  `users.contracts.events`) so modules can subscribe without depending on `users`.
- Frontend: verification failures show a generic error unless the server reports a bad
  token or an already-verified account; file downloads bypass Inertia so signed-URL
  redirects work; closed mobile sidebars are inert and hidden from assistive technology,
  while desktop sidebars remain accessible (#638).
- Settings: reverting a field preserves other unsaved edits; connection-test results
  stay with their module, and unreadable or empty check responses report failure (#637).
  `@simple-module-py/ui`: `readBody` now rethrows a body-read failure instead of returning
  `null`; `apiFetch` reports it as a network failure (status 0).
- Release tooling converts Python prereleases to npm SemVer and publishes them
  with the `next` tag; metadata checks catch missing/stale npm matrix entries.
  Memray loadtests refuse occupied ports and stop only their own process group (#629).
- Release workflow serializes runs, rejects non-main or stale dispatches before
  publishing, tags the published release commit and merges concurrent main changes
  into it before atomically pushing main and the tag, failing safely on conflicts (#628).
- CLI: `smpy update` selects a tag accepted by every sibling's constraint;
  git sources preserve refs containing `/`, and Python prerelease tags sort before
  their final release (#636).
- Hosting: derive the production Inertia asset version from the Vite manifest hash so
  stale tabs reload after deployment; include CSS from statically imported chunks (#633).
- Hosting: unwind started modules and dispose the database engine after lifecycle failures;
  serialize setup-wizard migrations across workers, including fresh databases (#634).
- Database: discard `on_commit` callbacks registered inside a rolled-back savepoint,
  including released child savepoints, while preserving callbacks from surviving work (#631).
- Role-permission edits, module settings updates/clears and system/tenant feature-flag
  overrides now apply only after commit and reload across workers through the
  invalidation bus. Periodic reloads bound staleness when messages are missed (#621).
- Keycloak user-cache inserts and profile updates now commit in an independent transaction,
  preserving user IDs across logins and bearer requests. Concurrent first logins reuse the
  winning cache row; bearer requests throttle last-login writes to once per five minutes (#618).

### Added
- Weekly Dependabot updates for uv, npm and GitHub Actions (#629).
- `tenants.contracts.UsageMeter`: an implementation-free usage-metering protocol next to
  `EntitlementProvider` (`check`, `consume`, `record`, `refund`, `reserve`/`commit`/`release`,
  `summary`) with `UsageOutcome`/`UsageReservation`/`UsageSummaryRow`, `UsageExceededError`,
  an `UnlimitedUsageMeter` default on `app.state.tenants.usage` and `get_usage_meter(app)` (#616).
- `simple_module_hosting.csrf.rotate_csrf_token(request)` for principal changes that keep the
  session (#615).

### Security
- Remove account-status and superuser fields from the users `UserUpdate` contract;
  self-profile routes already used a narrower input schema (#640).
- Inertia: `Inertia.back()` and the exported validation handler now redirect only to a
  same-site path taken from `Referer`, falling back to `/`; an off-site or malformed
  `Referer` previously produced an open redirect (#635).
- Users: account administration never exceeds the actor's own authority. Outside a full
  admin session, a role can be granted and an account managed (edit, disable, reset link,
  invite) only when its effective permissions (roles plus direct grants) are within the
  actor's: a delegate holding `users.manage`, or an admin's scoped token, cannot grant
  `admin`, cannot reach admin/superuser accounts, and cannot grant a role mapped to
  permissions it lacks. Nobody can disable or demote themselves or the last active
  administrator (#624).
- Users: OAuth sign-in links to an existing account by email, or marks a new account
  verified, only with the provider's proof that the email is verified: OIDC
  `email_verified: true`, Google's People API `metadata.verified` on the primary email,
  a verified GitHub address from `/user/emails`; Microsoft (Entra) email claims are never
  proof. An unverified account (SSO-provisioned ones included, pending invites excepted)
  never absorbs a later OAuth login, closing an account pre-hijacking path (#622).
  **Behaviour change:** a provider without proof cannot sign in to an existing account by
  matching its email alone (`400 OAUTH_USER_ALREADY_EXISTS`); existing subject links still
  sign in.
- Tenants: accepting an invitation requires a verified email (#623). Verification is read
  fresh from the user directory (new `DirectoryUser.email_verified`; `None` when the
  provider doesn't track it, in which case Keycloak's `email_verified` token claim decides),
  so an account verified after signing in can accept without signing in again.
  **Behaviour change:** with `users.require_verification` off, self-registered accounts must
  verify their email (or be marked verified by an admin) before accepting an invitation.
- Users: store access and refresh bearer tokens as SHA-256 digests and prune spent
  credentials in bounded batches on login/refresh, retaining active-family
  reuse evidence (#626). **Behaviour change:** migration `a626b1c8d023` deletes
  existing access/refresh tokens; affected clients must log in once again. Logging out
  (`POST /users/logout`, `POST /api/users/auth/logout`) now deletes the presented access
  token server-side instead of only clearing the cookie.
- Users: atomically consume refresh tokens and revoke their refresh-token family on reuse
  (#625). Migration `a625f0b7c912` adds family tracking; existing tokens start separate families.
- DB: sessions bound to a SQLAlchemy `Connection` now inherit its engine's tenant
  policy and audit configuration, preserving strict tenant isolation and audit callbacks (#630).
- Keycloak JWKS fetches now use a per-cache lock and a 30-second minimum interval
  between attempts, including failures, preventing random-`kid` bearer tokens from
  triggering an outbound request each. Newly rotated keys may take up to 30 seconds
  to be accepted (#620).
- Keycloak sign-in clears prior identity state while preserving registered browser gates and
  the safe post-login redirect; validates the ID token, nonce and matching subject (#619).
  **Behaviour change:** browser sessions renew server-side via refresh token at access-token
  expiry, using validated claims for fresh roles. Demoted or disabled users lose access
  at the next access-token expiry; failed refreshes or expired sessions without a refresh
  token require sign-in. The ID token is no longer stored in the signed cookie to keep
  it below browser size limits; logout uses `client_id` instead of `id_token_hint`.
  Sessions created before this release carry no refresh token, so every Keycloak browser
  session signs in once after upgrading. Realms with "Revoke Refresh Token" enabled should
  allow a refresh-token reuse count of at least 1, or parallel requests at expiry can sign a
  user out.
- Sign-in now rotates the session: users' `on_after_login` (password, OAuth, accept-invite)
  clears it and keeps only the pending post-login redirect, so a CSRF token (or any other
  session state) issued before sign-in no longer survives it. Keycloak sign-in rotates the CSRF
  token (#615). **Behaviour change:** session keys a module stored
  before sign-in are dropped at sign-in.
  `simple_module_hosting.session.preserve_across_sign_in(app, key)` lets a module keep browser-bound
  gate state across it; site_lock uses it so the unlock marker survives sign-in.

## [0.0.39] — 2026-10-24

### Added
- `EventBus.publish_durable_or_inline(event, db)`: enqueue durably when a transport is
  installed, otherwise run the durable handlers inline in `db`'s transaction (#583).

### Changed
- Frontend: every page that posts through the Inertia router now shows a toast on failure (sharing revoke, dashboard Doctor rerun included); `useLeaveGuard` lives in `@simple-module-py/ui`, the background-tasks outbox confirms through the shared dialog instead of `window.confirm`, and `reportClientError()` is the single hook the error boundary reports through (#601).
- Users: lockout, registration and bulk-invite writes that must land before the request ends
  now commit through `simple_module_db.independent_session` (its own short-lived session)
  instead of committing the request session. Failed or unverified password logins now roll
  back the request session before the lockout bookkeeping is checkpointed. Lockout,
  invite and demo code moved into internal subpackages (#592).
- Users login lockout raises `LoginLockedError`, mapped to the same 429 body and `Retry-After`
  by a registered exception handler; settings errors now share a `SettingsError` base (their
  HTTP mapping is unchanged). The convention is in
  `docs/module-authoring.md` and the module scaffold (#595).
- Packaging: **Behaviour change.** Published packages now cap their third-party runtime
  dependencies (next major for 1.x+ libraries, next minor for 0.x ones such as `sqlmodel`), so
  an install can no longer resolve an untested major release (#600).
- `make migration` now requires `LABEL=<branch label>` and autogenerates against
  `<label>@head`, instead of failing with "Multiple heads" (#598).
- Release: a pre-flight job lists any package that is not yet on PyPI (needs a pending
  publisher) before anything is published, and publish legs skip versions that already exist,
  so a half-failed release can be re-run (#599).
- `make test-py` / `make test-py-pg` now default to 4 pytest-xdist workers instead of
  `-n auto`, so concurrent runs on many-core machines don't exhaust memory;
  `PYTEST_WORKERS=auto` restores the old behaviour.
- Hosting: one `simple_module_hosting.public_access.is_public(app, method, path)` answers
  "is this route public?" for `AuthMiddleware`, maintenance mode, rate limiting and the
  `SM031` check, so they can no longer disagree. A legacy auth provider whose deprecated
  `get_public_paths()` raises is now logged everywhere instead of silently treated as not
  public in route access (#593).
- Framework: fail-open error handlers in the setup gate, DB listeners, menu providers, plural
  rules and the invalidation decoder now log a WARNING (once) with the traceback instead of
  failing silently; outcomes are unchanged. The policy is in `docs/framework-conventions.md`.
  The test plugin resets the process-wide mail sender, lease backend and Sentry state per test. The
  `register_event_handlers(app=None)` default and the `requires_framework=None` bypass are
  tracked for removal in 0.1.0 (#594).

### Fixed
- DB audit: persistent rows deleted through the soft-delete listener now emit one
  `soft_deleted` record, including when business fields were edited before deletion (#632).
- Users: read-only demo mode now follows the resolved identity, not only the session cookie. Writes made with a bearer access token or personal API token of a demo account are refused (403 `DEMO_READ_ONLY`, or the Inertia 409 redirect) through the new `AuthState.principal_guards` hook, and demo accounts can no longer mint tokens via `POST /api/users/auth/token` or `/token/refresh` while `demo_read_only` is on (#611).
- Users: the default user role is created at startup when missing, so an app scaffolded with
  `smpy new` (schema baseline, no data migrations) can register users (#600).
- Tenants: deleting a tenant now tears down its data. `TenantDeleted` (now defined in
  `simple_module_core.tenant_events`, still importable from `tenants.contracts.events`) is
  published durably, and file_storage (files, upload sessions, then backend objects after
  commit), api_tokens, sharing, feature_flags and the framework's tenant-scoped settings
  overrides (including branding) purge that tenant's rows; audit history is kept. On multi-tenant
  installs, public files of a deleted tenant answer 404 at once (the existence check is cached
  60 s per worker and evicted on every worker by `TENANT_DELETED_CHANNEL`). Without `background_tasks` the handlers run inline in
  the deleting transaction. Rows orphaned by earlier deletions are not purged retroactively (#583).
- File storage: a file whose `backend` is not the active backend is no longer read or deleted
  through the wrong store: downloads, public reads and thumbnails answer 409 with a translated
  message, and a delete soft-deletes the row but leaves the object alone (logged). Switching
  backends still needs a manual migration; see `docs/modules/file_storage.md` (#589).
- Background tasks: `enqueue_after_commit` is documented as at-most-once (a broker outage after
  commit loses the task; use `publish_durable` for must-run work). file_storage gains an hourly
  `file_storage.reconcile_checksums` beat task that re-enqueues checksums for files left without
  one for 30 minutes, up to 500 per run (#590).

### Removed
- Frontend: `@simple-module-py/ui` no longer depends on `react-hook-form`/`@hookform/resolvers`, and the unused shadcn `form` component is removed; `host/client_app` drops the unused `zod` and `date-fns` (#601). **Behaviour change** for anyone importing `@simple-module-py/ui/components/ui/form`.

## [0.0.38] — 2026-10-23

### Fixed
- Users (security): disabling or enabling an account, or replacing its roles from the admin
  screens, now bumps `session_version` in the same transaction and evicts the cached counter on
  every worker after commit (an atomic SQL increment, so overlapping changes cannot lose one), so
  existing cookie sessions and bearer access tokens are refused on their next request; disabling
  also revokes the account's refresh tokens. Before, a disabled or demoted user kept the roles
  cached in their cookie until the session expired. **Behaviour change:** a role change signs that
  user out of their existing sessions; a remembered sign-in re-authenticates with the new roles
  (#581).
- File storage: **Behaviour change.** `quota_bytes` is now enforced for plain uploads as well as
  resumable ones (stored bytes plus active reservations, serialised per tenant on Postgres); an
  upload that would exceed it answers 413 and its object is removed. Previously only resumable
  sessions were checked, and the setting was described as report-only (#586).
- File storage: `DELETE /api/file_storage/files/{id}` and the bulk delete now drop the stored
  bytes only after the request transaction commits, so a failed commit no longer leaves a live
  row with no bytes. A new hourly `file_storage.reap_objects` beat task (needs
  `background_tasks`) retries objects of soft-deleted rows and removes objects left by uploads
  whose row never committed, after twice the upload-session TTL (#582).
- File storage: cancelling an upload still waiting for a free slot no longer uploads it later in
  the background (#588).
- Tenants: the organisation settings page and its menu item are registered only when the
  `settings` module is enabled; without it `/tenants/settings` used to 500 with an
  `ImportError`. `file_storage` now orders after `background_tasks` when both are installed (#585).
- Docker: **Behaviour change.** With `SM_USERS_BOOTSTRAP_PASSWORD` unset, the entrypoint now
  generates a random first-boot admin password and prints it (the compose file already said so),
  instead of seeding the public `changeme`. An explicit `changeme` is refused when
  `SM_ENVIRONMENT` is `production` (the image default). `docs/release.md`'s local rehearsal now
  runs in a disposable worktree instead of ending with `git reset --hard HEAD~1` (#587).
- Retained logs: a NUL character no longer drops the whole log batch on Postgres.
- Users: after a self-service password change the same browser kept its page session but
  every `/api/users/me*` call (including "Sign out everywhere") answered 401, because the
  change deleted the `sm_auth` access-token row that browser's cookie pointed at.
  `POST /api/users/me/password` now re-issues that cookie under the new `session_version`
  (keeping a remembered sign-in's window); other sessions and bearer tokens are still revoked.
  The profile's password and sessions cards show the translated failure inline.
- Users: the admin "Copy reset link" (and the bulk-invite fallback link) no longer points at
  `http://localhost:8000` on installs that never set `users.base_url`: an explicitly set
  `users.base_url` wins, then `HostSettings.public_base_url`, then the origin the admin is
  browsing. Emailed links are unchanged.
- UX polish (#575): `/tenants/settings` shows translated labels instead of raw keys
  (`SettingDefinition.label_key` / `TenantSettingView.label_key`, set by `branding`; en + de);
  signed-in error pages outside `/admin` (e.g. a 404 for an unknown URL) keep the app layout (sidebar, user menu); the tenant
  invite form shows a translated inline error for an invalid email instead of the browser's
  silent native validation.

### Removed
- Committed QA scratch directories `qa-shots/`, `.qa/` and `.verify/` (159 files); they are now gitignored (`dataset/` stays) (#511).
- Unused `Combobox` shadcn component and the `@base-ui/react` dependency (nothing imported it; Radix has no combobox, use `cmdk` `Command` + `Popover`). **Behaviour change** for anyone importing `@simple-module-py/ui/components/ui/combobox` (#521).
- `host/client_app` no longer re-declares `@simple-module-py/ui`'s runtime dependencies, nor `@base-ui/react`, `@radix-ui/react-slot`, `autoprefixer` or `postcss` (nothing loaded them) (#521).

### Added
- Typed API client (#504). `@simple-module-py/ui` ships `createApi<paths>()` (an
  `openapi-fetch` client with same-origin credentials, `Accept: application/json` and
  the CSRF header), `apiResult()` / `apiFetch()` normalising every call to
  `{ ok, status, data, detail, fieldErrors, error }` (network failure: `status: 0`),
  and `useApiErrorToast(fallbackKey)`. `smpy openapi gen-types [--module X]` writes
  each module's `pages/api.generated.ts` from its routes; `make gen-api-types`
  regenerates them and `make ci-api-types-fresh` (in `make lint` and CI) fails on a
  stale one. `*.generated.ts` is exempt from Biome and the 300-line cap. New modules
  ship `pages/api.ts`, the generated types and a Browse page that deletes through
  the client. `TranslationKey` is exported from `@simple-module-py/i18n`.
- `csrfToken` Inertia shared prop for signed-in sessions (#504), which the API client
  sends as `X-CSRF-Token` to the page's own origin. Anonymous pages never carry it.
- Resource-scoped access (#526): `simple_module_core.resources` (`ResourcePolicy` with `filter`/`can`, `ResourcePrincipal`, `ResourceType`, `ResourceTypeRegistry`) and a new `register_resource_types` hook (read at `app.state.sm.resource_types`); `simple_module_db.resource_policy.OwnedResourcePolicy` (owner OR public-for-view OR an injected `share_exists`, with a keyword-required bypass permission) so lists and `paginate()` counts are filtered in SQL; `simple_module_hosting.resource_deps.RequiresResource(policy, action, loader, permission=None)` loads rows only through the policy: invisible → 404, visible but not allowed → 403, and admits API tokens only when `permission=` is set. See `docs/framework/resource-access.md`.
- New optional `sharing` module (`simple_module_sharing`, #526): tenant-scoped `sharing_resource_share` table (migration `f733c7938fd1`, a new root and head labelled `sharing`), `share_exists_for(...)` for `OwnedResourcePolicy`, grant/revoke/list API under `/api/sharing/shares` (validates the resource type, the granter's `share` right on the row and the grantee via the user directory, which on a multi-tenant app must be a member of the active tenant: same error as an unknown id, and labels only for members; new core seam `simple_module_core.tenancy.tenant_member_ids` / `app.state.tenant_members`, published by `tenants`; expiry checked in SQL; revoke hard-deletes) and an admin page at `/admin/sharing/` (en + de). **Release note:** register a PyPI pending publisher for `simple_module_sharing` before the next release.
- Server-rendered `<head>` for Inertia pages (#535 step 1): `inertia.render(..., head=Head(title, description, canonical, robots, og, twitter, json_ld))` puts the tags in the first response so crawlers and link unfurlers see them without JS; they are also sent as the `_head` prop and re-emitted on client visits via Inertia's `serverHead` (`@simple-module-py/ui/lib/server-head`). URL fields are http(s)-only, JSON-LD cannot close its `<script>`. New `public_base_url` host setting (DB-backed, read per request, no restart) builds canonical / `og:url`; the request `Host` is never used. Both `index.html` templates updated. Body SSR remains open in #535.
- `smpy docker add-worker` generates dedicated Python worker images with validated apt packages, optional extras, queue/module routing, and idempotent Compose includes (#540).
- Statement DML is audited (#557): `simple_module_db.bulk_audit` audits ORM bulk
  `update()` / `delete()` / `insert()` and Core DML on `Model.__table__` through
  the engine's audit sink, one `bulk_updated` / `bulk_deleted` /
  `bulk_soft_deleted` / `bulk_restored` entry per row (ids prefetched with the statement's `WHERE`
  and tenant scope) up to 500 rows, else one `"*"` summary; `bulk_inserted` is one
  summary per statement. `execution_options(sm_audit=False)` opts out;
  `record_bulk_audit(session, Model, action, ids, changes)` records `text()`
  writes; the new `audit_log` setting `refuse_unaudited_dml` (default off) makes
  the opt-out raise `UnauditedWriteError`. No migration.
- Legacy SPA mounts (#541): `ModuleBase.spa_mounts()` returns `SpaMount(prefix, dist_dir, index="index.html", auth="required"|"public")` entries served with an `index.html` deep-link fallback (extension-less paths accepting HTML only; a missing asset stays a 404; hashed assets `immutable`; GET/HEAD only). `auth="public"` exempts GET/HEAD from `AuthMiddleware`. A prefix overlapping a router, static mount or another SPA fails boot (`SM032`). The Inertia client leaves these prefixes to the browser: `startSpaLinkInterception({ exclude })` plus the framework shared prop `nativePrefixes`, which also carries the new DB-backed host setting `native_link_prefixes` (no migration).
- `background_tasks`: opt-in retained logs. With `log_sink_enabled` (default off;
  `log_sink_level` default `INFO`, `log_retention_days` default 7) web and worker
  log lines are kept in the new `background_tasks_log_record` table, batched off
  the logging path by the new `simple_module_hosting.log_sinks` (`LogSink`
  protocol, `QueueSinkHandler`: bounded queue that drops and counts instead of
  blocking, secrets masked before queueing). The task detail page gains a Logs
  tab, `/admin/background-tasks/logs` searches all retained lines, and
  `purge_old_executions` enforces retention. Migration `1f5985daa10b` (#537).
- `background_tasks`: tasks report progress with `heartbeat(progress=(i, n), message=, phase=)`
  (buffered under the existing 30 s throttle, `i == n` writes at once, never
  audited), and `GET /api/background_tasks/tasks/{celery_task_id}/status` lets the user who
  enqueued a task read its status and progress without `background_tasks.view`
  (marked `Authenticated()`; tokens are refused)
  (owner in the active tenant, or `view` holders; anyone else gets 404; never
  returns args, result or traceback). `TaskExecution` gains `progress_*` and an
  indexed `owner_user_id` stamped from the new `sm_owner_id` message header;
  retries keep the original owner. The detail page shows a progress bar.
  Migration `bb906e1a1089` (first revision labelled `background_tasks`) (#536).
- Distributed TTL leases in `simple_module_core.leases`: `lease(name, ttl)` (an
  owner-checked lock with `token`, a strictly increasing `fence`, `refresh()`,
  `release()` and `async with` waiting) and `semaphore(name, slots, ttl)` (at
  most N holders across processes). Backed by Redis when `SM_REDIS_URL` is set,
  else the new framework table `sm_lease` (migration `d263ea727663`, a new root
  labelled `leases`), else in-process; `create_app` and the Celery worker
  bootstrap install it. An expired owner can neither refresh nor release (#539).
- Optional Sentry error reporting: `pip install simple_module_hosting[sentry]` and set `SM_SENTRY_DSN` (plus `SM_SENTRY_ENVIRONMENT`, `SM_SENTRY_TRACES_SAMPLE_RATE`). Web and Celery worker processes tag events with request id, tenant, user id, module and task, and scrub auth headers, cookies, `token`/`code` query values and request bodies. Without a DSN the SDK is never imported (#538).
- Sentry events no longer leak secrets the SDK's exact-name scrubber misses: auth-, session- and token-like headers (`X-Auth-Token`, `Proxy-Authorization`, `X-Forwarded-For`), nested secrets in `extra`/`contexts`, tokens in log and HTTP breadcrumbs, credentials in exception messages, and Celery task args/kwargs are scrubbed for errors and transactions alike (#538).
- In-process durable outbox delivery and lifespan-owned recovery sweeps, automatically enabled in eager mode (#565).
- Sentry scrubbing now covers every event field (tags, `server_name`, top-level stacktraces), camelCase and short key names (`basicAuth`, `pwd`, `otp`), header/query lists of pairs, bytes, quoted and escaped-JSON values, whole `Cookie:` lines, passwords containing `@`, JWTs and bare long tokens; SQL `db.params` are dropped. Behaviour change: a scrubber failure now drops the event instead of letting the SDK decide, and strings over 64 KiB are truncated (the old patterns were quadratic: a 20 KB string stalled `before_send` for over a minute) (#538).
- Per-route rate limits (#529): modules declare `RateLimitRule(rate, key=...)` in the new
  `register_rate_limits(registry)` hook, and handlers use the
  `RateLimit("10/minute", key="user")` dependency. Keys: `user`, `ip`, `user_or_ip`,
  `tenant`; both apply to anonymous and signed-in requests and answer `429` with
  `Retry-After`.
- `forwarded_host_allowlist` host setting (#528): behind a trusted proxy (`SM_TRUSTED_PROXY`),
  `X-Forwarded-Host` replaces the request host (and `scope["server"]`) when it matches an exact host or
  `*.example.com` entry, so `url_for` and subdomain tenancy see the public host. Empty (default) ignores
  the header; tenant subdomains need `*.<subdomain_base>` in the list.
- Configurable CORS (#527). `cors_allow_origins` (plus `cors_allow_credentials`,
  `cors_allow_methods`, `cors_allow_headers`, `cors_expose_headers`, `cors_max_age`;
  restart-required) registers a policy on `/api/`; modules add policies with the new
  `register_cors_policies` hook. The dispatcher runs before `BodyLimit`, so preflights
  never reach auth and a 413 keeps its CORS headers. `file_storage` serves public
  files cross-origin (Range-capable) unless the new `public_files_cors` setting is off.
- PostgreSQL pool, connect, statement and idle-in-transaction timeout settings for web and worker engines, with worker pool and statement overrides (#531).
- The OpenAPI export declares `bearerAuth` and `sessionCookie` security schemes and a
  `security` entry per operation (`[]` for public routes), so generated clients know where
  credentials go (#534). New `Authenticated()` marker dependency
  (`simple_module_hosting.token_guard`) for routes any signed-in user may call, and diagnostic
  `SM031` (WARNING, dev boot) for `/api` routes with no gate and no public match. Marked
  `Authenticated()`: `GET/POST /api/tenants/`, `POST /api/tenants/{tenant_id}/switch`,
  `DELETE /api/tenants/current/membership`, `POST /api/tenants/invitations/accept`,
  `GET/PATCH /api/users/me`, `POST /api/users/me/password`,
  `POST /api/users/me/sessions/revoke-all`. Tokens are still refused on these.
- Release process (#510): `release.yml` runs the whole PR suite (`pr.yml` via
  `workflow_call`) against the dispatched commit and `build` needs it, so nothing
  is built or published from a red commit. The duplicated bump + lockfile steps
  are one composite action (`.github/actions/bump-version`). `finalize` cuts a
  dated CHANGELOG section with `scripts/cut_changelog.py` (renames `[Unreleased]`,
  inserts a fresh one, updates compare links) and the GitHub release notes come
  from that section. `docs/release.md` documents the package-version vs
  `FRAMEWORK_API_VERSION` split; a test pins that the module template's
  `requires_framework` contains `FRAMEWORK_API_VERSION`.
- `simple_module_core.deprecation` (`deprecated`, `deprecated_module`, `deprecate`)
  registers every shim with a `remove_in` release; `host/tests/test_deprecation_expiry.py`
  fails once the framework version reaches it (#515, `docs/framework/deprecations.md`).
- German catalogues for all framework and module screens, available by adding `de` to `i18n_supported_locales`,
  with enforced key and placeholder parity in CI (#492).
- `make ci-doc-paths` (`scripts/check_doc_paths.py`, part of `make lint` and the
  `python-lint` job) fails when a backticked repo-rooted path in `docs/`,
  `CLAUDE.md`, `README.md` or `skills/**/SKILL.md` does not exist; tutorial
  examples go in `scripts/doc_path_allowlist.txt` (#519).
- New `docs-build` PR job (`make ci-docs-build`) builds the VitePress site, which
  `docs/superpowers/` and `docs/plans/` are excluded from (#519).
- `AuditLink.for_model(Model, url_template=..., ...)` fills `entity_type` (class
  name) and `table_name` from the model; every module's `register_audit_links`
  now uses it. `simple_module_db.independent_session(app)` is an async context
  manager for out-of-request sessions that commits on success and rolls back on
  error (`permissions` startup replay and `api_tokens` last-used write use it)
  (#523).
- Framework pagination helper (#513): `simple_module_db.PageParams`, `Page` and
  `async paginate(session, stmt, params)` (clamps to the last page, never a
  negative offset, counts through soft-delete/tenant filters), `clamp_page` /
  `total_pages`; `simple_module_hosting.pagination` adds the strict
  `page_params(n)` and clamping `lenient_page_params(n)` dependencies; and a
  `PaginationBar` component in `@simple-module-py/ui` (`ui.pagination.*` keys).
- New `mail` module (`simple_module_mail`) owns outgoing mail: the SMTP/console
  transport, its settings (`/admin/settings/`, package `mail`) and the on-demand
  `mail.mailer` health check behind "Test mailer connection". Modules send through
  `simple_module_core.mail` (`current_mail_sender()` / `resolve_mail_sender(db)`),
  which falls back to logging when no transport is installed (#496).
- Tenant invitations are now emailed (#496). With `background_tasks` installed
  the email goes through the durable outbox (`tenants.send_invitation_email`,
  retried); otherwise it is sent after the request commits. A link is only
  emailed when `public_base_url` is set. The invite API response gains
  `emailed`, and the invite form says whether the link was emailed.
- `captured_mail` pytest fixture in `simple_module_test` records sent mail.
- User directory protocol (#501): `simple_module_core.user_directory`
  (`UserDirectory`, `DirectoryUser`, `DirectoryStats`, `NullUserDirectory`,
  `get_user_directory` / `set_user_directory`). `users` installs
  `UsersDirectory`, `keycloak` installs `KeycloakDirectory` (users who have
  signed in; roles unknown). `audit_log`, `dashboard`, `file_storage`,
  `api_tokens` and `permissions` read users through it instead of importing
  `users.models`, so actor names and search, dashboard tiles and uploader
  names now work under Keycloak instead of querying the empty `users_user`
  table. `get_many` returns an entry for every caller spelling of a known id
  (`parse_user_ids` maps a uuid to all of them). See
  `docs/framework/user-directory.md`.
- Activity feed protocol (#501): `simple_module_core.activity_feed`.
  `audit_log` installs it; the users edit page's *Recent activity* card reads
  it, which removes the `users` ↔ `audit_log` import cycle.

### Changed
- **Behaviour change:** the `simple_module_test` plugin no longer refuses `-n`
  on Postgres: each pytest-xdist worker creates and uses its own database
  (`<db>_gw0`, `<db>_gw1`, ...) and points `SM_TEST_DATABASE_URL` at it, so the
  role needs `CREATEDB`. `make test-py-pg` now runs with
  `-n $(PYTEST_WORKERS) --dist loadgroup` like `make test-py`
  (`PYTEST_WORKERS=0` keeps the old serial run on the named database).
- `simple_module_test` on Postgres builds the schema once per process and, before
  each later test, deletes every row and restarts the sequences instead of
  dropping and re-creating `public` (~0.05 s instead of ~0.25 s per test). A
  direct `reset_schema()` call or any change to the catalog (a test's own
  tables, extensions, constraints) falls back to the full rebuild.
- `create_app` no longer resolves every route's dependencies at build time
  (~0.5 s for the full module set, ~70% of a test's setup): module routers now
  get their prefix from `include_router(prefix=...)`, which skips FastAPI's
  resolving empty-path check (effective paths and the OpenAPI document are
  unchanged), and the route prefix guard and the SPA overlap check read paths
  from FastAPI's include contexts without resolving routes. Outside
  `environment="testing"` the lifespan still resolves all routes at startup,
  so the first requests after boot stay warm. The SQLite and Postgres suites
  run ~45% faster.
- tenants and api_tokens pages call their APIs through the typed client and take
  typed component props (#504). **Behaviour change:** the api_tokens pages no longer
  receive the unused `api_url` prop.
- users, background_tasks, branding, settings, file_storage and the first-run setup
  wizard call their APIs through the typed client (#504), completing the migration.
  **Behaviour change:** failed requests from these pages now show translated error
  toasts (the server's `detail` or a localized fallback) instead of raw or generic
  English text. `make lint` / CI reject raw `fetch(` in shipped `.ts`/`.tsx`
  (`ci-check-no-raw-fetch`, `scripts/check_no_raw_fetch.py`) unless marked
  `// raw-fetch-ok: <reason>`.
- file_storage's public file routes (`/api/file-storage/public/{file_id}` and
  `.../{filename}`) now have distinct OpenAPI operation ids (`file_storage_public_file`,
  `file_storage_public_file_named`); the cosmetic `filename` is a path segment on the
  named route only. Paths and responses are unchanged.
- Typed page props (#505): `@simple-module-py/ui` registers `SharedProps` (now including `i18n`) with
  Inertia, so `usePage().props.auth` is typed, and exports `usePageProps<T>()` for components and
  layouts. Pages take typed component arguments. The `as unknown as` casts in module pages, `packages/ui`
  and `host/client_app` are gone, and `make lint` / CI reject new ones (`ci-check-no-double-cast`)
  unless marked `// cast-ok: <reason>`. `docs/frontend/shared-props.md` and the
  `simple-module-inertia-pages` skill no longer teach the cast.
- **Behaviour change:** bulk and Core DML writes on audited models now produce
  audit entries (actions `bulk_*`), in requests and Celery workers. Statements
  that set only excluded columns (the outbox, `TaskExecution.heartbeat_at`) are
  still not recorded. Opt a statement out with
  `execution_options(sm_audit=False)` (#557).
- **Behaviour change:** `simple_module_db` no longer emits the `entity.created` / `entity.updated` /
  `entity.soft_deleted` log lines for models flagged `__audit_exclude__ = True` (`AuditEntry`,
  `OutboxMessage`, `RetainedLog`), so retained logs cannot re-log their own writes (#537).
- **Behaviour change:** `rate_limit_authenticated` (off by default) now keeps one budget per
  signed-in user instead of one per client IP, so users behind one NAT no longer share it (#529).
- `scripts/bump_version.py` also bumps every `modules/*/package.json`; all
  `package.json` versions are now in lockstep with the Python packages (they were
  0.1.0, keycloak 0.0.0) (#510).
- `users` and `keycloak` register their anonymous login routes with
  `register_public_routes` instead of `AuthProvider.get_public_paths()`, so the
  maintenance gate and `AuthMiddleware` read one mechanism (#515).
- `simple_module_hosting.settings.Settings` is documented as the combined host
  settings type, not a "back-compat shim" (#515).
- `host/client_app` now depends on `@simple-module-py/ui`; `tailwindcss` floor raised to `^4.3.3` to match the installed version (#521).
- `@simple-module-py/ui` now declares `react-hook-form`, which `components/ui/form.tsx` imports (it was only reachable through the host app) (#521).
- Docs: stale example paths in `README.md`, `CLAUDE.md`, the testing overview and the
  quickstart corrected; the historical `docs/perf` note is marked as exempt (#519).
- Bound FastAPI to `>=0.140,<0.157` in framework and module dependencies; a
  contract test guards the route guard's private FastAPI/Starlette APIs (#516).
- Declare and document the optional `file_storage[tasks]` extra for the lockstep
  background-tasks package; document `DurableTransport` as the durable-event
  extension point and verify uploads without background tasks (#502).
- Users, file_storage, background_tasks (executions and outbox), audit_log,
  settings and tenants lists now share the pagination helpers instead of
  per-module copies (#513). Browser view routes (`background_tasks`
  including the outbox page, `file_storage`, `tenants` admin, `users` admin) clamp
  `?page=0`/negative/garbage to page 1 rather than reject; every JSON list API
  (`background_tasks` executions and outbox, `audit_log`, `file_storage`,
  `users` admin) answers 422 for `page` outside 1..1,000,000 and `per_page`
  outside 1..200, where some used to accept `page=0` or an unbounded `per_page`
  or forward a huge page to SQL as an out-of-range offset. The outbox API now
  reports the clamped page when asked past the end. The audit log, executions
  and outbox tables use `PaginationBar`; their private `showing/previous/next`
  locale keys are removed in favour of `ui.pagination.*`.
- One module scaffolder (#509). `make new-module` now calls the CLI's
  `create_module` (`framework_repo=True` overlay) instead of ~980 lines of
  f-string templates in `scripts/_templates_*.py`, which are deleted, so
  `smpy create-module` / `smpy new` and `make new-module` share one set of
  `templates/module/` files. Both now emit `constants.py`, `models.py`,
  `contracts/`, `service.py`, `deps.py`, permission-guarded REST + Inertia
  endpoints, Browse/Create/Edit pages, a menu item with `label_key`,
  `register_permissions`, `locale_dirs` and `locales/en.json` (the CLI sample
  page `Index.tsx` is replaced by `Browse.tsx`). `make new-module` also adds
  the module to the `publish-pypi` matrix and runs `npm install` and
  `make gen-i18n`; a fresh module passes `make lint`. The scaffold tests live in
  `framework/cli/tests/` only.
- `audit_log` and `dashboard` no longer depend on `Users` (meta `depends_on`
  and package dependency); `background_tasks` drops its unused `Users`
  dependency (#501). `api_tokens` moves `Users` to `optional_depends_on` and
  its package depends on `fastapi-users-db-sqlalchemy` instead of
  `simple_module_users`, so a Keycloak install keeps service keys (personal
  tokens are refused there). `permissions` (role pages) still depends on
  `Users`.
- **Behaviour change (#501):** dashboard user figures the auth provider cannot
  give are `null` in `/api/dashboard/stats` and their tile is hidden (with no
  provider, all three; under Keycloak, `users_created_this_month`). Personal
  API tokens are refused for an owner whose roles the directory cannot read
  (Keycloak), as before.
- `audit_log.resolve`: `resolve_actors`, `actor_filter` and `actor_link` take
  the `UserDirectory`; `USER_ENTITY_TYPE` is gone (use the directory's
  `entity_type`). `audit_log.export.stream_csv` takes the directory too.
  `PermissionService` and `ApiTokenService` accept a directory (defaults to
  the null directory). With no directory, the audit Actor search matches the
  term as an exact actor id (#501).
- `file_storage.resolve.resolve_uploader_labels` is now core's
  `resolve_user_labels(directory, db, ids)` (the directory is the first
  argument), and `users.audit.resolve_user_labels` delegates to it (#501).
- `smpy` module catalog: `background_tasks` requires `settings` instead of
  `users` and `dashboard` requires nothing; a test pins that every entry's
  `requires` covers its module's `depends_on` (#501).
- **Behaviour change (#501):** outside development, a module whose
  `depends_on` names a module that is not loaded now refuses the boot with one
  `MissingDependencyError` (an `InvalidModuleError`) listing every
  `(module, dependency)` pair, instead of a warning and a module running
  against tables nobody owns. Development still logs it; `make doctor`
  reports it as the new `SM030` error. Selecting `keycloak` drops `Users`, so
  a Keycloak install must leave out `permissions` (`SM_MODULES_ENABLED`). The outbox worker still sorts leniently.
- New `ModuleMeta.optional_depends_on`: modules to sort after when loaded,
  never required (#501). `users`, `tenants`, `file_storage`,
  `background_tasks`, `site_lock`, `api_tokens` and `keycloak` move their
  ordering-only `Settings` entry there, so the boot order is unchanged and
  the `settings` plugin can still be disabled (#500).
- The module-settings mechanism moved from the `settings` plugin into the
  framework (#500): `register_module_settings` / `ModuleSettingsRegistry` to
  `simple_module_core.module_settings`, hydration (`hydrate_settings`,
  `build_settings`, `OverrideSource`, field helpers) to
  `simple_module_core.settings_hydrate`, secret-field masking to
  `simple_module_core.secret_fields`, and the `Setting` model, its constants,
  the read-only override queries and `hydrate_settings_sync` to
  `simple_module_db.stored_settings`. The table (`settings_setting`) is
  unchanged; no migration. The hosting layer imports these statically instead
  of reaching the plugin through `importlib` strings, and builds its pre-app
  and secret-key SQL from the shared column constants.
- **Behaviour change (#500):** registration and boot-time hydration no longer
  need the `settings` plugin. The registry is created on `app.state` on first
  use, `host` settings are always registered, and the lifespan hydrates from the
  table directly, so module and host settings still come from the DB with the
  plugin disabled (it keeps the admin UI, hot reload and the key/value API).
  The pre-app host read and the generated `SM_SECRET_KEY` are likewise stored
  and read without it; outside development an unreachable database now refuses
  the boot even when the plugin is not installed.
- **Out-of-tree hosts without the `settings` plugin (#500):** the framework now
  always contributes `settings_setting` to the migration metadata, so the next
  `alembic revision --autogenerate` will emit a `create_table` for it. Keep that
  operation (the framework reads the table at boot).
- `make new-module` / `smpy create-module` scaffolds subclass `DbBackedSettings`
  and register through `register_module_settings` instead of assigning
  `app.state.<pkg>` directly (#500).
- SM009 now detects dynamic framework imports of plugin packages, including importlib aliases and fixed f-string package prefixes (#500).
- CI and local lint now share one definition (#508). `make ci-js-typecheck`
  depends on `gen-pages`, so `make lint` works on a fresh clone. New targets
  `ci-check-metadata` (now also runs `check_readmes.py` in CI), `ci-i18n-fresh`
  (in `make lint`), `ci-css-build` and `ci-doctor`; `pr.yml` calls them. CI gains
  a `doctor` job (`make doctor` against a freshly migrated SQLite DB) and a
  separate `postgres-tests.yml` workflow (`make test-py-pg`; nightly, manual and
  path-filtered PRs, not part of `pr-checks`).
- Biome runs with `--error-on-warnings`; the seven unused `type React` imports
  and the useless fragment in `ErrorPage.test.tsx` are removed (#508).
- `uv.lock` is now committed (the ignore rule is gone), keys the CI caches, and
  CI installs with `uv sync --locked` (`UV_SYNC_FLAGS`); `make install` is
  unchanged (#508). The release workflow runs `uv lock` after
  the version bump so the lock follows the lockstep versions.
- **Behaviour change:** the `users` mailer settings (`mailer`, `smtp_*`) moved to
  the `mail` module as `backend` and `smtp_*`; a data migration (`d7b3a9e5c1f2`)
  moves stored values (#496). `simple_module_users` now depends on `simple_module_mail`, and
  the `users.mailer` health check is now `mail.mailer`. The `users.Mailer`
  protocol is unchanged.
- `ty` now checks `invalid-argument-type` and `invalid-assignment` in shipped
  code (tests stay exempt), and the ~150 mypy-style `# type: ignore[...]`
  comments, which suppressed nothing under ty, are gone (#507). Remaining
  third-party false positives carry `# ty: ignore[<rule>]`.
  `settings.registration.register_module_settings` is generic over the settings
  class, so `services_factory` receives the concrete type.
- **Behaviour change (#507):** a tenant resolver that returns a `UUID` (bare,
  in a pair or in `TenantResolution`) now binds its string form; any other
  non-`str` tenant id or source raises `TypeError` instead of flowing into
  tenant filters.
- **Behaviour change (#507):** `UsersSettings.cookie_samesite` only accepts
  `lax`, `strict` or `none` (case-insensitive). Any other stored value is
  dropped with a WARNING and the default `lax` applies.
  The settings editor treats a `Literal[...]` of strings as a string select
  (it was filed under `json` with a free-text box).
- `get_file_storage_service` raises a clear `RuntimeError` when the storage
  backend has not been initialised, instead of building a service around
  `None` (#507).
- `RequiresPermission` raises `simple_module_core.permission_denied.PermissionDenied`
  (an `HTTPException` carrying `.permission`); the 403 handler reads the
  attribute instead of parsing the message (#518). `PERMISSION_DENIED_PREFIX`
  stays importable.
- Settings cross-field validators (background_tasks, file_storage, site_lock,
  users, keycloak) name their related fields, so lenient hydration drops only
  the stored culprit instead of resetting the whole module (#558).
- The tenancy scope walk is about 2× cheaper for statements that pass through
  unchanged (get 26→15 µs, pagination count 83→44 µs) (#559).
- **Behaviour change (#494):** a pre-app settings read that fails (connection,
  query, import error) is no longer treated as a fresh install. Outside
  development and testing the host and the Celery worker refuse to boot with
  `HostSettingsUnavailableError` instead of building with defaults (which
  silently disabled `multi_tenant`). Only a missing settings table falls back
  quietly. Likewise the secret key: an ephemeral key is used only before the
  settings table exists; otherwise boot fails with `SecretKeyUnavailableError`,
  and a blank stored key is replaced atomically.
- **Behaviour change (#495):** the session cookie is `Secure` outside
  development and testing. New `HostSettings.session_cookie_secure`
  (`SM_SESSION_COOKIE_SECURE`); set `SM_TRUSTED_PROXY` behind a TLS terminator,
  and `false` only for installs that serve browsers plain HTTP on purpose.
- **Behaviour change (#498):** with `audit_log` installed, writes made in Celery
  tasks and durable outbox handlers are audited (including `TaskExecution`
  creation and status changes; its heartbeat, timestamps and retry counter are
  excluded, so a heartbeat-only update writes no audit row, and the
  `OutboxMessage` delivery bookkeeping is not audited at all). The audit callback is bound per engine instead of a
  process-global, through the new `simple_module.audit_sinks` entry-point
  group. Worker tests that build a database without the audit table need the
  sink off (see `background_tasks/tests/conftest.py`).
- **Behaviour change (#530):** password-login lockout now holds across workers,
  source IPs and restarts. `users.login_lockout_account_failures` (new, default
  10) failures for one account within `login_rate_limit_window_seconds`, from
  any network, lock it for `login_rate_limit_cooldown_seconds`: every password
  login for it answers 429 with `Retry-After`, the correct password included;
  the failure that trips the lock is itself answered 429. Attempts are counted
  before the password is checked (a correct password gives the slot back), so
  a parallel burst gets no more tries than the threshold.
  `login_rate_limit_failures` (5) attempts from one IP for one username per
  window are admitted. Unknown usernames go through the same rules on the rate
  limit store, so a 429 does not reveal whether an account exists.
  Counters live on `users_user` (a migration adds `failed_login_count`,
  `last_failed_login_at` and `locked_until`) and on the host rate-limit store
  (Redis when `SM_REDIS_URL` is set). The per-worker `LoginRateLimiter` is gone.
  A successful password reset lifts the lock and clears the failure count
  (audited, like an admin unlock).
- **Behaviour change (#530):** `POST /api/users/auth/token` now has the same
  lockout and throttle: 429 while locked; bad credentials are still 401. Its
  email lookup is now case-insensitive, matching the session login.
- **Behaviour change (#530):** the stock fastapi-users auth router is no longer
  mounted, so `/api/users/auth-inner/login` and `/api/users/auth-inner/logout`
  are gone. Use `/api/users/auth/login` and `/api/users/auth/logout`.
- **Behaviour change (#543):** with `allow_signup` off, an OAuth sign-in no
  longer creates an account. It answers 403 `OAUTH_SIGNUP_DISABLED` unless the
  identity is already linked or its email matches an existing account, which
  still link and sign in.
- **Behaviour change (#547):** `users.require_verification` is honoured. With
  it off, no verification email is sent, the register page says so, and
  password login no longer requires a verified email — including for accounts
  registered while it was on. Such accounts stay unverified, and an OAuth
  sign-in whose email matches an unverified password account is refused with
  403 `OAUTH_ACCOUNT_NOT_VERIFIED` instead of linking to it (an account already
  linked to that OAuth identity still signs in). With it on,
  `POST /api/users/auth/token` now refuses an unverified account with 400
  `LOGIN_USER_NOT_VERIFIED`, as the session login already did; it used to mint
  bearer tokens for one.
- **Behaviour change (#544):** `file_storage` callers without
  `file_storage.manage` (granted to admins and to `tenant:admin`/`tenant:owner`)
  see, download, change and delete only files they uploaded; anyone else's
  file is a 404. Files with no recorded uploader are visible to managers only.
- **Behaviour change (#545):** `file_storage` serves a stored type inline only
  from an allow-list (raster images, PDF, JSON/GeoJSON, plain text, CSV, opaque
  binaries, audio/video/font). Everything else, any `*+xml` and any malformed
  value included, is a sandboxed attachment.
- `POST /api/users/auth/token` returns `token_type="Bearer"`, and every bearer
  resolver (users, keycloak, api_tokens) accepts the scheme in any case (#533).
- **Behaviour change (#486):** for settings classes that read the environment
  (today `background_tasks`, `SM_BG_TASKS_*`), an env var now beats a value
  stored from the admin UI, and `SM_REDIS_URL` beats a stored broker/result
  backend. Saving a field the environment sets returns a 422 on that field.
- **Behaviour change (#488):** self-registered users now get the standard
  `user` role; OAuth-provisioned users get it only while `allow_signup` is on.
  A new data migration (`b5018b617142`) seeds the role on **fresh installs
  only** (no rows in `users_user`), so a role an admin deleted is never brought
  back. On an existing install without a `user` role, signups still get no
  role and a warning is logged — create the role in Admin → Roles to opt in.
- **Contract change (#489):** `StorageBackend.presigned_get_url` takes
  keyword-only `content_disposition` / `content_type`.
- **Behaviour change (#456):** the OpenAPI schema moved from `/openapi.json` to
  `/api/openapi.json`, and is no longer served outside development unless
  `openapi_public` (`SM_OPENAPI_PUBLIC`) is on. The bare `/openapi.json` was
  previously served, and anonymous, in production.

### Fixed
- Background task stuck sweeps and retention purges now use DB-backed settings so admin edits apply instead of reading only environment variables (#565).
- User directory follow-ups (#501): `audit_log` installs its activity feed in
  `on_startup` (cleared on shutdown) instead of `register_settings`, which
  tripped `SM012`; `resolve_user_labels` omits users whose label is empty so
  callers show the stored id; the `users` and `keycloak` directories compute
  their stats in one query instead of two or three.

### Deprecated
- `AuthProvider.get_public_paths()` is no longer part of the `AuthProvider`
  protocol; third-party providers that still define it keep working with a
  `DeprecationWarning`. Removed in 0.1.0 (#515).
- Every existing shim now has an enforced removal release of 0.1.0 (#515):
  `host/routes_legacy.py`, `settings.registration` / `settings.module_registry` /
  `settings.hydrate`, `props.lazy()` and the one-argument `register_event_handlers`
  form (which now warns).
- `settings.registration`, `settings.module_registry` and `settings.hydrate`
  re-export the framework objects above and emit a `DeprecationWarning`;
  `settings.models.Setting`, `settings._secrets` and the moved names in
  `settings.store` / `settings.constants` re-export them silently (the same
  objects, never a second `Setting` mapping). Removal no earlier than 0.1.0
  (#500).

### Added
- `TenantDeleted` event and `TenantService.delete_tenant` (#491). No endpoint
  yet: what deleting a tenant means for other modules' rows is still open.
- `simple_module_test.wait_for` / `wait_for_sync`; `make ci-check-test-sleeps`
  flags unmarked fixed sleeps in tests (#512).
- `scripts/check_metadata.py` asserts the ty `extra-paths` and pytest
  `testpaths` lists match the packages on disk, in `make lint` and CI (#520).
- Tests for the api_tokens, feature_flags and background_tasks pages,
  `tenants/shared_props.py` and `file_storage/upload_guards.py` (#514).
- `PATCH /api/users/admin/{id}/unlock` lifts a login lockout early (audited).
  `UserListItem` carries `locked_until`; the users list shows a "locked" badge
  and the edit page a "Locked until" row with an Unlock action (#530).
- `app.state.sm.rate_limit_store` exposes the host's rate-limit store to
  modules. `WindowStore` gains `peek()` (read without counting), `reset()` and
  `hit(..., sliding=True)` (#530).
- Durable event delivery (#459). `bus.subscribe_durable(EventType, handler,
  name=...)` and `await bus.publish_durable(event, db)` in
  `simple_module_core.events`; handlers are called as
  `await handler(event, ctx: DurableContext)`. `background_tasks` installs the
  transport: an outbox table (`background_tasks_outbox`, **migration**
  `e878882924e7`) written in the publisher's transaction, a post-commit
  `background_tasks.dispatch_outbox` task, and a 30 s beat sweep
  (`background_tasks.sweep_outbox`) for crashes between commit and publish.
  At-least-once delivery with exponential backoff (10 s doubling, 1 h cap);
  writes through `ctx.db` commit with the delivery mark and land exactly once
  (a handler committing `ctx.db` itself is refused with `HandlerCommitError`);
  other side effects are at-least-once. Handlers run in the scope recorded at
  publish (`scope`: the publisher's tenant; `all_tenants()` for a publish made
  inside `all_tenants()`; no tenant — strict — for one made with none bound),
  with a timeout inside the lease, and
  may publish durably themselves, in a worker too. Timestamps come from the
  database clock. Rows go `dead` after `outbox_max_attempts` (8); an unknown
  handler (rolling deploy) is retried like a failure. New admin page
  `/admin/background-tasks/outbox` (retry dead, discard) and API under
  `/api/background_tasks/admin/outbox`. New settings `outbox_max_attempts`,
  `outbox_sweep_interval_seconds`, `outbox_lease_seconds`,
  `outbox_handler_timeout_seconds`. Delivered rows are
  purged after `retention_days`. Without background_tasks, `publish_durable`
  raises `DurableDeliveryUnavailable`; `publish` / `publish_nowait` are unchanged.
  New `simple_module_db.no_tenant()` context: no tenant bound and outside any
  `all_tenants()`.
- **New `api_tokens` module** (#455): personal access tokens (`smpat_…`) and
  service API keys (`smsk_…`). Only `sha256(token)` is stored and the secret
  is shown once; a token is resolved by one indexed lookup per request (no
  cache), so a revoke applies on the next request. Every token carries scopes
  that cap the principal's permissions on top of the owner's live grants (an
  admin's token is worth its scopes only). Service keys get roles chosen at
  creation (never `admin`); every token is pinned to the tenant it was created
  in (a PAT only while its owner is still a member). Self-service page at
  `/api-tokens/` (user menu), admin screen at `/admin/api-tokens/`; tokens can
  only be managed from a cookie session, with `RequiresCsrf`. New PyPI package
  `simple_module_api_tokens`; not added to the `smpy new` scaffold. Needs a
  migration (`branch_labels = ("api_tokens",)`).
- `UserContext` gains `auth_kind` (`"session"` by default; `"pat"` /
  `"service"` for tokens) and `scopes` (`None` = uncapped), carried through
  `from_user`, `to_session_dict` and `from_session_dict`. `auth.contracts.tokens`
  holds the kinds and the `smpat_` / `smsk_` prefixes.
- `simple_module_hosting.permissions.apply_scope_cap` and
  `simple_module_core.permissions.is_admin_principal`. A role-only admin gate
  should use `is_admin_principal(user)`, which is `False` for any token.
- `simple_module_hosting.token_guard` (#455): an app-wide dependency that
  refuses an API token (403) on every route without a permission gate
  (`RequiresPermission` / `require_permission`) and on every page; a public
  route serves it as anonymous. `TokenAllowed()` opts a route in explicitly.
  Sessions and provider bearer tokens are unaffected. **Behaviour change** for
  any module that relied on a token reaching an ungated route: gate it with a
  permission, or mark it `TokenAllowed`.
- `auth.contracts.tokens.AUTH_KIND_BEARER`: a `users` access token or Keycloak
  JWT now reports `auth_kind == "bearer"` (was `"session"`). Same rights; it
  only stops such credentials from managing API tokens.
- Resumable multipart uploads for `file_storage` (#454): `POST /api/file-storage/uploads`
  sessions with presigned S3 part URLs (or relayed parts on the filesystem backend),
  4-way parallel parts with retry and `localStorage` resume in the Files page,
  `s3_public_endpoint_url`, CSP `connect-src` for the S3 origin, and an hourly
  `file_storage.reap_stale_uploads` janitor (with `background_tasks`). Sessions count
  against the quota and the assembled size is re-verified at completion. Migration
  `a659221c464b` adds `file_storage_upload_session`.
- background_tasks Celery config (#447, #448, #450): a module can ship a light
  `task_config.py` (`TASK_ROUTES`, `QUEUES`, `BEAT_SCHEDULE`) read without
  importing `tasks.py`; `task_routes_override` re-routes tasks at runtime and the
  Workers page lists the effective routes. New restart-required settings:
  `visibility_timeout_seconds`, `worker_max_tasks_per_child`,
  `worker_max_memory_per_child_kb`, `task_reject_on_worker_lost`,
  `task_soft_time_limit`, `task_time_limit`, `worker_concurrency`; raw Celery conf goes in the environment-only
  `SM_BG_TASKS_CELERY_OVERRIDES` (serializer/import/code-loading keys refused). `SM_BG_TASKS_WORKER_QUEUES` / `_INCLUDE_MODULES` / `_EXCLUDE_MODULES`
  (comma-separated, environment only, never DB-backed; `SM_BG_TASKS_WORKER_QUEUES=a,b`) limit which modules' `tasks.py` a process
  imports (autodiscovery and the eager beat import); `make worker` passes `-Q`.
  `make doctor` warns (`SM028`) on a top-level heavy import in `tasks.py`.
- OpenAPI export (#456): `smpy openapi export [--out] [--module]` / `make openapi`
  write the `/api/**` schema without starting a server; operationIds are
  `<module>_<function>`; view routes are excluded; new host settings
  `api_title`, `api_version`, `api_description`, `openapi_public`. See
  `docs/guide/openapi-clients.md` for hey-api and Dart CI recipes.
- Postgres extensions and column types (#458): `ModuleBase.db_extensions()`
  declares the extensions a module needs (`["ltree"]`); `ensure_db_extensions`
  runs from `env.py` (host and scaffold) before the revisions, emitting
  `CREATE EXTENSION IF NOT EXISTS` (also in offline SQL) and raising
  `UnsupportedDatabaseError` on SQLite. `simple_module_db.types.LTree` and
  `TSVector` are native on Postgres and `TEXT` on SQLite; autogenerate renders
  them with the right import. New doctor code `SM029`, and a `postgres` pytest
  marker (skipped unless `SM_TEST_DATABASE_URL` is Postgres). The Postgres test
  fixtures re-create declared extensions after each schema reset. No migration.
- `from background_tasks import heartbeat` (#451): a long-running task calls
  `heartbeat()` to refresh `heartbeat_at` (throttled to one write per 30 s; a
  no-op outside a task). `@shared_task(..., stuck_after=<seconds>)` sets a
  per-task stuck threshold that the sweep honours ahead of
  `SM_BG_TASKS_STUCK_AFTER_SECONDS`. No migration.
- `from background_tasks import enqueue_after_commit` (#452): publishes a task
  only once the caller's transaction commits (nothing on rollback), and
  returns the reserved task id so a row can name it up front.
- HTTP `Range` support on file downloads (#453): single ranges answer `206`
  (`416` when unsatisfiable, multi-range falls back to `200`), honouring
  `If-Range`. Storage backends gain `get_range(key, start, end)` (inclusive
  end); a third-party backend without it keeps serving full `200`s.
- `smpy host gen-i18n` and a scaffold `make gen-i18n` target (#449).
- **Host override layer for module copy** (#415). A host ships
  `host/locales/overrides/<lang>.json` (nested or flat dotted keys) and it is
  applied after every module, framework and host catalog, so the server-side
  `Translator`, menus and Inertia props all see it. An override only replaces an
  existing key: an unknown key is skipped with a warning and reported by
  `make doctor`. Admin-only keys stay admin-only.
- **Public tenancy API** (#418): `simple_module_hosting.tenancy` exposes
  `tenancy_mode(app)`, `single_tenant_id(app)`, `require_tenant(...)` (binds
  the single-tenant id, or the request's tenant else `on_missing`) and
  `tenant_vary(request)`; `TenancyMode` lives in `simple_module_core.tenancy`.
  Modules no longer need to read the middleware stack.
- `NativeSelect` takes a `wrapperClassName` for sizing the control (#421).
  `className` still targets the `<select>`.
- **The `/setup` wizard ships with the framework** (#351). Since 0.0.33
  `SetupMiddleware` redirected a fresh install to `/setup`, but the route and
  page lived only in this repository's unpublished host, so any other host got
  `/` → `/setup` → 404. `create_app` now mounts the wizard
  (`simple_module_hosting.setup_wizard`) and `gen-pages` registers its page
  (`Setup/Wizard`) from the wheel; a host needs no setup code and should delete
  any copy it carries. Steps complete from the browser through a new
  `SetupStep.action` (`SetupAction` / `SetupField` in `simple_module_core`),
  POSTed to `/setup/steps/<id>` with the session CSRF token. An action runs only
  while its own step is pending (409 otherwise); `users` ships the
  first-administrator action, which re-checks under a database lock inside the
  inserting transaction so concurrent requests create one superuser. Required
  steps without an action are logged at boot. The old host-only
  `/setup/administrator`, `/setup/migrations` and the UI-less
  `/setup/site-basics` endpoints are gone.
- **Postgres test runs** (#343) — `SM_TEST_DATABASE_URL` points the
  `simple_module_test` fixtures at Postgres, and `make test-py-pg` runs the
  whole Python suite there. The schema is reset once per test, so `app` and
  `db_session` see each other's rows as they would in production.
- **`tenants` module** — SaaS organisations: tenants, many-to-many memberships
  with per-tenant roles (`owner`/`admin`/`member`, surfaced as `tenant:<role>`
  on the active tenant only), email-bound invitations, platform suspend /
  reactivate, and the membership-validated tenant resolver. Ships the seams a
  billing module needs: an `EntitlementProvider` on
  `app.state.tenants.entitlements` (seat limits enforced, HTTP 402), lifecycle
  via `TenantService.set_status`, and after-commit domain events. See
  [docs/framework/multi-tenancy.md](docs/framework/multi-tenancy.md).
- `simple_module_db.tenant_context()` / `all_tenants()` and the
  `all_tenants=True` execution option, for acting as one tenant — or
  deliberately across tenants — outside a request.
- `TenantMiddleware` consults `app.state.tenant_resolver` when a module
  registers one.
- `background_tasks` carries the enqueuing request's tenant into the Celery
  task and restores it around the task body.
- Doctor check `SM024`: a unique key on a `MultiTenantMixin` table that omits
  `tenant_id`.

- `InvalidationBus` — a framework-level cache-invalidation channel any module can
  publish on (`ModuleBase.register_invalidations`, `app.state.sm.invalidation`).
  In-process by default; `background_tasks` installs a Redis pub/sub transport on
  the connection it already configures, so a write drops the matching entry in
  *every* worker instead of only the one that performed it.
  Turn it off with `SM_BG_TASKS_BROADCAST_INVALIDATIONS=false`; rename the channel
  with `SM_BG_TASKS_INVALIDATION_CHANNEL` for every app on a shared Redis server
  (pub/sub ignores the database index, so DB 4 vs DB 5 does not isolate it).
  See [docs/framework/invalidation.md](docs/framework/invalidation.md) (GH #318).
- `users` publishes its `session_version` bump on that bus, so "sign out
  everywhere" and a password change stop being honoured across every worker at
  once rather than after each worker's `users.session_version_cache_ttl_seconds`
  window. The TTL now bounds a *dropped* message rather than every cross-worker
  revocation; installs without a reachable Redis keep the previous behaviour.
- Request-scoped database sessions now expose `session.on_commit(callback)` for
  synchronous or asynchronous cache refreshes and other derived state. The
  framework invokes callbacks only after a successful commit and discards them
  on rollback or commit failure.
- Every `smpy new` scaffold now ships Docker assets by default: a multi-stage
  `docker/host.Dockerfile` (uv + Node builder that runs `gen-pages` before the
  Vite build, slim non-root runtime that applies migrations on start), a
  `docker-compose.yml` matched to the `--db` choice (`app` on a SQLite named
  volume, or `postgres` + `app` — migration histories are dialect-frozen at
  autogenerate time, so containers run the same DB the migrations were
  generated against), plus `redis`/`worker`/`beat` reusing the app image when
  `background_tasks` is selected, a `.dockerignore`, and `make docker-up` /
  `docker-build` / `docker-down` targets. Previously Docker files only
  appeared with `background_tasks`, and their frontend stage couldn't build
  real apps (no `gen-pages` step). The separate `worker.Dockerfile` is gone;
  worker/beat run the same image with a celery command. `smpy new` also
  generates real `SM_USERS_*_TOKEN_SECRET` values into `.env.example` so the
  production-mode containers pass `UsersSettings` boot validation.

### Changed
- The `users` and `keycloak` auth providers return `None` at once for a bearer
  value with an `api_tokens` prefix instead of looking it up (#455), leaving it
  to the principal resolver chain.
- `require_permission` (auth) skips its admin-role shortcut, and
  `resolve_principal_permissions` / `resolved_permissions_for` cap the set,
  when the principal carries `scopes`. The `/admin` index, the Doctor page and
  the maintenance bypass no longer admit an admin's token on the role alone.
- The `tenants` resolver binds a service principal to its pinned tenant and
  ignores the tenant header and subdomain for it.
- `make new-module`: the scaffolded `tsconfig.json` no longer sets `baseUrl`
  (removed in TypeScript 6), `views.py` imports `InertiaResponse` from
  `simple_module_inertia`, and `package.json` peers `@inertiajs/react` `^3.7.0`.
- `StoredFile.checksum_sha256` / `StoredFileOut.checksum_sha256` are now nullable (#454):
  files uploaded through the multipart flow have no checksum until
  `file_storage.compute_checksum` runs, and `ETag`s fall back to id + size.
- **Dashboard stats are admin-only on single-tenant installs too** (#464).
  `dashboard.view` was mapped to the ordinary `user` role when
  `multi_tenant` was off, so any self-registered account could read user
  counts and system info. Only `admin` holds it now; grant it to another role
  in the role editor to restore the old behaviour. `/dashboard/` still renders
  for everyone, without the stats.
- **Error-page copy moved from `host.error.*` to `ui.error_page.*`** (#475),
  shipped with `simple_module_hosting`'s `ui` catalog so scaffolded apps get
  it. A host that overrides `host.error.*` in
  `host/locales/overrides/<lang>.json` must rename those keys.
- An anonymous request to a path that matches no route now gets the 404 page
  instead of a redirect to sign-in (#473). Every path that matches a route is
  gated exactly as before.
- `TenantMiddleware` now varies on `Cookie` when the tenant came from the
  session, and on `Cookie, Authorization` when it came from an authentication
  claim, so a shared cache can no longer serve one tenant's response to another
  (#418).
- **Tenant isolation fails closed.** With `multi_tenant` on, a query, bulk
  `update()`/`delete()` or insert on a `MultiTenantMixin` model with no tenant
  context raises `TenantIsolationError` instead of reading or writing every
  tenant's rows. ORM `update()`/`delete()` are now tenant-scoped too; they were
  not before.
- Changing a row's `tenant_id` is refused whether or not a tenant is bound
  (it used to be checked only inside a tenant context); only an `all_tenants()`
  block may move a row between tenants.
- Tenant rules now cover every ORM write path, not only `session.add`: an
  ORM `insert(Model)` (bulk or `.values()`) is stamped with the bound tenant
  and refused for a different one (#357); `update(Model).values(tenant_id=…)`
  is refused; a flush that writes or deletes an object belonging to another
  tenant (e.g. one returned from the identity map after a `tenant_context`
  switch) is refused.
- `tenant_context()` nested in `all_tenants()` now scopes its block; it used
  to be ignored there, so a per-tenant loop inside a platform job ran
  unscoped.
- Strict mode is held per engine, so a second `DatabaseState` in the process
  no longer switches it off for the first. The Celery worker's session gets the
  tenant listeners and the host's `multi_tenant` setting too (#371).
- New `MissingTenantError` (a `TenantIsolationError`) for "no tenant bound".
- Tenant and soft-delete criteria reach join targets, subqueries (including a
  bare Core `exists().where(...)`), `count().select_from()` and top-level Core
  statements on `Model.__table__` (#332). **Behaviour change:** a join or count
  over a soft-deletable model now excludes trashed rows, as a plain `select`
  already did; `include_deleted=True` still reveals them.
- `HostSettings.default_tenant`: single-tenant hosts run mixin tables as one
  tenant (#359). `bind_current_tenant(fn)` carries the tenant into work a
  module defers past the request (#364). The `tenants` module resolves a
  tenant from the subdomain (`subdomain_base`), anonymous visitors included
  (#363).
- **Request-path performance** (Postgres load test,
  [docs/perf/2026-10-08-postgres-loadtest.md](docs/perf/2026-10-08-postgres-loadtest.md)).
  Route matching skips any included router whose routes cannot match the path:
  FastAPI ≥ 0.140 regex-tested nearly all ~190 routes per request, ~30% of a
  cheap request's CPU (`/health` 1.98 → 1.46 ms). The guards are built at
  startup, which also takes FastAPI's lazy per-route build off the first
  request after boot (360 → 32 ms). GZip runs at level 5 instead of 9: about
  1% larger output for 2.4× less CPU. Trivial sync FastAPI dependencies
  (`get_permission_registry`, `get_feature_flag_registry`, the `file_storage`,
  `tenants` and `users` accessors) are now `async`, so they no longer
  take a threadpool round-trip. `/admin/users` counts its status cards in one
  query instead of three.
- `SetupMiddleware` refreshes its cached verdict single-flight. When the 5 s
  TTL lapsed under load, every in-flight request ran the setup steps itself,
  each checking out a pooled connection. Behind a saturated pool those
  checkouts queued and fed `QueuePool limit … reached` timeouts. The expired
  *complete* verdict now keeps answering while one refresh runs.

### Security
- An ORM select that reads a raw `Model.__table__` (or an `aliased()` entity's
  table) only in its WHERE clause now gets the tenant filter, and strict mode
  refuses it without a tenant; such a select could read another tenant's link
  rows (#559, extends #506).
- Tenant and soft-delete filters now cover Core statements that used to leak
  other tenants' or deleted rows (#506): outer and FULL joins over
  `Model.__table__`, table aliases, subqueries, CTEs, scalar/correlated
  subqueries, `exists()` over joins or in ON clauses, `union`/`intersect`/
  `except`, tables joined into UPDATE/DELETE, and `insert().from_select()`
  sources. Raw `text()` SQL remains unfiltered by design.
- `smpy new` no longer writes generated secrets into the committed
  `.env.example` (#441). `SM_SECRET_KEY` and the users token secrets go to a
  gitignored `.env` (created if absent; an existing one only gains missing
  keys), and `.env.example` keeps `# KEY=` placeholders. Apps scaffolded
  earlier should rotate those secrets if `.env.example` was committed.
- The scaffold's `docker-compose.yml` no longer publishes Postgres on
  `0.0.0.0:5432` with `postgres`/`postgres` while the app runs in production
  mode (#444). The password comes from `POSTGRES_PASSWORD` (generated into
  `.env`; compose refuses to start without it), and Postgres and Redis bind
  `127.0.0.1` only.
- The tenant header (`tenant_header`) is no longer honoured for an
  authenticated user without a tenant of their own: such a user could name any
  tenant. On the legacy path it applies to anonymous requests only; with the
  `tenants` resolver it selects among the user's own memberships.

### Fixed
- A stored host setting that parses but fails validation (or an unrecognised
  boolean like `"tru"`) is dropped with a WARNING instead of crashing boot or
  reading as false (#497); one failing module settings read no longer resets
  that module or poisons the others' reads.
- Every `HostSettings` field `create_app` reads is marked restart-required, so
  the settings editor says so (#499).
- An established install whose setup check raises no longer drops into the
  first-run wizard.
- The admin mobile sidebar drawer closes on Escape, traps focus and is a
  labelled dialog while open (#554).
- Docs describe the real migration graph (two roots, four heads, inherited
  labels), pinned by a test (#503).
- `file_storage` browse page: a caller without `file_storage.manage` sees their
  own usage and no tenant quota, instead of the tenant-wide total; the
  authenticated download now carries the same sandbox CSP as public serving.
- Settings editor: saving a field's default (clearing an optional field
  included) removes its override row instead of storing it, so the field
  reads "default" again; a field's validation error sits on its own row below
  the control instead of wrapping beside it.
- A runtime permission source that raises is no longer cached as empty until
  invalidated: it contributes nothing for 30 seconds (one logged traceback),
  then is retried; `invalidate_source` retries it at once (#517).
- `background_tasks`: a prefork Celery child no longer reuses the sync engine
  (and Postgres connections) built in the parent (#532).
- Settings validation: `file_storage.quota_bytes` must be positive (and at most
  2^53-1), and `background_tasks.task_time_limit` must exceed
  `task_soft_time_limit` when both are set (#548). With the hard limit set by
  env, an offending stored soft limit is dropped (and logged) at boot instead
  of discarding every background_tasks override and stopping the worker.
- Settings editor: list/dict fields are edited and stored as JSON, and
  `X | None` fields as their real type with empty meaning unset (#487).
  Secrets inside such fields are stored intact, and any field declared with
  `SecretStr`/`SecretBytes` is masked on every read path whatever its name.
- Module settings classes without an `env_prefix` are no longer pinned by
  unrelated bare env vars (`HOME`, `USER`, ...) (#486).
- S3 presigned downloads keep the original filename and content type, and the
  streamed download no longer 500s on a non-Latin-1 filename (#489).
- The scaffolded `run_worker.py` hydrates DB-backed `background_tasks`
  settings like the repo's own worker, via
  `background_tasks.runner.build_runner_celery()` (#490).
- A failing verification email no longer leaves a new signup without its role
  (#488).
- The Celery worker/beat process now hydrates DB-backed `background_tasks`
  settings at boot (it used to read the environment only, so admin edits reached
  the web process but never the worker).
- `enqueue_after_commit` from a request that writes nothing else no longer loses
  the publish to a read-only rollback; a retry whose send fails after commit is
  marked `failed` instead of left `pending`; a sub-second `stuck_after` no longer
  truncates to 0; a `416` response no longer carries `Cache-Control`.
- `POST /i18n/set-locale` is mounted by `create_app` (#462), so the language
  switcher works in scaffolded apps instead of posting to a 404.
- The Register page shows field-level errors (weak password, existing
  account, invalid email) under the right field, translated, and blocks
  submit until the password meets the server's policy (#465).
- Auth screens drop the framework "python" caption once branding sets an app
  name, and only mention Keycloak SSO when Keycloak is installed (#466).
- `@simple-module-py/ui` loads `@tailwindcss/typography`, so `prose` content
  (e.g. markdown widgets) is styled in scaffolded hosts (#474).
- Scaffolded apps render the real Error page (layout, per-status copy,
  sign-in link, correlation id) instead of a bare "Something went wrong"
  (#475).
- Timezone-aware timestamp columns read back aware on SQLite (#468). Columns
  declared `sa_type=DateTime(timezone=True)` (the `AuditMixin`/`SoftDeleteMixin`
  timestamps, audit log, users, permissions, tenant invitations) came back
  naive, so the API sent them with no offset and browsers showed UTC as local
  time. New `simple_module_db.AwareDateTime` replaces that column type; it
  migrates as `sa.DateTime(timezone=True)`, so no schema change.
- Background-task Retry sends one request per execution while one is in
  flight (#467); a burst of confirm clicks no longer queues duplicate retries.
- The background-tasks list shows its plain empty state when no executions
  exist at all, instead of claiming some exist outside the search (#469).
- Deleting files another tab already deleted says so, instead of a success
  toast reading "0 files deleted" (#470).
- `smpy`'s workspace-member hint prints `./modules/...` for a module inside
  the host directory, so the suggested `smpy add` reads it as a path, not a
  PyPI name (#471).
- Scaffolded compose apps require a URL-safe `POSTGRES_PASSWORD`: compose puts
  it unencoded into `SM_DATABASE_URL`, so `make docker-up` now refuses other
  characters with a clear message (#472).
- `S3Backend.get` streams objects in 64 KiB reads instead of buffering the
  whole object in memory (#453). It is now awaited like the filesystem
  backend, which also fixes S3 thumbnails and the streamed public-file path
  (they raised `TypeError`), and a missing object answers `404`, not `500`.
- Admin task retries publish to the broker only after the new
  `TaskExecution` rows commit (#452); a rolled-back request no longer leaves a
  queued task with no execution row.
- `POST /api/users/auth/token` persists the upgraded password hash, as the
  browser login already did (#457), so bcrypt hashes imported from another
  system migrate to Argon2 on API/mobile sign-in too.
- Scaffolded apps regenerate `keys.generated.ts` in development (#449): when
  `packages/i18n/src` is absent the host writes into the installed
  `@simple-module-py/i18n` package, merging the keys it already ships.
- Scaffolded `make kill` stops only this app's ports (`API_PORT`, and
  `VITE_PORT` read from `SM_VITE_DEV_URL`) instead of `pkill`-ing every
  uvicorn and vite on the machine, vitest runs included (#461).
- `render_item` renders sqlmodel>=0.0.48's `UTCDateTime` as
  `sa.DateTime(timezone=True)` and adds `import sqlmodel` for any other
  sqlmodel type, so an initial autogenerate no longer emits a migration that
  dies with `NameError: name 'sqlmodel' is not defined` (#440).
- `smpy add <path>` for a module inside the host's uv workspace writes
  `{ workspace = true }` and an unpinned dependency instead of a path source uv
  rejects (#442). A relative path missing under `--path` falls back to the cwd,
  and `smpy create-module` inside a workspace prints the `smpy add` command.
- Scaffold hygiene (#443): templates name the `smpy` CLI (not `sm`), `uv.lock`
  is committed rather than gitignored, and the Postgres database name is
  snake_case (`demo_app`, not `demo-app`).
- Scaffolded dev groups floor `playwright>=1.45`; without it uv resolved
  playwright 1.18 and every `pytest` run failed at plugin load (#445).
- `/admin/background-tasks` returned 500 on Postgres (#413): `TaskExecution`'s
  timestamps were declared naive although the columns are `timestamptz` since
  `e5f2a8c1d7b3`. This was already fixed on `main` by #406 (unreleased since
  v0.0.35); this branch only pins it with tests. No migration.
- Sign-in aside footer text met only 2.7:1 contrast; `--color-dark-text-subtle`
  is lighter and clears WCAG AA (#414).
- Only top-level navigations record the post-login target (#416): a favicon,
  script, image or `fetch()` hitting an unauthenticated route no longer
  overwrites it. Navigations and Inertia visits record the target as before;
  requests that carry no fetch metadata keep the old behaviour.
- The tenant filter no longer turns an outer join into an inner join when the
  joined table is only referenced inside a function such as
  `func.count(Child.id)` (#417), whether it joins the entity or a relationship
  path (`.outerjoin(Parent.children)`, with or without `of_type`). A raw-table
  target or a `secondary` relationship stays filtered in `WHERE`, so this never
  leaks another tenant's rows.
- `attach_session_listeners` (simple_module_db) now marks each session class it
  wires instead of asking SQLAlchemy's `event.contains`, which keys on `id()`.
  A new session class that reused the id of a garbage-collected one was treated
  as already wired and got no tenant filter, soft-delete filter or write
  markers, so tenant isolation failed open. A single-app worker process was not
  affected; any process that builds more than one app or DatabaseState and
  drops an earlier one was (the test suite, scripts, embedders).
- `gen-pages` emits `@source` lines for subdirectories of wheel modules (#419);
  uv's `.venv/.gitignore` made Tailwind skip them, so their utility classes
  were missing from the built CSS.
- Brand foreground ink follows the brand colour (#420): `deriveBrandRamp` sets
  `--primary-foreground` and `--sidebar-primary-foreground` by WCAG contrast
  (white or dark ink), so buttons and the active sidebar row stay legible on a
  light brand colour; the logo badge initial stays white on the ramp gradient.
- Admin screens (#422): `/admin/users/` has a document title, `/admin/settings/`
  has a visible `<h1>`, and error pages under `/admin` for a signed-in admin
  render inside the admin shell.
- `TenantMiddleware` merges every `Vary` response line and leaves a `Vary: *`
  response untouched (#423), and `tenant_source` is `None` whenever no tenant is
  bound (#424).
- Public pages no longer reload the whole document when a visitor clicks a link
  in authored content. A simple_module app is client-rendered — the root
  template ships `<div id="app"></div>` empty — so a navigation that creates a
  new document paints a blank white body until the bundle has booted. Admin
  screens were never affected because the shell navigates with Inertia's
  `<Link>`, but pagebuilder widgets and their markdown/rich-text fields render
  author-entered URLs as plain `<a href>`, and there is no component to swap for
  a `<Link>` when the anchor comes out of a markdown parser. A downstream site
  measured ~330ms of blank viewport per click on a throttled connection.
  `@simple-module-py/ui` now exports `startSpaLinkInterception()`, a delegated
  click handler that routes same-origin page links through Inertia whatever
  produced the anchor; the `smpy new` app template calls it. It deliberately
  leaves alone anything Inertia cannot render — other origins, non-http schemes,
  paths that look like a file, in-page anchors, `download`/`target`/
  `rel="external"`/`data-native-link`, and anchors inside a Puck editor surface
  — and falls back to a hard navigation if a visit returns without an
  `x-inertia` header, so a media download can never be replaced by an error
  modal. **Existing apps must add the one-line call to their own
  `host/client_app/app.tsx`**, which is scaffold output and so is not upgraded
  for them.
- `smpy gen-pages` now emits module stylesheet `@import` lines as **absolute
  paths** instead of `#module/<pkg>` alias specifiers. The alias only resolved
  if the host's `vite.config.ts` defined a matching `resolve.alias` — but that
  file is scaffold output, written into an app once and then owned and edited
  there, so it is versioned independently of these Python packages. Upgrading
  `simple_module_*` 0.0.26 → 0.0.27 therefore broke `vite build` in every app
  scaffolded earlier, failing with `Can't resolve '#module/<pkg>/styles.css'` —
  naming a specifier that appears nowhere in the app's own sources.

  `modules.generated.css` is now self-contained: it resolves under any
  `vite.config.ts`, with no alias configured at all, exactly as the `@source`
  lines in the same file already did. **No host action is required** — upgrade
  and re-run `gen-pages`. The scaffold template still defines the
  `#module/<pkg>` alias for hand-written imports, but nothing generated depends
  on it any more (GH issue #253).

### Added
- A module can now import another module's TS/TSX by npm package name:
  `import x from '@simple-module-py/pagebuilder/components/blockRegistry'`.
  Nothing in Node's own resolution made this work — a wheel-installed module is
  not an npm workspace member, so it never lands in `node_modules` at all;
  a workspace member *is* symlinked, but onto the source-tree module root, one
  level above the Python package, so subpaths landed somewhere nonexistent.

  `gen-pages` now records each module's `npm_name` in `modules.assets.json`,
  and the host aliases it onto the module's **Python package directory**. That
  anchor is forced, not chosen: a wheel ships `site-packages/<pkg>/**` and
  nothing above it, so the module root does not survive installation and the
  package directory is the only anchor both layouts share. The practical
  consequence is that the subpath is relative to the *package*:

  ```tsx
  import x from '@simple-module-py/foo/components/Widget';      // ✅ both layouts
  import x from '@simple-module-py/foo/foo/components/Widget';  // ❌ workspace-only
  ```

  If you previously hand-rolled this alias against the module root, drop the
  duplicated path segment. **Existing hosts need a `vite.config.ts` change** —
  unlike the CSS fix above, the import lives in module source rather than a
  generated file, so it cannot be made self-contained. In the loop over
  `modules.assets.json` entries, add:

  ```ts
  if (entry.npm_name) {
    moduleAliases.push({ find: entry.npm_name, replacement: entry.package });
  }
  ```

  and skip those names when collecting `optimizeDeps.include` — they resolve to
  source directories, not to pre-bundlable packages (GH issue #253).

## [0.0.27] — 2026-08-06

### Known issue
- Fixed in the `[Unreleased]` entry above. `gen-pages` emitted
  `@import "#module/<pkg>/…"` into `modules.generated.css`, which resolves only
  in hosts scaffolded at 0.0.27 or later; apps scaffolded earlier fail
  `vite build` after a Python-only upgrade. Either upgrade past this release,
  or add the alias to `host/client_app/vite.config.ts` by hand — build
  `{ find: '#module/' + package_name, replacement: package }` from each entry
  in `client_app/modules.assets.json` and pass the list as `resolve.alias`
  (GH issue #253).

## [0.0.16] — 2026-05-25

### Fixed
- The `users` module's post-login redirect (`login_redirect_url`) no longer
  hard-codes a `/` fallback when the Dashboard module isn't installed — `/`
  404s on apps without a root route (e.g. `smpy_gis`, `--preset minimal`). It
  now redirects to the first sibling module that exposes view routes, falling
  back to `/` only as an absolute last resort. Operator-set overrides are
  always preserved (GH issue #173).

## [0.0.15] — 2026-05-21

### Fixed
- The `moduleBareImportResolver` Vite plugin no longer short-circuits on
  `fsRoot`/`projectRoot` containment, so workspace-member modules at
  `modules/<name>/<pkg>/pages/` get the same workspace-root re-resolution as
  wheel-installed modules. In an npm-workspaces layout the workspace root *is*
  the resolver root, so the previous early-return excluded the very modules
  that need it. Cross-package bare imports (`maplibre-gl`, `pmtiles`, peer
  deps) now resolve in both wheel and workspace install modes (GH issue #156).
- The framework repo (Vite 8) seeds
  `optimizeDeps.rolldownOptions.resolve.modules` with the workspace
  `node_modules/` as a NODE_PATH-style fallback for the dep scanner
  (GH issue #155).

## [0.0.13] — 2026-05-15

### Fixed
- Vite's dev-mode dependency pre-bundling now resolves cross-package bare
  imports (e.g. `maplibre-gl`, `pmtiles`) from module pages whose importers sit
  outside the host's `client_app/`. The scaffold template (Vite 6) seeds
  `optimizeDeps.esbuildOptions.nodePaths` with the workspace `node_modules/`
  as a NODE_PATH-style fallback for the dep scanner (GH issue #152).

## [0.0.1] — 2026-04-21

Initial public release. All 12 Python packages publish to PyPI and all 3 JS packages publish to npm under the `@simple-module-py` scope.

### Python packages (PyPI)

- `simple_module_core`
- `simple_module_db`
- `simple_module_hosting`
- `simple_module_test`
- `simple_module_auth`
- `simple_module_background_tasks`
- `simple_module_dashboard`
- `simple_module_feature_flags`
- `simple_module_file_storage`
- `simple_module_permissions`
- `simple_module_settings`
- `simple_module_users`

### npm packages

- `@simple-module-py/ui`
- `@simple-module-py/i18n`
- `@simple-module-py/tsconfig`

### Added

- `smpy new <app>` CLI generator (shipped via the `simple_module_cli` PyPI distribution) scaffolding a working app with `users + dashboard + permissions` pre-wired.
- PyPI Trusted Publishing workflow (`.github/workflows/release.yml`) for zero-secret releases.
- npm Trusted Publishing for all three JS packages.

[Unreleased]: https://github.com/antosubash/simple_module_python/compare/v0.0.55...HEAD
[0.0.55]: https://github.com/antosubash/simple_module_python/compare/v0.0.54...v0.0.55
[0.0.54]: https://github.com/antosubash/simple_module_python/compare/v0.0.53...v0.0.54
[0.0.53]: https://github.com/antosubash/simple_module_python/compare/v0.0.52...v0.0.53
[0.0.52]: https://github.com/antosubash/simple_module_python/compare/v0.0.51...v0.0.52
[0.0.51]: https://github.com/antosubash/simple_module_python/compare/v0.0.50...v0.0.51
[0.0.50]: https://github.com/antosubash/simple_module_python/compare/v0.0.49...v0.0.50
[0.0.49]: https://github.com/antosubash/simple_module_python/compare/v0.0.48...v0.0.49
[0.0.48]: https://github.com/antosubash/simple_module_python/compare/v0.0.47...v0.0.48
[0.0.47]: https://github.com/antosubash/simple_module_python/compare/v0.0.46...v0.0.47
[0.0.46]: https://github.com/antosubash/simple_module_python/compare/v0.0.45...v0.0.46
[0.0.45]: https://github.com/antosubash/simple_module_python/compare/v0.0.44...v0.0.45
[0.0.44]: https://github.com/antosubash/simple_module_python/compare/v0.0.43...v0.0.44
[0.0.43]: https://github.com/antosubash/simple_module_python/compare/v0.0.42...v0.0.43
[0.0.42]: https://github.com/antosubash/simple_module_python/compare/v0.0.41...v0.0.42
[0.0.41]: https://github.com/antosubash/simple_module_python/compare/v0.0.40...v0.0.41
[0.0.40]: https://github.com/antosubash/simple_module_python/compare/v0.0.39...v0.0.40
[0.0.39]: https://github.com/antosubash/simple_module_python/compare/v0.0.38...v0.0.39
[0.0.38]: https://github.com/antosubash/simple_module_python/compare/v0.0.37...v0.0.38
[0.0.27]: https://github.com/antosubash/simple_module_python/compare/v0.0.26...v0.0.27
[0.0.16]: https://github.com/antosubash/simple_module_python/compare/v0.0.15...v0.0.16
[0.0.15]: https://github.com/antosubash/simple_module_python/compare/v0.0.14...v0.0.15
[0.0.13]: https://github.com/antosubash/simple_module_python/compare/v0.0.12...v0.0.13
[0.0.1]: https://github.com/antosubash/simple_module_python/releases/tag/v0.0.1
