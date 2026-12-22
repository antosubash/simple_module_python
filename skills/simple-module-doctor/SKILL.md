---
name: simple-module-doctor
description: Use when interpreting a simple_module_python diagnostic code (SM001–SM037) printed at boot or by the diagnostics runner — what the code means, whether it's blocking, and the concrete fix. Triggers on any "SMnnn" code in logs, "InvalidModuleError", "module silently doesn't load", or "production failed boot".
---

# simple_module_python: diagnostics (SM001–SM037)

`make doctor` forwards to `uv run smpy doctor`: it discovers modules **strictly**, runs the diagnostics, prints findings to stderr (`✓ No issues found: N modules checked` when clean), and exits `1` if any ERROR-level finding was reported.

The full static diagnostics suite also runs at host boot **only in development** (`SM_ENVIRONMENT == development`), printing findings and aborting on ERROR. Production skips that suite but enforces strict module discovery (SM001-class failures, SM008 duplicates and SM030 missing dependencies), auth-provider selection (SM020), migrations (SM010), SPA prefix overlap (SM032) and data compatibility (SM033 errors). The tenant resolver check (SM025) warns at boot in every environment. Catch the remaining checks with `make doctor` / dev boot before deploying.

You can also call `run_diagnostics(...)` from `simple_module_core` programmatically (e.g. in a CI job) to surface issues without booting the full app — pass `migration_state=` / `module_tables=` / `migrated_tables=` to additionally get **SM010/SM011** (`make doctor` reads those from the database itself), and `i18n_supported_locales=` / `i18n_default_locale=` to get the locale checks.

## Code reference

| Code | Level | What it means | Fix |
|---|---|---|---|
| **SM001** | ERROR | Module class is missing its `meta = ModuleMeta(...)` class attribute, or (under strict discovery) the entry point failed to load — broken import, missing `meta`, or a class that isn't a `ModuleBase` subclass | Add valid metadata / fix the entry point. Strict discovery also rejects duplicate names (SM008) and missing dependencies (SM030) outside development |
| **SM003** | WARNING; INFO when render targets are unresolved | A `pages/<Name>.tsx` exists but no resolved `inertia.render("<Module>/<Name>", ...)` in the module references it | Check unresolved render targets before deleting an orphan file, or wire up the render call |
| **SM004** | WARNING | `inertia.render("<Module>/<Name>", ...)` is called but no matching `.tsx` exists | Fix the render-key typo or create the page file |
| **SM007** | INFO | Module overrides no `register_*` hooks at all — likely scaffolded but empty | Either implement at least one hook or delete the module if unused |
| **SM008** | ERROR (strict discovery/static diagnostics) / WARNING (lenient discovery) | Two selected modules declare the same `ModuleMeta.name`: strict discovery raises with both distributions, development warns and skips the later entry in distribution/name/target order. Static diagnostics also check lowercased table prefixes | Rename or disable one module; select with `ep:<entry_point_name>` to disambiguate |
| **SM009** | ERROR | A `framework/*` package directly imports from a plugin module (`modules/*`) | Move the symbol *up* into `simple_module_core` / `simple_module_hosting`, or invert the dependency via the event bus / a registry |
| **SM010** | ERROR / WARNING | `make doctor` compares `alembic_version` in `SM_DATABASE_URL` with the heads in `alembic.ini` (else `host/alembic.ini`): ERROR when any head is missing, WARNING when the DB was never migrated or could not be read | Run `make migrate` before booting; in CI, ensure migrations are part of the deploy step. The live boot enforces it separately: the lifespan raises a plain `RuntimeError` in dev and prod if the DB is behind head (a never-migrated first run goes to `/setup`) |
| **SM011** | WARNING | A table in a module's `models` is missing from a database at every head, so no migration creates it. Reported by `make doctor` and by a development boot once the database is open; skipped while the DB is behind head | Run `make migration LABEL=<branch_label> msg="..."` (or `uv run smpy migrations new <branch_label> -m "..."`), review the revision, apply |
| **SM012** | WARNING (dev only) | `register_settings` is overridden but nothing was added to `app.state.<module_lower>`, the file access policies or the Settings registry | Either store the module's settings dataclass on `app.state.<module_lower>` or remove the empty override |
| **SM013** | WARNING | A locale file declared in `locale_dirs()` is missing for one of the supported locales | Create the file (even if empty) or trim `SM_I18N_SUPPORTED_LOCALES` |
| **SM014** | WARNING | A non-default locale is missing keys present in the default locale | Add the missing keys, or accept that a fallback to default applies |
| **SM015** | WARNING | A non-default locale has keys *not* present in the default | Remove dead keys from the non-default file or add them to default |
| **SM016** | ERROR | A locale JSON file is invalid or contains non-string leaves | Fix the JSON; only string leaves are allowed (interpolation is `{name}` placeholders) |
| **SM017** | WARNING | An optional frontend dependency manifest is invalid | Fix package.json or remove it when no extra JS dependencies are needed |
| **SM018** | WARNING | An Inertia page calls `router.{post,patch,put,delete}()` targeting `/api/*` | Point the call at a view endpoint that returns `RedirectResponse(..., status_code=303)`, or use `apiResult(api.*)` / `apiFetch()` from `@simple-module-py/ui/lib/api` for JSON endpoints; Inertia's client expects an Inertia response, not JSON |
| **SM019** | WARNING | A module has a non-empty `view_prefix` and conventional views or a `register_routes` override, but declares neither a menu hook, permission hook nor `permissions` catalogue | Add `register_menu_items()` (sidebar) or `register_permissions()` (role editor), or clear `view_prefix` if the module is API-only |
| **SM037** | WARNING | A menu entry is inconsistent: URL served by an `AdminSurface` but registered outside `ADMIN_SIDEBAR` (or an admin-sidebar entry outside `/admin/`), a `group` that matches no registered group, a `parent` naming a missing key or a child, or a duplicate `key` (dev boot / Doctor screen) | Use a canonical group key or `add_group`, register the entry in the section its layout shows, give each entry a unique `key` |
| **SM020** | ERROR (conflict) / WARNING (undeclared) | Several modules with `meta.provides_auth=True` remain after selection, or a module object exposes the provider protocol shape without declaring it. Separate provider objects inside hooks are not statically detectable | Select one with `SM_AUTH_PROVIDER` or enable only one. Custom providers declare `ModuleMeta(provides_auth=True)`; the legacy `_is_auth_provider` marker warns once per class until removal in 0.1.0 |
| **SM021** | WARNING | No module declares the auth-provider capability (or legacy marker) | Install/enable an auth provider; custom providers declare `ModuleMeta(provides_auth=True)` |
| **SM022** | WARNING | A module's `styles.css` contains a top-level `@theme`, `@custom-variant` or `@utility` block, inert inside `layer(components)` | Move the block to the module's unlayered `theme.css` |
| **SM023** | WARNING | A module's `theme.css` contains an unlayered plain rule other than a `:root`-style selector, outranking Tailwind utilities | Move the rule to `styles.css`, imported into `layer(components)` |
| **SM024** | WARNING | A unique column, constraint or index on a `MultiTenantMixin` table omits `tenant_id`, preventing other tenants from claiming the same value | Include `tenant_id` in the unique key |
| **SM025** | WARNING (boot only, every environment) | `multi_tenant` is on but no module registered `app.state.tenant_resolver`; most providers then leave tenant queries unbound and failing closed | Install `tenants`, or register an `async (Request) -> str \| None` resolver |
| **SM026** | INFO | SQLite is configured and a model expression index is missing by name (all such indexes when the DB cannot be read); SQLite cannot reflect these, so autogenerate and `alembic check` cannot verify them | Add the index to a revision by hand and verify on PostgreSQL with `make migrations-roundtrip-pg` in this repo, or `make migrate` then `alembic check` in an app |
| **SM027** | WARNING | A key in `host/locales/overrides/<locale>.json` matches no catalog key, so the override was skipped | Use an existing full dotted key, e.g. `users.login.aside_heading` |
| **SM028** | WARNING | A module's `tasks.py` imports `torch`, `tensorflow`, `ultralytics`, `osgeo`, `rasterio`, `cv2` or `sklearn` at module level | Import the package inside the task function, so only a worker that runs the task loads it |
| **SM029** | INFO | A module overrides `db_extensions()` (Postgres extensions like `ltree`) but the database is SQLite, which has none; `ensure_db_extensions` raises `UnsupportedDatabaseError` at migrate time | Point `SM_DATABASE_URL` at PostgreSQL |
| **SM030** | WARNING (dev boot) / ERROR (`make doctor`) | A module's `depends_on` names a module that is not loaded — often `Users` under the `keycloak` provider. Outside development the boot raises `MissingDependencyError` listing every pair | Install/enable the dependency or leave the dependent module out; move an ordering-only entry to `optional_depends_on` |
| **SM031** | WARNING (dev boot only) | An `/api` route has no `RequiresPermission`/`TokenAllowed`/`Authenticated` gate and is not a public route; needs the built app so `make doctor` never reports it | Add `Depends(RequiresPermission(...))`, or `Depends(Authenticated())` for "any signed-in user", or register it in `register_public_routes` |
| **SM032** | ERROR (boot, every environment) | A `spa_mounts()` prefix overlaps a module route/admin prefix, static mount, framework path or another SPA mount, shadowing routes | Pick a prefix nothing else uses |
| **SM033** | ERROR or WARNING | A module data compatibility check found a missing semantic upgrade; unreadable DBs warn, nonexistent SQLite files skip, and never-migrated installs defer checks. Errors refuse boot outside development | Follow the module's remediation; review any `smpy migrations prepare` revision and apply `upgrade heads` |
| **SM034** | WARNING | An AST scan finds `subscribe_durable(...)` without `name=` in module package source (excluding tests); renaming the handler strands outbox rows using its old import path | Pass `name=` with a constant from `constants.py` whose value is the current default handler name |
| **SM035** | WARNING (Doctor only) | `make doctor` finds that `Users` is active and `users.base_url`, `host.public_base_url` and `host.forwarded_host_allowlist` are all empty, so account emails have no link origin | Set `users.base_url` or `host.public_base_url`, or configure `host.forwarded_host_allowlist` (sends without a request require a configured origin) |
| **SM036** | ERROR (Doctor only) | A module's `doctor_diagnostics(database_url)` hook raised or returned invalid findings; Doctor continues with the remaining modules and exits `1` | Check the failing module's `doctor_diagnostics` hook and deployment configuration |

`SM002`, `SM005`, `SM006` don't exist in the implementation — they're reserved/retired and never emitted. The hosting checks `SM012` (settings registration) and `SM031` (route guards) need the built app and appear only at **dev boot**, not via `make doctor`; `SM025` also needs the app but warns in every environment. `SM032` enforces SPA prefixes at boot in every environment, and `SM033` checks data compatibility both at boot and through Doctor.

Each finding prints across one to three lines, formatted as `<glyph> <CODE> [<LEVEL>] <module_name>: <message>`, with the glyph `✗` (error) / `⚠` (warning) / `ℹ` (info) — e.g. `✗ SM009 [ERROR] users: Framework package '...' directly imports from module package '...'`. A `↳ <file>` line and a `↳ Suggestion: <text>` line follow when present. The run ends with `Results: N error(s), N warning(s), N info`.

Warnings are load-bearing: the framework only emits one when something concrete *will* break under a specific condition (locale switch, schema downgrade, deploy ordering). They don't fail the prod boot — that's exactly why they're easy to ignore until the condition hits in production and becomes the next on-call page. If you're suppressing warnings in CI to make it green, you're trading the CI signal for that later runtime break.

## Related skills

- **simple-module-creating** — fixing SM001/SM007/SM008/SM017/SM019/SM020/SM021
- **simple-module-database** + **simple-module-migrations** — fixing SM010/SM011
- **simple-module-inertia-pages** — fixing SM003/SM004/SM018
- **simple-module-locales** — fixing SM013/SM014/SM015/SM016
- **simple-module-conventions** — fixing SM009/SM012
