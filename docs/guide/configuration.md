# Configuration

Runtime configuration has **two** sources, in order of precedence:

1. **Environment variables** (`SM_*`) — read at boot, before the DB connection is open. Use for bootstrap plumbing (DB URL, secret key, feature-flag overrides for tests).
2. **DB-backed settings** — edited from `/admin/settings/` at runtime. Use for everything else: SMTP creds, storage backends, module-specific toggles.

Most deployments only need `SM_DATABASE_URL` in the environment — everything else is configurable from the admin UI.

## Framework env vars (bootstrap)

Prefix is always `SM_`. These are the pre-DB knobs read by `simple_module_hosting.config.bootstrap_settings.BootstrapSettings` (pydantic) at startup — they're needed to open the DB, sign cookies, or configure the process, so they can't live in the DB-backed store.

| Variable | Default | Notes |
|---|---|---|
| `SM_DATABASE_URL` | `sqlite+aiosqlite:///./app.db` | **Required in production.** Async URL. Postgres: `postgresql+asyncpg://…` Relative sqlite paths resolve against the project root (the `.env` location), not the cwd. |
| `SM_ENVIRONMENT` | `development` | Any value other than `development`, `test`, `testing` triggers strict discovery + placeholder-secret checks. |
| `SM_SECRET_KEY` | generated and stored | Optional root for sessions and derived users token keys; an explicit value wins and is never copied into the DB. |
| `SM_VITE_DEV_URL` | `http://localhost:5050` | Dev only — where the Vite HMR client connects. `smpy dev` chooses a free port and overrides this value for both children; pin it with `--vite-port`. Direct/manual launches may still supply the URL explicitly. |
| `SM_DEBUG` | `false` | Enables debug mode (shows tracebacks in HTTP responses). |
| `SM_LOG_LEVEL` | `INFO` | `DEBUG`/`INFO`/`WARNING`/`ERROR` |
| `SM_LOG_FORMAT` | `json` | `json` (structured) or `text`. |
| `SM_MODULES_ENABLED` | unset (all enabled) | Comma-separated allow-list to disable modules without uninstalling them. |
| `SM_AUTH_PUBLIC_PATHS` | `[]` | JSON array of anonymous-access path prefixes — a host-level escape hatch. Modules should prefer the `register_public_routes` hook. |
| `SM_REDIS_URL` | unset | Optional. Shared store for the rate limiter (and the background-tasks broker). Unset means per-worker in-process counters. See [request guards](../framework/request-guards.md). |

Request guards (`max_request_body_bytes`, `rate_limit_public`, `rate_limit_authenticated`) are DB-backed host settings read at boot; changing them needs a restart. Multi-tenancy (`multi_tenant`, `tenant_header`) and i18n (`i18n_default_locale`, `i18n_supported_locales`, `i18n_cookie_name`) are **DB-backed host settings** now, not env vars — edit them under `host` at `/admin/settings/`. (`smpy new --tenancy` still writes `SM_MULTI_TENANT=true` into `.env.example` as a scaffold convenience, and tests can override these.)

## Database bootstrap knobs

Only change if you know what you're doing — these must be set *before* the DB connection opens, so they can't live in the DB-backed settings store.

| Variable | Default | Notes |
|---|---|---|
| `SM_DB_POOL_SIZE` | `4` | SQLAlchemy `pool_size` |
| `SM_DB_MAX_OVERFLOW` | `6` | SQLAlchemy `max_overflow` |
| `SM_DB_POOL_PRE_PING` | `true` | Test connections before use |
| `SM_DB_IDLE_SESSION_TIMEOUT_MS` | `30000` | PostgreSQL 14+ idle timeout outside transactions. Use zero for older servers or PgBouncer transaction pooling. |
| `SM_DB_POOL_RECYCLE` | `1800` | Check connection age at checkout |

## Internationalization

These are **DB-backed host settings** (under `host` in `/admin/settings/`), not env vars.

| Setting | Default | Notes |
|---|---|---|
| `i18n_default_locale` | `en` | Must be in `i18n_supported_locales`. |
| `i18n_supported_locales` | `["en"]` | List of supported locales, e.g. `["en", "es", "de"]`. |
| `i18n_cookie_name` | `locale` | Cookie that stores the user's selected locale. |

## Users module

Only the first-boot **bootstrap seed** is read from the env (prefix `SM_USERS_*`). Signup policy and base URL are DB-backed settings (edit them under `users` at `/admin/settings/`); the mailer and SMTP credentials live under `mail`.

| Variable | Default | Notes |
|---|---|---|
| `SM_USERS_BOOTSTRAP_EMAIL` | unset | Auto-creates an admin if set **and** `users_user` is empty. |
| `SM_USERS_BOOTSTRAP_PASSWORD` | unset | Paired with the email above. |
| `SM_USERS_BOOTSTRAP_USER_EMAIL` | unset | Optional second, non-admin seed user. |
| `SM_USERS_BOOTSTRAP_USER_PASSWORD` | unset | Paired with the user email above. |

DB-backed users settings (defaults): `allow_signup=false` and blank `base_url`, which inherits `host.public_base_url`. An explicit Users origin overrides it. When both origins are blank, copied links remain relative and account emails are skipped with an ERROR log naming `host.public_base_url` / `SM_PUBLIC_BASE_URL`. Outgoing mail (SMTP host, credentials, sender address) is configured in the [`mail` module](/modules/mail), not under Users.

## Background tasks (Celery)

The broker/result settings are DB-backed (under `background_tasks` in `/admin/settings/`) with the defaults below. The generated `docker-compose.yml` sets one `SM_REDIS_URL` on the app, `worker` and `beat` containers; it seeds the broker and result backend so they reach the in-container `redis` service. `SM_BG_TASKS_BROKER_URL` / `SM_BG_TASKS_RESULT_BACKEND` stay available as explicit overrides, for example for a non-Redis broker.

| Setting | Default | Notes |
|---|---|---|
| `broker_url` | `redis://localhost:6379/0` | Celery broker. |
| `result_backend` | `redis://localhost:6379/1` | Celery result backend. |

## DB-backed settings

After upgrading from an older deployment, import existing `SM_*` values into the DB settings store once:

```bash
uv run smpy settings import-from-env
```

This is idempotent — it only seeds keys that don't have a DB override yet. An
app that is already running keeps the values it loaded at start-up, so restart it
after an import.

From then on, edit at `/admin/settings/` (requires the `settings.manage` permission). Changes apply immediately; no restart needed.

## Per-module settings convention

When you write your own module, declare settings as a `DbBackedSettings` subclass (`simple_module_core.settings.settings_base`; constructor + DB, no env source) and register it from `register_settings(app)` with `register_module_settings`, which mounts your services object on `app.state.<module_lower>` (the lowercase package name) and lets the host hydrate it from the database before `on_startup`.

```python
# modules/orders/orders/core/settings.py
from pydantic_settings import SettingsConfigDict
from simple_module_core.settings.settings_base import DbBackedSettings


class OrdersSettings(DbBackedSettings):
    model_config = SettingsConfigDict(extra="ignore")

    max_items_per_order: int = 100


# modules/orders/orders/core/services.py
from dataclasses import dataclass
from orders.core.settings import OrdersSettings


@dataclass
class OrdersServices:
    settings: OrdersSettings


# modules/orders/orders/module.py
from simple_module_core.settings.module_settings import register_module_settings


class OrdersModule(ModuleBase):
    def register_settings(self, app: FastAPI) -> None:
        from orders.core.services import OrdersServices
        from orders.core.settings import OrdersSettings

        register_module_settings(
            app, "orders", OrdersSettings, lambda s: OrdersServices(settings=s)
        )
```

If you override `register_settings` but don't write to `app.state.<module_lower>`, diagnostic `SM012` warns in dev. See [Settings & app.state](/framework/settings) for details.

## Placeholder-secret check

Outside development and testing, boot refuses the shipped root placeholder. Leave `SM_SECRET_KEY` unset to generate and store a strong root key, or set it explicitly.
