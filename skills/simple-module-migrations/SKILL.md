---
name: simple-module-migrations
description: Use when generating, applying, or reviewing Alembic migrations in a simple_module_python host project, especially after installing or upgrading a module package. Triggers on "alembic revision", "autogenerate", "branch labels", "downgrade", "SM010", "SM011", or "migration drift".
---

# simple_module_python: migrations

## The cardinal rule

**Migrations live in the host, never in the module package.** A module ships SQLModel tables only. The host developer generates one migration each time a module is installed or its tables change.

```
host/                          # the host project (in the repo root)
├── alembic.ini                # script_location = %(here)s/migrations
├── migrations/
│   ├── env.py                 # delegates to framework runner
│   └── versions/              # ALL revisions live here, regardless of owning module
│       ├── 77162e7b184b_initial_schema.py    # bundles the bootstrap modules
│       ├── 70786227af4c_add_audit_log_tables.py   # branch_labels=("audit_log",)
│       └── 168a2882f443_keycloak_initial_schema.py # branch_labels=("keycloak",)
└── pyproject.toml             # depends on each installed module
```

In the framework workspace, run Alembic from the repo root with
`-c host/alembic.ini` so it shares the app's `.env` / `SM_DATABASE_URL`.
Scaffolded hosts use a root-level `alembic.ini`. Boot, Doctor, and
`smpy migrations prepare` look for `alembic.ini` before `host/alembic.ini`
at the discovered project root. Set `SM_PROJECT_ROOT` to override discovery,
or pass a cwd-relative `--config` to `prepare`.

## How autogenerate sees every module

The host's `host/migrations/env.py` (scaffolded by `smpy create-host`) calls:

```python
from alembic import context
from simple_module_hosting.boot.migrations_env import run_migrations

run_migrations(context)
```

The public runner owns metadata discovery, async-to-sync URL conversion, offline
and online execution, module extensions, logging and all autogenerate hooks.
It honors `config.attributes[ALEMBIC_DATABASE_URL_ATTRIBUTE]` from
`simple_module_hosting.boot.migrations` before settings (the setup wizard's locked
connection target). Replace older copied environments with this call to receive
framework fixes; keep revisions and application customizations in the host.

The matching host entry point uses
`build_host_app(__file__, app_name="my_app", routers=("routes:router",))`
from `simple_module_hosting.boot.host`. It publishes the project root and loads dotenv
before importing settings, then calls `merge_host_settings()`, configures logging
and builds the app. Use router import strings to preserve that ordering; do not
replace the merged settings with `Settings()` when customizing host boot.
`app_name` also works with `create_app(settings, app_name="my_app")`. It supplies
app-local defaults for the API title and branding (titles and account emails);
environment and stored overrides retain priority. Resetting an override restores
the code default. See `docs/framework/settings.md` for the precedence rules.

`build_module_metadata()` walks the `simple_module` entry-point group, imports each module's `models` submodule (a missing `models` module is skipped; a missing dependency inside it raises), and merges every module's per-module `MetaData` into one unified `MetaData`. `make_include_object(metadata)` allowlists only tables owned by installed modules — any host-owned tables (and `alembic_version`) outside the module system are preserved untouched. Unscoped Alembic autogenerate commands cover every installed module in a single pass, while `smpy migrations new` sets `SM_MIGRATION_TARGET_MODULE` to scope `include_object` to the target module's tables when it owns any; editable installs and wheels behave identically.

Two extras matter for correctness: `render_item` collapses SQLModel's `AutoString` to `sa.String` and renders `StrEnum` columns with the runtime type's labels so the generated file imports cleanly, and `make_process_revision_directives` re-emits expression-based (functional) indexes — e.g. `lower(email)` — that autogenerate silently drops under SQLite.

All module tables live in the **host's single shared schema** on both Postgres and SQLite (each module still owns its own `MetaData` purely so autogenerate can attribute a table to its module). There is no schema-per-module; `__tablename__` is prefixed with the module name (`orders_order`) to avoid collisions, and a cross-module FK is an ordinary same-schema reference.

## Adding a new module

```bash
# 1. Add the module to the host environment
#    (scaffold a new one: `make new-module name=orders` / `smpy create-module`,
#     or install a packaged one and `uv sync --all-packages`)

# 2. Generate the migration (runs alembic from the repo root, autogenerate)
uv run smpy migrations new orders -m "add orders module"

# 3. Review the generated file (see "Branch labels" below)
# 4. Apply
make migrate
```

`make migrate` runs `alembic -c host/alembic.ini upgrade heads` — note **`heads`** (plural). Histories with a branch label can end up with multiple heads, so `upgrade head` (singular) may error or under-apply.

### Branch labels — set on the FIRST revision per module

`uv run smpy migrations new <module> -m "..."` selects `<module>@head` when the
label exists, or creates a first root with `--head base --branch-label <module>`
(adding `--depends-on <dep>@head` for existing `depends_on` branches).
It resolves flat and workspace configs and runs from the app root. When the
target module owns tables, autogenerate scopes `include_object` to those tables;
targets that own no tables fall back to comparing all installed metadata. Review
the revision before `make migrate`. If you use Alembic directly, set the first
revision's label yourself:

```python
# host/migrations/versions/70786227af4c_add_audit_log_tables.py
revision = "70786227af4c"
down_revision = "41cf2c53660e"
branch_labels = ("audit_log",)  # ← add by hand on this first revision
depends_on = None
```

Why: the label is a named target for that revision (`upgrade audit_log@head`, the module column in the Doctor). A label by itself does **not** isolate the module: in an existing linear history `downgrade audit_log@base` walks the **entire chain beneath it, other modules included**. Never use it as a per-module rollback.

To remove one module's schema:

- If the module's revisions are the latest in the chain, downgrade to the `down_revision` of its first revision: `uv run --project host alembic -c host/alembic.ini downgrade <that down_revision id>`.
- Otherwise write a dedicated migration that drops that module's tables.

Subsequent revisions for the same module **don't** need a `branch_labels` — only the first; they chain off it as ordinary revisions.

> Exception: the repo's bootstrap `initial_schema` revision bundles several core modules (users, permissions, settings, file_storage, feature_flags, background_tasks) into one unlabeled root migration. The per-module `branch_labels` convention applies to modules added **after** that bootstrap.

## Updating a module's schema

```bash
# Change models.py in the module (or upgrade a packaged module + uv sync)
make migration LABEL=orders msg="orders: add total column"
make migrate
```

No branch label on subsequent revisions. Scaffolded hosts delegate `make migration LABEL=orders` to `smpy migrations new` (which scopes autogenerate to `orders` when it owns tables), while raw unscoped `alembic revision --autogenerate` diffs every installed module — always review the generated file to confirm only the intended module's tables changed.

For a data upgrade, register its ID in the `simple_module.data_upgrades`
entry-point group. The target is a no-argument callable returning a
`(branch_label, python_source)` tuple with self-contained `upgrade()` and
`downgrade()` functions. With exactly one matching installed registration and
no explicit remediation text, the compatibility check suggests preparing a
revision. Run `uv run smpy migrations prepare <upgrade-id> --head <host-head-or-label@head>`
in the host's development environment, then review and apply the revision.

## Diagnostics

| Code | When |
|---|---|
| **SM010** (error or warning) | DB is behind a head or migration state cannot be verified |
| **SM011** (warning) | Database is at every migration head but lacks a table declared by a module — usually means you added a model and forgot to autogenerate |
| **SM039** (warning, `make doctor` only) | Database is at every head but differs from the models: a new or changed column or index with no revision |

`make doctor` runs migration diagnostics: SM010 checks the database against all
migration heads; SM011 checks table coverage and SM039 column drift only once the database is at every
head. If the database or revision history cannot be read, Doctor reports an
SM010 warning rather than checking table coverage. Development boot also checks
table coverage at head. A behind-head database refuses boot unless the install
qualifies for first-run setup.
An unknown state produces an `SM010` warning in development and refuses boot in
other environments. Only verified first runs can apply migrations through
`/setup`. Apply upgrade migrations before deploying the code that needs them.

## Pitfalls

- **Treating `downgrade <module>@base` as a per-module rollback.** It rolls back every revision beneath the labelled one, other modules included. See the recipe under "Branch labels".
- **Renamed a column.** Autogenerate emits `drop_column` + `add_column`, which loses data. Edit to `op.alter_column(..., new_column_name=...)` and write the matching `downgrade()`.
- **Hand-edited operations with stubbed `downgrade()`.** Server defaults, CHECK constraints, expression indexes — Alembic can't always infer these. When you fill in `upgrade()`, fill in `downgrade()` too.
- **Concurrent `make migrate` (`upgrade heads`) from multiple processes.** The `alembic_version` table isn't race-safe across all backends. Run upgrades from one place (a release pipeline step), not from the booting app.
- **Functional index missing under SQLite.** Expression indexes like `lower(email)` are re-emitted by `make_process_revision_directives`, but if your env.py wiring drops it the index silently vanishes on SQLite — verify the generated file actually contains the `op.create_index(...)` for it.

## Related skills

- **simple-module-database** — defining tables that autogenerate will pick up
- **simple-module-doctor** — interpreting SM010/SM011 and the other diagnostic codes
