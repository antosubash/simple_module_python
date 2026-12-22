# Commands

Use **`uv run smpy ...`** from your app to run its installed CLI and plugins.
The scaffolded Makefile provides convenient aliases for the same commands.
Install the scaffolder with `uv tool install simple_module_cli` (upgrade with
`uv tool upgrade simple_module_cli`) before creating your first app.

## `uv run smpy` CLI

```bash
uv run smpy --help
uv run smpy --version   # or -V
```

### Scaffolders

| Command | What |
|---|---|
| `smpy new <name>` | Scaffold a new app at `./<name>`. Interactive by default; pass `--yes` for defaults, `--preset minimal\|standard\|full`, `--with mod1,mod2` for extras, `--db sqlite\|postgres`, `--tenancy`, `--flat` (no `modules/` dir), `--no-cli` (omit `cli/` and stop auto-adding `api_tokens`; explicit `--with api_tokens` or `--preset full` still includes it), `--cli-name <name>`. |
| `uv run smpy create-module <name>` | Scaffold a module at `./simple_module_<name>` (or `--dest <path>`). Inside an app workspace when placed under a workspace member path (such as `--dest modules/<name>`), also wire it into the host, sync dependencies and generate frontend files; in a `--flat` app, pass `--dest modules/<name>` and install it with `uv run smpy add ./modules/<name>`. `--tenancy` / `--no-tenancy` scopes the sample entity to the organisation (`MultiTenantMixin`, `require_tenant()`, an isolation test); the default follows the app's `SM_MULTI_TENANT` (process env, then `.env`, then `.env.example`). `make new-module` takes `ARGS=--tenancy`. |
| `smpy create-host <name>` | Scaffold just a bare host project (no sample module). Useful when you want a minimal shell that consumes published modules. |

### Installing modules

| Command | What |
|---|---|
| `uv run smpy add <spec>` | Add a module dependency and wire it up. `<spec>` is a PyPI requirement, a `git+URL[@ref][#subdirectory=dir]`, or a local path. Writes `pyproject.toml`, then runs `uv sync`. If the host has a `client_app`, it runs `gen-pages`, installs JS dependencies declared by modules via `sync-js-deps` with `--save=false`, and skips `gen-i18n` when the i18n package is absent. Use `--no-sync` to skip these steps. Workspace apps sync from the app root with `uv sync --all-packages`. |
| `uv run smpy add cli` | Idempotently scaffold a `cli/` project CLI package, `cli-schema` / `ci-cli-schema-fresh` Makefile targets, CI/release workflows, and workspace wiring into an existing app without overwriting edited files. Pass `--cli-name <name>` to override the command name. |
| `uv run smpy update [name]` | Update framework/module pins from PyPI and git across the app workspace, then sync Python and npm lockfiles and run generation. Omit the name for all pins; `--dry-run` writes and installs nothing. |

`uv run smpy add` handles a repo containing several modules: `--module a,b` picks specific dist names and `--all` takes every module it finds.

Modules from one repo move **in lockstep** — one repo, one ref. `uv run smpy update` takes every module sourced from the same URL to the same new tag, which must be a `v*` semver tag satisfying every sibling's declared dependency range. Version bumps preserve explicit ceilings, excluded releases, and the implicit upper bound of `~=` constraints, so later updates still respect the original policy. Mixing tags from one source tree is how you end up with a module built against a sibling it was never shipped with. Branch-pinned sources re-lock to the newest SHA (dev mode), rev-pinned sources are left alone, and workspace/path/URL sources stay unchanged. PyPI pins keep their operator, ceilings, extras and markers. Optional dependencies and dependency groups are included. `--include-pre` includes PyPI pre-releases; `--loosen` rewrites PyPI constraints to `>=<latest>`.

Git tag updates also advance the dependency's version floor, preserving its
extras and environment marker. For example, updating to `v0.2.0` changes
`simple_module_blog[s3]>=0.1,<1.0; python_version >= "3.12"` to
`simple_module_blog[s3]>=0.2.0,<1.0; python_version >= "3.12"`.

Both take `--path` to point at a project root or `pyproject.toml` other than the cwd. `uv run smpy add` takes `--yes` to fail rather than prompt, which is what you want in CI.

`uv run smpy update` updates `@simple-module-py/*` npm pins to the selected core release
when published on npm. It runs `uv sync` (workspace apps: `uv sync --all-packages`
from the app root), `npm install` where the frontend lives, then `uv run smpy gen`.
Python-only hosts skip the frontend steps. Installation failures stop the command;
fix the error and rerun it.

### Authoring a module

After creating a workspace module, the remaining step is its migration:

```bash
uv run smpy migrations new orders -m "init"
# Review the generated revision before applying it.
make migrate
# Restart make dev to discover the module.
```

`migrations new` resolves the host's Alembic config in either layout. It uses
`--head orders@head` when that label exists, or creates a first root with
`--head base --branch-label orders` (adding `--depends-on <dep>@head` for any
installed `depends_on` modules that already have branch labels). Autogenerate
scopes `include_object` to `orders`'s tables when that module owns tables,
falling back to all installed metadata when the target owns none (e.g. an
unlabelled bootstrap). Review the generated revision anyway before applying with
`upgrade heads`. A branch label is a named Alembic target; it does not isolate
rollbacks.


Run these from inside a module package directory:

| Command | What |
|---|---|
| `uv run smpy module verify` | Build this module's frontend inside a throwaway scaffolded host — catches "works in the monorepo, breaks as a wheel" before you publish. |
| `uv run smpy module build` | Bundle `<pkg>/assets_src/` into `<pkg>/static/dist/` for `static_mounts()`. |

Both `verify` and `build` cache the scratch host under `.smpy/verify-host`; pass `--fresh` to rebuild it from scratch.

### Inspection & maintenance

| Command | What |
|---|---|
| `uv run smpy doctor [--json]` | Run module diagnostics, including migration state and table coverage. Pass `--json` for machine-readable stdout while preserving non-zero exit codes on errors. |
| `uv run smpy migrations status [--config <ini>] [--json]` | Inspect Alembic branch heads (from `--config` or the auto-detected `alembic.ini`) against the database configured by `SM_DATABASE_URL` (env or `.env`, defaulting to `sqlite+aiosqlite:///./app.db`), reporting `up_to_date`, `behind`, `uninitialized`, `diverged`, or `no_revisions`. Pass `--json` for machine-readable stdout. |
| `uv run smpy module list [--json]` | List modules installed in the active Python environment (run via `uv run` from the host/app environment you want to inspect), including active/inactive auth-provider status, versions, mount prefixes, and dependencies. Pass `--json` for machine-readable stdout (logs/warnings routed to stderr, credentials scrubbed). |
| `uv run smpy skills add\|list\|update` | Install or update the bundled agent skills under `.claude/skills/` for use with Claude Code. |

### Module-contributed plugins

When a module declares a `simple_module_cli.cli_plugins` entry point, the CLI mounts it as a `sm <name> ...` subgroup. The bundled modules contribute:

| Command | From | What |
|---|---|---|
| `uv run smpy gen` | `simple_module_cli` | Sync module JS deps, generate i18n keys, then pages and API types. Per-stage content hashes and output checks in the local `.smpy/gen.json` cache skip unchanged work without touching files. API generation covers local modules already carrying `pages/api.generated.ts`; use `uv run smpy openapi gen-types --module <pkg>` to opt in. |
| `python -m simple_module_hosting gen --for-build` | `simple_module_hosting` | Prepare a production frontend without the development CLI: sync module JS deps, generate i18n keys, then page manifests. Defaults to `client_app`; pass `--host-dir=host/client_app` from a workspace root. `--allow-removals` permits deliberately excluded i18n namespaces. API types remain a development/commit-time step. After `uv sync --no-dev`, use `uv run --no-sync python -m simple_module_hosting gen --for-build` to preserve that environment. |
| `uv run smpy dev` | `simple_module_hosting` | Generate first, then run API and Vite together. API defaults to 8000 (`--port`); Vite uses the first free port from 5050 (`--vite-port` pins it). Python reads dotenv and passes the selected `SM_VITE_DEV_URL` to both children. Ctrl-C, SIGTERM or either child exiting stops both owned process groups. |
| `uv run smpy host gen-pages` | `simple_module_hosting` | Regenerate `client_app/modules.{manifest.json,generated.ts,generated.css,assets.json}` from the installed modules. Run when you add or remove pages or assets. |
| `uv run smpy host gen-i18n` | `simple_module_hosting` | Regenerate app-owned `client_app/i18n/{keys.generated.ts,generated-resources.ts}` (under `host/` in a workspace) and editable module-local keys without booting the app. The framework repo also writes compatibility exports into `packages/i18n/src`; installed npm packages are never rewritten. Requires an i18n install unless `--skip-if-missing` is set. |
| `uv run smpy host sync-js-deps` | `simple_module_hosting` | Install module-declared JS deps into the host. Module-root npm workspace manifests are installed by npm automatically; dependency-only manifests inside Python packages need this sync even for editable installs. |
| `uv run smpy settings import-from-env` | `simple_module_settings` | Validate and upsert legacy env vars as SYSTEM-scope DB settings. Repeat `--only <package>` / `--prefix SM_<PREFIX>_` to filter. Production alternative: `python -m settings import-from-env`. Prints names, never values; skips variables outside registered DB fields. See [Settings CLI](/modules/settings#cli). |

`uv run smpy users create-admin` is contributed by the `users` module as a `uv run smpy users` subcommand:

```bash
uv run smpy users create-admin --email admin@example.com
```

## Scaffolded-app Makefile

`smpy new` defaults to a **workspace** layout: the app root owns the uv and npm workspaces and the Makefile; the host lives in `host/`, with its frontend in `host/client_app/` and local modules under `modules/`. `smpy new --flat` and `smpy create-host` use a **flat** layout: the host is at the app root and its frontend is in `client_app/`.

Run `make` from the app root in either layout. The current templates use `uv run smpy gen` for generation and `uv run smpy dev` to run API and Vite together:

| Command | Flat layout | Workspace layout |
|---|---|---|
| `make install` | `uv sync`, `cd client_app && npm install`, then `make gen`. | `uv sync --all-packages`, root `npm install`, then `make gen`. |
| `make dev-api` | Runs `uvicorn main:app --reload ...` from the app root (via `exec_dev_api` in current scaffolds, updating `SM_PUBLIC_BASE_URL` for custom `API_PORT`). | Runs `uvicorn main:app --reload ...` from `host/`, watching `.` and `../modules` (via `exec_dev_api` in current scaffolds). |
| `make dev-ui` | `cd client_app && npm run dev`. | Root `npm run dev`, which delegates to the `host/client_app` npm workspace. |
| `make test-js` | `cd client_app && npm run test --if-present`. | Root `npm run test --if-present` (no-op until you add a `test` script such as `vitest`). |
| `make typecheck-js` | `uv run smpy host typecheck --host-dir=client_app`. | `uv run --project host smpy host typecheck --host-dir=host/client_app`. |
| `make migrate` | `uv run alembic upgrade heads`. | `uv run --project host alembic -c host/alembic.ini upgrade heads`. |
| `make build` | `make gen`, then `cd client_app && npm run build`. | `make gen`, then root `npm run build` (delegates to `host/client_app`). |
| JS dependency sync | `make sync-js-deps`. | `make sync-module-deps`. |

Both JS dependency sync targets call `uv run smpy host sync-js-deps` directly. Root module npm manifests are installed by npm workspaces; manifests inside Python packages need this sync even for editable installs. Both migration targets apply **all** branch heads (`upgrade heads`, plural).

The remaining targets have the same purpose in both layouts:

| Command | What |
|---|---|
| `make install` | `uv sync` + `cd client_app && npm install` + `uv run smpy gen`. Workspace apps use `uv sync --all-packages` and root `npm install`. Re-runs are safe. |
| `make dev` | Runs `uv run smpy dev`. Pass options with `make dev ARGS="--port 8010 --vite-port 5201"`. Vite auto-selects a free port when omitted. |
| `make test` | Runs `make test-py` then `make test-js`. |
| `make test-py` | Runs `uv run pytest`. |
| `make lint` | Runs `uv run ruff format --check .`, `uv run ruff check .`, `uv run ty check`, and calls `make typecheck-js` whenever `node_modules/.bin/tsc` is installed (new/updated scaffolds; earlier scaffolds run Python checks only). |
| `make migrate` | Apply all branch heads using the layout-specific command above. Idempotent. |
| `make migration` | Generate a module revision: `make migration LABEL=orders msg="describe the change"` (forwards to `uv run smpy migrations new "$(LABEL)" -m "$(msg)"`). |
| `make build` | `uv run smpy gen`, then `cd client_app && npm run build` (root `npm run build` in a workspace). Produces the production frontend bundle. |
| `make gen` | Same incremental pipeline as `uv run smpy gen`. Install, dev, build and module verify call it automatically. Generation errors stop startup/build. Pass `ARGS=--allow-removals` after deleting a module on purpose. |
| `make gen-api-types` | Regenerate `<pkg>/pages/api.generated.ts` via `uv run smpy openapi gen-types $(ARGS)` for modules that already have one (pass `ARGS="--module <pkg>"` to opt a new module in). |
| `make gen-pages` | Regenerate `modules.manifest.json`, `modules.generated.ts`, `modules.generated.css` and `modules.assets.json` in the host's frontend directory. Install, dev and build include this stage via `uv run smpy gen`. Same effect as `uv run smpy host gen-pages`. |
| `make sync-js-deps` (flat) / `make sync-module-deps` (workspace) | Install module-declared JS deps as described above. Same effect as `uv run smpy host sync-js-deps`. |
| `make gen-i18n` | Regenerate app-owned i18n aggregates and editable module-local keys for typed `t(keys.<ns>...)` calls; the framework repo also retains central compatibility exports. Installed npm packages are never rewritten. Install, dev and build include this stage via `uv run smpy gen`. Same effect as `uv run smpy host gen-i18n`. After deleting a module on purpose, run `make gen-i18n ARGS=--allow-removals` once. |
| `make doctor` | Alias for `uv run smpy doctor`. Run module diagnostics, including migration state and table coverage. Structural checks also run at development boot; production does not run that suite. |
| `make cli-schema` | Export the real host app's OpenAPI schema offline (`smpy openapi export --app ...`) into `cli/<pkg>_cli/openapi.json`. Included when the project CLI is scaffolded. |
| `make ci-cli-schema-fresh` | Re-export the bundled CLI schema and fail if its checksum changed (used in CI). |
| `make kill` | Print stop guidance: Ctrl-C in the `uv run smpy dev` terminal, or send SIGTERM to its supervisor PID. No processes are searched for or killed by port/name. |

If you included `background_tasks` in `smpy new`, the scaffold appends `worker`, `beat`, and `worker-docker` targets that wrap the Celery commands — read your `Makefile` to see the exact invocations. `make worker` starts two worker processes; `make worker WORKER_CONCURRENCY=4` changes that.

## Routine ops without a target

The scaffolded Makefile intentionally doesn't wrap one-off things. Run them directly:

| Need | Command |
|---|---|
| Downgrade one revision on a branch | `uv run alembic downgrade <module>@-1` (workspace: `uv run --project host alembic -c host/alembic.ini downgrade <module>@-1`; omit `<module>@` only when there is a single head) |
| Remove one module's schema | See [Removing one module's schema](/database/migrations#removing-one-modules-schema); `<module>@base` rolls back the whole chain beneath it |
| Single Python test | `uv run pytest path/to/test_file.py::test_name` |
| Type-check one generated module | `npx tsc --noEmit -p .module-tsconfig/<module>.json` from the host frontend dir (`client_app/` or `host/client_app/`; use `make typecheck-js` for the whole app) |
| Single JS test | Optional: install `vitest` and add a `"test"` script (then `make test-js` or `npx vitest run <path>`) |
| Format + lint JS | Optional: install `@biomejs/biome` (then `npx biome check .`) |
| Free stuck dev ports | Ctrl-C / SIGTERM the `uv run smpy dev` supervisor |

Freshly scaffolded apps do not pre-install `vitest` or `@biomejs/biome`; add them as `devDependencies` if your app uses them. In `smpy new` apps (workspace or `--flat`), `ruff`, `ty`, `pytest`, and `tsc` (via `make lint` / `make typecheck-js` / `make test-py`) work out of the box once `make install` has run. Bare hosts created with `smpy create-host` only declare `ruff` and `simple_module_cli` in `[dependency-groups].dev`, so add `pytest`, `pytest-asyncio`, `simple_module_test`, and `ty` if you use `make test` or `make lint`.

## Working on the framework itself

If you're contributing to `simple_module_python` — not consuming it — the **framework repo's** Makefile is bigger: it includes `make new-module`, `make doctor`, `make lint`, `make test`, `make migration`, `make worker`, `make memray-run`, `make loadtest`, etc. Those targets exist because the framework repo is a multi-package workspace, not because they're the user-facing surface. See the [release playbook](/release) and the repo's `Makefile` for that flow.

## Next steps

- [Environment variables](/reference/env-vars) — every `SM_*` knob the framework reads.
- [Diagnostic codes](/reference/diagnostic-codes) — what each `SM0XX` from boot diagnostics means and how to fix it.
- [Deployment](/reference/deployment) — taking a build to production.

The individual generators remain available for explicit regeneration and CI. In the framework repo, `ci-i18n-fresh` and `ci-api-types-fresh` bypass the incremental cache and compare contents before/after generation, so stale committed files still fail. i18n writes app-owned aggregates and editable module-local keys, with central compatibility exports retained in the framework repo; installed npm packages are never rewritten.
