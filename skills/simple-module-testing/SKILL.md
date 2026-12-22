---
name: simple-module-testing
description: Use when writing or running pytest tests in a simple_module_python project — picking the right fixture, understanding why a test session sees pre-stamped alembic revisions, getting an `authenticated_client`, or running a single test / e2e suite. Triggers on "how do I test", "fixture", "authenticated_client", "asyncio_mode", "make test", "make test-e2e", "playwright", or any new file under `tests/` or `<module>/tests/`.
---

# simple_module_python: testing

## What's already wired up

Root `conftest.py` provides app-level fixtures that **every** test directory inherits — module tests don't redeclare them. `pyproject.toml` sets `asyncio_mode = "auto"` and `addopts = "-m 'not e2e and not perf' --durations=20 --benchmark-disable"`, so:

- `async def test_*` works without `@pytest.mark.asyncio`.
- `make test` excludes the `e2e` and `perf` markers by default; only `make test-e2e` runs e2e, and only `make bench` runs the `perf` benchmarks (`tests/benchmarks`).
- Every run prints `--durations=20` (the 20 slowest tests) so a slow function-scoped fixture surfaces without an opt-in flag.

| Fixture | What you get |
|---|---|
| `settings` | `Settings` configured for in-memory SQLite (`sqlite+aiosqlite:///:memory:`), `multi_tenant=True`, `tenant_header="X-Tenant-ID"`. |
| `db_state` / `engine` | Fresh `DatabaseState` per test with the framework's SQLAlchemy listeners (`AuditMixin`, soft-delete filter, tenant scoping) registered. |
| `db_session` | `AsyncSession` against in-memory SQLite with **all** module tables created and `alembic_version` stamped at head. The stamp matters: without it the boot-time `check_migrations` raises SM010 and the `app` fixture can't start. |
| `app` | A live FastAPI app — `create_app(settings)` plus lifespan started/stopped. Tables are pre-created the same way as `db_session`. |
| `client` | Unauthenticated `httpx.AsyncClient` against `app` via `ASGITransport`. |
| `tenant_client` | Factory `tenant_client(role="owner", *, tenant_id=None, email=None)`: a client signed in as a fresh user holding `role` in a new tenant (or `tenant_id`), with it active; yields `(client, tenant_id, user_id)`. Needs `users` and `tenants`. Use two of them to prove tenant isolation. |
| `authenticated_client` | Same client with a forged session cookie carrying a seeded admin (`admin@test` / `test-password`). The seed runs `users.core.bootstrap.create_admin`, so the users tables must be in scope. |

## Standard test patterns

```python
# Unit test — no app, no HTTP
async def test_service_creates_order(db_session):
    order = await OrderService(db_session).create(OrderCreate(name="x"))
    assert order.id is not None


# API test — JSON endpoint
async def test_api_lists_orders(authenticated_client):
    resp = await authenticated_client.get("/api/orders/")
    assert resp.status_code == 200


# View test — Inertia endpoint (X-Inertia header)
async def test_view_renders_browse(authenticated_client):
    resp = await authenticated_client.get("/orders/", headers={"X-Inertia": "true"})
    assert resp.status_code == 200
    assert resp.json()["component"] == "Orders/Browse"
```

`authenticated_client` already carries the cookie — don't manually pass `cookies=`.

## Asserting Inertia pages

Use `InertiaPage.from_response(resp)` or `inertia_page(resp)` from
`simple_module_test` for either an HTML document or an `X-Inertia` JSON page:

```python
from simple_module_test import inertia_page


async def test_orders_page(authenticated_client):
    await authenticated_client.post("/api/orders/", json={"name": "First"})
    await authenticated_client.post("/api/orders/", json={"name": "Second"})

    resp = await authenticated_client.get("/orders/")
    assert resp.status_code == 200
    page = inertia_page(resp)
    page.assert_component("Orders/Browse").has("items", count=2)
    page.where("items.0.id", lambda value: value > 0).missing("secret")
    # If your custom view registers a deferred prop (not in the starter scaffold):
    # page.deferred("default", "stats")
    # loaded = await page.load_deferred(authenticated_client, "default")
    # loaded.has("stats")
```

Assertions chain and use dot paths into props, including list indices. `where`
accepts a value or predicate; `assert_url` and `assert_version` check page fields.
`reload_only(client, *props)`, `reload_except(client, *props)`, and
`load_deferred(client, group=None)` send the correct Inertia version and partial
headers. Each returns a new page with the server's response, without merging it
into the original props; omitting a deferred group loads all advertised groups.
No fixture is needed. Metadata is available as `deferred_props`, `merge_props`,
`prepend_props`, `deep_merge_props`, `match_props_on`, `once_props`, `scroll_props`,
`shared_props`, `rescued_props`, `encrypt_history`, and `clear_history`.

## Single-test / focused runs

```bash
# One file
uv run pytest modules/orders/tests/web/crud/test_orders_crud.py

# One test
uv run pytest modules/orders/tests/web/crud/test_orders_crud.py::TestService::test_create

# One JS test
npx vitest run packages/ui/src/components/StatCard.test.tsx
```

`make test` runs `test-py` then `test-js`. `make test-py` (`uv run pytest`) runs Python tests; `make test-js` runs `npm test` (`vitest run --passWithNoTests`) in the framework repository and `npm run test --if-present` in scaffolded apps (a no-op until you install `vitest` and add a `"test"` script to `package.json`). In the framework repository, place module frontend tests under `modules/<name>/tests-js/` (or next to sources under `packages/**` and `host/client_app/**` — see `vitest.config.mts`).

## E2E tests (Playwright)

E2E tests live in `tests/e2e/` behind the `e2e` marker. They drive a real Chromium browser against a running stack:

```bash
make dev                              # in one terminal: docker up + API + Vite
uv run playwright install chromium    # one-time, per machine
make test-e2e                         # in another terminal
```

Env vars they read (defaults in parens): `E2E_BASE_URL` (`http://localhost:8000`), `E2E_USERNAME` (`admin@example.com`), `E2E_PASSWORD` (`admin`), `E2E_USER_ID` (optional — enables the password-reset test).

Token-minting helpers in `tests/e2e/conftest.py` derive keys from the same explicit `SM_SECRET_KEY` as the server (token-minting tests skip without it), so you don't need to scrape the console mail log to grab a verify link.

## Module-test layout

Each module ships its own `tests/` next to its package:

```
modules/orders/
├── orders/                  # package
└── tests/
    ├── conftest.py
    └── web/crud/test_orders_crud.py  # imports orders.web.service
```

Tests mirror `tests/<area>/<feature>/` and have no `__init__.py`. The plugin
defaults to importlib mode, so `test_*.py` basenames may repeat. Keep shared fixtures at `modules/<name>/tests/conftest.py`.
Pytest recurses from the tests root; JS tests stay in `tests-js/`.

The plugin ignores project dotenv files; leave `.env` in place. Exported environment
variables still apply. Add support directories explicitly to pytest's `pythonpath` for
plain helper imports and `pytest_plugins`. To enforce layout, call the public
`simple_module_test.assert_module_layout(project_dir, package_name)` helper from a test;
pass `domain_areas` for named domain directories.

The directory must be listed in the root `pyproject.toml` under `[tool.pytest.ini_options].testpaths` for `make test` to pick it up. Both `smpy create-module` and `make new-module name=<name>` add this entry (via `simple_module_cli.scaffold.framework_repo.update_root_pyproject`); if you scaffolded a module by hand, add it.

## Pitfalls

- **Forgot to use the `db_session` / `app` fixture and called your service with a hand-rolled engine.** The `AuditMixin` / soft-delete / tenant listeners aren't registered on a bare engine — your test passes locally and breaks on the next person's clone. Always go through the fixtures.
- **Reused the same `db_session` across tests via `module`/`session` scope.** The fixture is function-scoped on purpose: in-memory SQLite is per-connection, and shared state across tests masks ordering bugs. Don't widen the scope.
- **Asserted on `auth.user` in a test that uses `client` (not `authenticated_client`).** Without the seeded admin and signed cookie, `auth.user` is `None`. Use `authenticated_client`.
- **Marked an async test with `@pytest.mark.asyncio`.** Redundant under `asyncio_mode = "auto"`; remove it.
- **Ran `make test` to validate an e2e change.** The default suite excludes the `e2e` marker. Use `make test-e2e` (with `make dev` running) for those.
- **CI green but `make test-e2e` fails locally.** E2E isn't part of `make test` or PR CI by default — verify Playwright tests against a live `make dev` before relying on them.

## Related skills

- **simple-module-database** — what `db_session` actually wires up (mixins, listeners)
- **simple-module-doctor** — why `db_session` stamps `alembic_version` (avoids SM010 at app startup)
- **simple-module-creating** — module scaffolding adds the `tests/` entry to `testpaths`
