# Fixtures

The `simple_module_test` plugin provides app-level fixtures that every test directory inherits — auto-loaded via its `pytest11` entry point, so installing the package is enough (no `conftest.py` import needed). Everything you need for a typical integration test — app, DB session, HTTP client, authenticated client — is already wired up.

The plugin ignores the invoking project's `.env` before importing conftests or
collecting tests, through both the core dotenv parser and pydantic settings.
Leave local dotenv files in place. Exported environment variables still apply;
temporary dotenv files created by configuration tests can still be read.
The `settings` fixture pins `vite_dev_url` to `http://localhost:5050`.

A module in its own repo has no host, so the plugin points `SM_PROJECT_ROOT` at a
built-in stub host (a root template and an empty Alembic folder) when no host is
at or above the working directory. An exported `SM_PROJECT_ROOT` always wins.

## Available fixtures

| Fixture | Scope | Returns | Use when |
|---|---|---|---|
| `settings` | function | `Settings` | You need to read the in-memory test settings (SQLite, `multi_tenant=True` unless `sm_test_multi_tenant = false`). |
| `db_state` | function | `DatabaseState` | Low-level access to engines / sessions outside a request. |
| `engine` | function | `AsyncEngine` | You need the raw async engine (rare). |
| `db_session` | function | `AsyncSession` | Unit-testing a service. Tables created, Alembic head stamped. |
| `app` | function | `FastAPI` | Endpoint tests that don't need an HTTP client. |
| `client` | function | `httpx.AsyncClient` | Anonymous HTTP calls to the app. |
| `authenticated_client` | function | `httpx.AsyncClient` | Admin-scoped HTTP calls — carries a signed session cookie. |
| `tenant_client` | function | factory `tenant_client(role="owner", *, tenant_id=None, email=None)` | HTTP calls as a fresh user holding `role` in a new (or the given) tenant, with it active. Yields `(client, tenant_id, user_id)`. Needs the `users` and `tenants` modules. See [Multi-tenancy](/framework/multi-tenancy#testing). |
| `captured_mail` | function | `CapturedMail` | Asserting on outgoing mail: installs a recording sender (`.messages`, `.to(address)`) as the process mail sender. |
| `clock` | function | `TestClock` | Freezing or advancing `simple_module_core.runtime.datetimes.utcnow()` (`freeze()`, `advance()`, `reset()`, `.now`, `.timestamp()`). |
| `override_flags` | function | `FlagOverrides` | Overriding feature flags on `app.state.sm.feature_flags` (system or per-tenant) with automatic teardown restore. |
| `captured_tasks` | function | `CapturedTasks` | Recording `enqueue_after_commit` and Celery dispatches (`.calls`, `.clear()`, `.assert_enqueued(...)`) without executing tasks. |
| `oidc_test_issuer` | function | `OidcTestIssuer` | Testing an OpenID Connect sign-in without an IdP: an RSA signing key with `jwks()`, `discovery()` and `sign(claims)`. |

All fixtures are **function-scoped** — each test gets its own. The SQLite database is in-memory; tearing down and re-creating is cheap. The first schema each process builds is kept as a template and copied into every later empty in-memory database with SQLite's backup API, so `CREATE TABLE` runs once per worker rather than once per test (`simple_module_test.db._sqlite_template`). A database that already has tables is never overwritten. Those engines also share one SQLAlchemy dialect and compiled-statement cache (`simple_module_test.db._compile_cache`), so SQL compiled in one test is reused by the next; the cache key carries no data, only statement structure. The patch applies to the whole pytest process; set `SM_TEST_SEPARATE_COMPILE_CACHES=1` to skip it.

## Postgres

Set `SM_TEST_DATABASE_URL` to an async Postgres URL to use Postgres instead of
in-memory SQLite. `make test-py-pg` uses the same variable (defaulting to the
local `sm_test` database) and runs 4 workers by default. Under xdist each worker uses its own
`<database>_gw<N>` database, creating it if needed (the role needs `CREATEDB`).
`PYTEST_WORKERS=0 make test-py-pg` runs serially against the named database.

Each test starts with empty tables. The schema is built once per process and
rebuilt only when changed; Postgres fixtures do not create a separate database
per test. When reusing a schema, all model tables are emptied in one
`TRUNCATE <tables> RESTART IDENTITY RESTRICT` statement. This bypasses row-level
`DELETE` triggers, including guards that reject deletion of immutable rows.
Statement-level `TRUNCATE` triggers (including `BEFORE TRUNCATE`) still fire and
can reject the reset. Public-schema sequences are also reset to 1, including
sequences not owned by a table column, which `RESTART IDENTITY` does not reset.
Foreign-key references from tables outside the model-table list reject the
reset rather than implicitly emptying those tables. `TRUNCATE` takes exclusive
table locks until the reset transaction completes; a transaction-local five-second
lock timeout makes leaked read transactions fail setup rather than hang it.
Keep using separate databases per xdist worker. The default in-memory SQLite
fixtures copy a schema template into fresh databases instead of running this reset.

Connections use `NullPool` because pytest-asyncio gives each test
its own event loop. Use `-p no:anyio` when invoking pytest directly on Postgres;
the Make target already includes it.

### Checking PostgreSQL connection returns

This repository enables `simple_module_test.db.checkouts` in its root
`conftest.py`. Other projects can add that module to `pytest_plugins`.
With a PostgreSQL test URL, a checkout still held after test teardown fails
the test. Idle connections already back in the pool are allowed. The guard
observes SQLAlchemy's PostgreSQL drivers in the pytest process, including
worker threads. Separate processes need their own checks.

A balanced return count cannot tell you whether the checkout was held during
a slow operation. For that, use a real single-connection pool with no overflow
and assert its checked-out count at the handoff to external work.

## `settings`

A pre-built `Settings` object using the in-memory SQLite URL and `multi_tenant=True`. Most tests don't use it directly — the `app` fixture consumes it.

```python
def test_settings_defaults(settings):
    assert settings.multi_tenant is True
    assert settings.database_url.startswith("sqlite")
```

### Multi-tenancy in tests

`multi_tenant=True` is the public default, so the tenant middleware and the
`X-Tenant-ID` header paths are exercised out of the box. It is **not** read from
your app's `.env` (the plugin ignores dotenv files), so an app without the
`tenants` module is tested as a multi-tenant one: row policies see no active
tenant and treat every caller as anonymous (`403 Sign in to ...`), and writes to
tenant-scoped tables such as `StoredFile` raise `MissingTenantError`. The
`SM025` warning in the test log is the only hint.

Turn it off for the whole suite with a pytest option; `smpy new` writes it for you
when you scaffold without `--tenancy`:

```toml
# pyproject.toml
[tool.pytest.ini_options]
sm_test_multi_tenant = false
```

For one test, build your own settings instead of using the fixture:

```python
from simple_module_hosting.config.settings import Settings

settings = Settings(multi_tenant=False, ...)  # see simple_module_test.app._settings for the rest
```

The option only changes the `settings` fixture (and so `app`, `client` and
`authenticated_client`). It defaults to `true`; nothing changes for a project that
does not set it.

### File uploads in tests

`file_storage`'s filesystem backend defaults to `./uploads` relative to the working
directory. The plugin resolves that **default** to a per-test temporary directory
whenever `simple_module_file_storage` is installed, so a test never writes into
the app's real `uploads/`. A test that sets `fs_root_path` itself keeps its own
path.

## `db_session`

The workhorse. Creates a fresh in-memory DB, gives it every module's tables (iterating `all_module_bases` and calling `base.metadata.create_all` the first time in a process, copying that schema afterwards), stamps `alembic_version` at head, and yields an `AsyncSession`.

```python
from decimal import Decimal
from orders.models import Order


@pytest.mark.asyncio
async def test_create_order(db_session):
    order = Order(customer_email="a@b.c", total=Decimal("1"))
    db_session.add(order)
    await db_session.flush()
    assert order.id is not None
```

Notes:

- **Tables are created directly from model metadata** (not `alembic upgrade`). This keeps tests fast. Alembic migrations are exercised separately — see [Migrations § Testing](/database/migrations).
- Stamping `alembic_version` at head means the boot-time migration check in the `app` fixture passes. If you change this, expect `SM010` to fail every test.
- Each test gets a fresh DB — no transaction-rollback trickery.

## `app`

Calls `create_app(settings)` and starts the lifespan. All modules are discovered, middleware is installed, `register_*` hooks run. Returns the `FastAPI` instance with a started lifespan; the fixture teardown closes it.

Useful for tests that exercise framework registrations:

```python
@pytest.mark.asyncio
async def test_menu_registered(app):
    menus = app.state.sm.menu_registry
    assert any(m.key == "orders" for m in menus.items())
```

## `client`

An `httpx.AsyncClient` pointed at the `app` via `ASGITransport`. No auth cookie.

```python
@pytest.mark.asyncio
async def test_landing_page(client):
    r = await client.get("/")
    assert r.status_code == 200
    assert "Welcome" in r.text
```

For endpoints that return JSON:

```python
r = await client.get("/api/orders")
assert r.json() == []
```

401 / 403 are expected for authenticated endpoints — use `authenticated_client` instead.

## `authenticated_client`

Same as `client`, but the fixture also:

1. Seeds an admin user via `users.core.bootstrap.create_admin(...)`.
2. Forges a signed session cookie for that user.
3. Attaches the cookie to the client.

> Because it seeds via `users.core.bootstrap`, this fixture requires the `users` module to be installed (the import is deferred to the fixture body, so the rest of the plugin loads without it). Apps scaffolded by `smpy` include `users`.

```python
@pytest.mark.asyncio
async def test_create_order_as_admin(authenticated_client):
    r = await authenticated_client.post(
        "/api/orders/",
        json={"name": "Widget"},
    )
    assert r.status_code == 201
```

The admin has `*` permission (via `DEFAULT_ROLE_PERMISSIONS["admin"]`), so it bypasses every `RequiresPermission` check. For tests that require a less-privileged principal, create a separate user and sign in via the login endpoint:

```python
async def test_non_admin_denied(app, client):
    from users.core.bootstrap import create_standard_user

    # Seed into the app's own database (under the default in-memory SQLite setup,
    # `db_session` uses a separate DB from `app` and `client`).
    async with app.state.sm.db.session_factory() as session:
        await create_standard_user(session, email="u@e.com", password="x" * 12)

    login = await client.post(
        "/api/users/auth/login", data={"username": "u@e.com", "password": "x" * 12}
    )
    assert login.status_code in (200, 204)

    r = await client.post("/api/orders/", json={"name": "Widget"})
    assert r.status_code == 403
```

## Fixture composition

Fixtures compose the expected way — `client` and `authenticated_client` depend on `app`, which depends on `settings` (and creates its own tables on `app.state.sm.db.engine`). The `db_session` / `engine` fixtures depend on `db_state`, which builds its own in-memory engine independent of `settings`. Request only the fixture you need; the DAG pulls in the rest.

Adding your own fixtures at module level:

```python
# modules/orders/tests/conftest.py
import pytest
from orders.service import OrderService


@pytest.fixture
def order_service(db_session):
    return OrderService(db_session)
```

Now every test in `modules/orders/tests/` can take `order_service` as a parameter.

## Overriding dependencies

FastAPI dependency overrides work as usual:

```python
@pytest.mark.asyncio
async def test_with_mock_mailer(app, authenticated_client):
    from users.web.deps import _mailer

    captured = []

    def fake_mailer():
        return type("Mailer", (), {"send": lambda *a: captured.append(a)})()

    app.dependency_overrides[_mailer] = fake_mailer

    await authenticated_client.post("/api/users/admin/invite", json={"email": "x@y.z"})
    assert len(captured) == 1
```

Overrides applied to `app` persist for the lifetime of the fixture — no need to clean up; the next test gets a fresh `app`.

## Time-sensitive tests

Use the `clock` fixture (`TestClock`), which installs a `ContextVar`-scoped override inside `simple_module_core.runtime.datetimes.utcnow()` and resets automatically on teardown:

```python
from datetime import UTC, datetime

from simple_module_core.runtime.datetimes import utcnow


async def test_expiring_token(clock):
    clock.freeze(datetime(2026, 1, 1, 12, 0, tzinfo=UTC))
    issued_at = utcnow()
    assert issued_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    clock.advance(minutes=15)
    assert utcnow() == datetime(2026, 1, 1, 12, 15, tzinfo=UTC)
    assert clock.now == datetime(2026, 1, 1, 12, 15, tzinfo=UTC)
```

`clock.freeze(...)` accepts an aware `datetime`, an ISO-8601 string with an offset, or `None` (freezes at the current UTC instant, or keeps the existing frozen instant if already frozen); naive datetimes (including `tzinfo` implementations whose `utcoffset()` returns `None`) raise `ValueError`. `clock.advance(...)` accepts seconds, a `timedelta`, or `seconds=`/`minutes=`/`hours=`/`days=` keyword arguments. `clock` controls `simple_module_core.runtime.datetimes.utcnow()` (note that `AuditMixin.created_at` uses `datetime.now(UTC)` directly as its column default) and never monkeypatches `time.monotonic` — pass `clock.timestamp` to helpers that accept a float clock callable (such as `InProcessLeaseBackend` or `InProcessWindowStore`). Activating a clock override when `SM_ENVIRONMENT` is outside `development`/`testing` raises `RuntimeError`.

Don't rely on `datetime.now()` assertions with tolerance windows — they're flaky and slower to read.

## Selective fakes (`override_flags`, `captured_tasks`)

`override_flags` wraps `app.state.sm.feature_flags` (`FeatureFlagRegistry.set_override`) with automatic teardown restoration and zero coupling to the `feature_flags` module:

```python
async def test_beta_endpoint(authenticated_client, override_flags):
    override_flags("orders.beta_export", True)
    resp = await authenticated_client.get("/api/orders/export")
    assert resp.status_code == 200

    with override_flags("orders.beta_export", False, tenant_id="tenant-1"):
        ...
```

For a standalone `FeatureFlagRegistry` or an app built with `create_app(...)`, instantiate `FlagOverrides(target)` directly.

`captured_tasks` intercepts Celery dispatch (`Celery.send_task`, `Task.apply_async`, and `Signature.apply_async`) so tests can verify background dispatches without running eager task bodies, while keeping `enqueue_after_commit` transaction commit/rollback semantics intact:

```python
async def test_export_enqueues_job(authenticated_client, captured_tasks):
    resp = await authenticated_client.post("/api/orders/export")
    assert resp.status_code == 202
    captured_tasks.assert_enqueued("orders.build_export", count=1)
    captured_tasks.clear()
    captured_tasks.assert_not_enqueued()
```

## Mocking external services

For HTTP, SMTP, storage backends — mock at the boundary with `httpx_mock`, `aiosmtpd`, or a service-registered fake. **Don't** monkeypatch the module you're testing; its behavior is what's under test.

For mail, request `captured_mail` instead of mocking SMTP: everything sent through `simple_module_core.mailer.mail` lands in `captured_mail.messages` as `MailMessage`s. `CapturedMail(delivers_email=False)` installed with `install_mail_sender` exercises the "share the link by hand" paths. The process sender is reset after every test, so one test's sender never reaches the next.

Example with `httpx_mock`:

```python
@pytest.mark.asyncio
async def test_webhook_delivery(httpx_mock, db_session):
    httpx_mock.add_response(url="https://example.com/hook", status_code=200)
    await deliver_webhook(db_session, "https://example.com/hook", {"id": 1})
    assert httpx_mock.get_request().content == b'{"id": 1}'
```

For an OpenID Connect sign-in, serve an `OidcTestIssuer` (from `simple_module_test`, or the `oidc_test_issuer` fixture) through `httpx_mock`: its discovery document, its JWKS and a token response carrying `issuer.sign({...})`. `sign` fills `iss`, `iat` and `exp`; a claim set to `None` is left out. `modules/users/tests/oauth/devidp/` drives a whole Microsoft sign-in this way.

## Parametrization

Standard pytest:

```python
@pytest.mark.parametrize(
    "status,expected",
    [
        ("pending", 200),
        ("shipped", 200),
        ("invalid", 422),
    ],
)
@pytest.mark.asyncio
async def test_status_transitions(authenticated_client, status, expected):
    r = await authenticated_client.patch("/api/orders/1", json={"status": status})
    assert r.status_code == expected
```

## Asserting Inertia pages

Import `InertiaPage` or its short form `inertia_page` from `simple_module_test`.
Both read an `httpx.Response` containing either an `X-Inertia` JSON page or the
initial HTML document's `<script data-page="app" type="application/json">`.
Invalid responses raise `AssertionError` with a diagnostic message.

```python
from simple_module_test import InertiaPage, inertia_page


async def test_orders_page(authenticated_client):
    await authenticated_client.post("/api/orders/", json={"name": "First"})
    await authenticated_client.post("/api/orders/", json={"name": "Second"})

    response = await authenticated_client.get("/orders/")
    assert response.status_code == 200
    page = InertiaPage.from_response(response)
    page.assert_component("Orders/Browse").assert_url("/orders/")
    page.has("items", count=2).where("items.0.id", lambda value: value > 0)
    page.has("auth.user.email").missing("internal_token")

    # An equivalent short form, useful for a single assertion:
    inertia_page(response).assert_version(page.version)

    # Partial reloads work on any view prop:
    without_items = await page.reload_except(authenticated_client, "items")
    without_items.missing("items")

    # Optional / deferred props (if your custom view registers them beyond the starter scaffold):
    # details = await page.reload_only(authenticated_client, "details")
    # details.has("details")
    # page.deferred("default", "stats")
    # loaded = await page.load_deferred(authenticated_client, group="default")
    # loaded.has("stats")
```

`has`, `missing`, and `where` address props with dot paths, including list indices.
`where` accepts either an expected value or a predicate. Assertions return the
same page for chaining; failed lookups show the keys available at that path.
`deferred(group, *props)` checks group membership. `load_deferred(client)` loads
all advertised groups; a page without deferred props requires no request.

Follow-up requests use the page's URL, component, and asset version, and return
new `InertiaPage` objects containing the server's partial response. They do not
merge props into the original page. Inspect protocol metadata through
`deferred_props`, `merge_props`, `prepend_props`, `deep_merge_props`,
`match_props_on`, `once_props`, `scroll_props`, `shared_props`, `rescued_props`,
`encrypt_history`, and `clear_history`.
