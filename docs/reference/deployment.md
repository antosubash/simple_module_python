# Deployment

The default production deployment runs two Uvicorn workers on PostgreSQL (or one on SQLite in newly scaffolded Docker images, Compose setups and non-reloading Python launches) behind a reverse proxy. Celery workers run separately when enabled.

## Production checklist

Before serving traffic:

- [ ] `SM_ENVIRONMENT` set to something other than `development`/`testing` (those two are the only values treated as non-prod).
- [ ] Root signing key is persisted in the database, or pinned with a strong `SM_SECRET_KEY`.
- [ ] `SM_DATABASE_URL` points at Postgres (`postgresql+asyncpg://`), not SQLite.
- [ ] `alembic upgrade heads` run against the production DB.
- [ ] Frontend built (`npm run build` → `static/dist/`) and bundled into the image — outside `development`/`testing`, the app renders assets from the Vite manifest, not a dev server (see [Static assets](#static-assets)).
- [ ] App boot in a non-development `SM_ENVIRONMENT` starts clean. Module discovery runs strict (missing/invalid `meta` and entry-point failures raise), and the migration check (SM010) aborts boot — so a successful start covers those. The full page/locale/auth-provider diagnostic suite only runs in development, so do a clean dev boot before shipping (see [diagnostic codes](/reference/diagnostic-codes)).
- [ ] Admin bootstrap complete — an admin user exists and can log in.
- [ ] Reverse proxy forwards `X-Forwarded-Proto`/`X-Forwarded-For`; configured with `--proxy-headers`.
- [ ] `SM_PUBLIC_BASE_URL` set to your public `https://` origin (scaffolded `.env` files default to `http://localhost:8000` for local development, which must be overridden before sending production verification or password-reset emails).
- [ ] HTTPS in front of the app. Outside `development`/`testing` the session cookie is `Secure`, so a browser reaching the app over plain HTTP never sends it back and sign-in fails (see [Session cookie](#session-cookie)). Behind a TLS terminator, set `SM_TRUSTED_PROXY` too.
- [ ] Log destination configured (`SM_LOG_FORMAT=json` + log shipping).

## Build

### This repo's own app

The framework repo ships a default image at the root — `./Dockerfile` — that
builds the reference app (host + every bundled module) and serves it with
uvicorn. It is standalone: SQLite under `/app/data`, no Postgres and no Redis
needed to boot.

```bash
make docker-app             # build ./Dockerfile and run it on :8000
make docker-compose-app     # same image via the `app` service in docker-compose.yml
```

`docker/entrypoint.sh` runs `alembic upgrade heads` before app startup. The host
then generates and stores the root key when unset, so sessions and derived users
token keys survive restarts on the same database volume. An explicit
`SM_SECRET_KEY` still wins. The entrypoint also seeds `admin@example.com` with a randomly generated password
logged by the users module only when the first admin is created, unless
`SM_USERS_BOOTSTRAP_EMAIL` / `_PASSWORD` say otherwise. Store generated credentials securely and restrict access to logs.
The seed only lands while the users table is empty, so it never overwrites an
existing account; credentials generated on later starts do not reset passwords.
An explicit `changeme` password is refused in production. The checklist above still applies: that image is a demo/local
target, not a production deployment (SQLite).

That image carries no Celery: the build passes
`--no-install-package simple-module-background-tasks`, so the module has no
entry point to discover and the web process needs no broker at all. Background
jobs are the `worker` / `beat` services in `docker-compose.yml`
(`docker/worker.Dockerfile`), which is where a second process and a Redis
belong. Drop that flag and set `SM_REDIS_URL` to the Redis service URL to
put tasks back in the web image.

Build generation passes `--allow-removals` for this image because it intentionally
excludes that module's i18n namespace. Other builds retain the namespace-removal
guard unless the same option is explicitly set.

The repo's worker and beat services use shared Redis on `devnet`. They pin
`SM_REDIS_URL`, `SM_BG_TASKS_BROKER_URL` and `SM_BG_TASKS_RESULT_BACKEND` to
`redis://redis:6379/4` so legacy localhost values loaded from the host `.env`
cannot take precedence. The standalone `app` service does not load that env file
and needs no Redis connection.

### Scaffolded apps

**Every `smpy new` scaffold ships its own Docker assets** — you don't write these by hand:

| Path | What it is |
|---|---|
| `docker/host.Dockerfile` | Multi-stage app image (also used for the Celery worker/beat services) |
| `docker-compose.yml` | Stack matched to your `--db` choice, plus `redis`/`worker`/`beat` when `background_tasks` is installed |
| `.dockerignore` | Keeps `node_modules`, caches and local state out of the build context |
| `make docker-build` / `docker-up` / `docker-down` | Build, run and stop the stack |

```bash
make docker-up   # builds the image, applies migrations, serves on :8000
```

With background tasks selected, app, worker and beat each receive only
`SM_REDIS_URL=redis://redis:6379/0` for Redis connectivity. It seeds the Celery
broker and result backend, leases and shared rate limiting. `smpy docker add-worker`
copies this wiring from the existing worker. Use `SM_BG_TASKS_BROKER_URL` and
`SM_BG_TASKS_RESULT_BACKEND` only when per-field overrides are needed, such as
an AMQP broker with a non-Redis result backend. Production still refuses
localhost broker or result-backend URLs.

The compose file pins `SM_ENVIRONMENT=production` for the app service — a container has no Vite dev server, so development mode would emit asset tags pointing at nothing.

::: warning `SM_ENVIRONMENT=production` doesn't make the default stack production-ready
A default (SQLite) scaffold's compose file also pins `SM_DATABASE_URL=sqlite+aiosqlite:////app/data/app.db`, which fails the second item in the checklist above. That stack is for local and demo runs — a real deployment wants a `--db postgres` scaffold.

The reason it isn't just a URL swap: a migration history is **dialect-frozen at autogenerate time** (`sa.false()` renders as `DEFAULT 0` under SQLite, which Postgres rejects), so containers must run the same dialect the migrations were generated against. Moving an existing SQLite scaffold to Postgres means regenerating migrations against Postgres, not editing one env var.
:::

### Additional worker images

Put heavy Python dependencies in a module's optional extra (for example,
`[project.optional-dependencies]` with `gdal = ["GDAL"]`). Enable that extra
only in a dedicated worker image so the web image stays small:

```bash
smpy docker add-worker geo --queues geo --modules geo \
  --apt libgdal-dev --extras gdal
```

Run this in the project root with an existing `worker` service. It writes
`docker/worker-geo.Dockerfile` and `compose.worker-geo.yml`, then adds a marked
`include:` entry to `compose.yml` (or the scaffold's `docker-compose.yml`). The
Python-only image installs apt packages in both build and runtime stages and
inherits the existing worker's database, broker, volumes, and dependencies.
Repeat `--apt` and `--extras` for additional packages and extras. `--queues`
takes comma-separated queue identifiers. `--modules` takes comma-separated
top-level Python package names such as `geo` and includes them even when
their queues do not match. The option rejects dotted paths such as `geo.tasks`.
`--base` selects a compatible Debian-based Python image
(default `python:3.12-slim-bookworm`). The healthcheck
pings this worker through Celery. Use `--force` to regenerate an existing
worker's files; repeated runs never duplicate its include entry.

### Why the image has one builder stage

The obvious split — a Python stage and a Node stage — **cannot work here**. The Vite build imports `modules.generated.{ts,css}`, which `gen-pages` emits by inspecting the *installed Python modules*. A Node-only stage has no venv and no entry points, so it can't generate those files and the frontend build fails for any app with module pages.

So `docker/host.Dockerfile` keeps uv and Node in one builder stage and orders the work:

1. `uv sync --all-packages --no-dev` (deps first, then the real source, for layer caching)
2. `cd host && uv run --no-sync python -m simple_module_hosting gen --for-build` — syncs module JS dependencies, generates i18n keys, then writes page manifests and module imports
3. `npm run build` — the production bundle
4. `uv sync` once more, so hatch `force-include` picks up freshly built module `static/dist` output

The runtime stage is `python:3.12-slim-bookworm`, runs as a non-root `app` user (uid 10001), and carries a `HEALTHCHECK` against `/health`.

For a flat app, run the generation command from the project root without
`cd host`. The default frontend directory is `client_app`; pass
`--host-dir=host/client_app` when running from a workspace root instead.
The command is provided by runtime hosting and works after `uv sync --no-dev`;
`--no-sync` keeps `uv run` from reinstalling development dependencies.

API types are deliberately excluded from `--for-build`: they are committed
source files generated during development by `smpy gen` or
`smpy openapi gen-types`. A container build consumes them without booting an app
to regenerate its API schema. Development `smpy gen` uses the same frontend
step order with incremental caching, then generates API types. i18n precedes
pages because it can add generated key imports to the page manifest.

If you build your own image instead, keep that ordering — generate the frontend
inputs before running Vite so installed modules and their catalogs enter the bundle.

### Sizing the web process

New projects default `WEB_CONCURRENCY` to **one Uvicorn worker on SQLite** (avoiding multi-process write contention) in newly scaffolded Docker images (`docker/host.Dockerfile`), Compose setups and non-reloading Python launches, and **two Uvicorn workers** on PostgreSQL (as well as in the framework repository's own `./Dockerfile` and `docker-compose.yml`). Set `WEB_CONCURRENCY=1` for one process or increase it to suit your CPU and database budget. For example, run `WEB_CONCURRENCY=1 docker compose up app`. Development hot reload uses one worker.

When launching Uvicorn yourself, use `WEB_CONCURRENCY=2 uvicorn main:app` or pass `--workers 2`. Each process has its own in-memory caches and rate limits. Set `SM_REDIS_URL` for shared rate limits. Cross-worker [cache invalidation](../framework/invalidation.md) also requires the `background_tasks` module or another transport.

**Size the DB pool to the worker count.** Each worker keeps its own connection pool of up to `SM_DB_POOL_SIZE + SM_DB_MAX_OVERFLOW` (default `4 + 6 = 10`) connections. Two workers can therefore open **20 PostgreSQL connections per replica**. The deployment's ceiling is `workers × (pool_size + max_overflow)`. Keep that under the database's `max_connections` (Postgres default `100`) or workers will throw `asyncpg.TooManyConnectionsError: sorry, too many clients already` under load. Four workers at the defaults can open 40 connections. Reserve slots for other replicas, background workers, administration and other databases on the same instance. For larger fleets, put PgBouncer in front instead of growing every pool.

After a burst, two workers can retain up to 8 web connections for reuse.
PostgreSQL closes each after 30 seconds idle outside a transaction.
For PostgreSQL before 14 or PgBouncer transaction pooling, set
`SM_DB_IDLE_SESSION_TIMEOUT_MS=0` before startup. See [pool tuning](../database/tuning.md).
In PostgreSQL, `idle` means the backend is waiting outside a transaction.
Check the pool's checked-out count separately. Investigate sustained
`idle in transaction` sessions and their transaction age, especially after
requests finish. To limit a deployment to the reusable pool, set
`SM_DB_MAX_OVERFLOW=0` and load-test for checkout waits before rollout.

With `background_tasks` installed, task signals and sync task sessions can open a separate sync engine in each web or Celery process, with up to `SM_BG_TASKS_DB_POOL_SIZE + SM_BG_TASKS_DB_MAX_OVERFLOW` connections (default `2 + 3`). Each calling thread using the worker outbox session factory also owns an async engine, adding up to `min(1, SM_BG_TASKS_DB_POOL_SIZE) + min(2, SM_BG_TASKS_DB_MAX_OVERFLOW)` connections (default `1 + 2`). Under Celery's `prefork` pool this is one outbox engine per child; under `threads` it is one per calling task thread. In-process durable delivery and its recovery sweep reuse the app pool instead.

Both worker engine types read the same settings, including when worker helpers run in the web process. For a per-role Postgres `CONNECTION LIMIT`, budget the app pools, sync pools and every outbox thread's pool across all processes using that role. For example, `SM_BG_TASKS_DB_POOL_SIZE=1` and `SM_BG_TASKS_DB_MAX_OVERFLOW=0` limit each sync and worker outbox pool to one connection; they do not impose a role-wide limit.

### Migrations on container start

The container applies `alembic upgrade heads` once before starting Uvicorn. Note **`heads` (plural)**: a history that carries per-module `branch_labels` can end up with several heads, and `upgrade head` (singular) errors out when it does.

That default is right for a single container. Once you run more than one replica, move migrations to a one-shot job instead — see [Running migrations on deploy](#running-migrations-on-deploy).

## Running migrations on deploy

Once you run more than one replica, drop the `alembic upgrade heads` from the container's start command — concurrent replicas racing the same migration is exactly the failure it causes. Run it as a **one-shot job** before rolling the web tier instead:

```bash
# one-shot container — run from the host project (default workspace scaffold)
cd host && uv run alembic upgrade heads

# then roll web tier
kubectl rollout restart deployment/web
```

The boot-time migration check (`SM010`) will fail cleanly if web starts against an unmigrated DB.

## Process topology

For small deployments, one web container is plenty. Scale by adding:

- **Web replicas** — stateless; they share state via DB and Redis. Session cookies are signed, so any replica can serve any request.
- **Celery workers** — `SM_MODULES_ENABLED=background_tasks,<modules with tasks>` keeps workers lean. Run `uv run celery -A scripts.run_worker:celery worker -l info`.
- **Celery beat** (scheduler) — exactly one instance, separate deployment.

## Observability

### Logs

`SM_LOG_FORMAT=json` emits structured logs. Every line has a `correlation_id` (set by `CorrelationIdMiddleware`). Shipping to a central store (Loki / CloudWatch / Datadog) lets you trace a request across web and worker.

### Health checks

- `/health` — returns 200 with `{"status": "healthy", "migration": ...}` (includes the cached migration state). No dependency checks.
- `/health/live` — Kubernetes liveness. Returns 200 `{"status": "alive"}` if the process is up.
- `/health/ready` — readiness. Runs registered checks with `probe=True` (the default) concurrently and aggregates the worst status into the JSON body (`healthy`/`degraded`/`unhealthy`); `probe=False` checks are excluded. Each check has a 5 s deadline (`timed out`), and a failing check reports only its exception class name; the class is logged at WARNING and the full error at DEBUG. Answers 503 when the aggregate is `unhealthy` (same body); `healthy` and `degraded` answer 200. Configure Kubernetes `httpGet` readiness probes or load-balancer health checks to use this endpoint to detect readiness failures. The shipped web-container Docker healthchecks target `/health`, so this change does not affect them.

### Metrics

Not built in. The framework doesn't expose Prometheus metrics out of the box. If you need them, wrap `uvicorn` with `prometheus-fastapi-instrumentator` in your host bootstrap — it auto-scrapes endpoint latency/count.

## Session cookie

`SessionMiddleware` uses `SM_SECRET_KEY` for signing. The cookie is `HttpOnly` + `SameSite=Lax`, and `Secure` everywhere except `SM_ENVIRONMENT=development`/`testing`, so it never travels over plain HTTP — not even on the first request before HSTS is cached. CSRF defence rests on `SameSite=Lax`, which is why this matters.

The flag is the `session_cookie_secure` host setting (`SM_SESSION_COOKIE_SECURE`, or the settings editor; restart to apply). Unset means "on outside development/testing":

| Deployment | What to set |
|---|---|
| TLS terminated at a reverse proxy, app speaks plain HTTP to the proxy | Leave it unset. The browser sees HTTPS, which is all `Secure` needs. Set `SM_TRUSTED_PROXY` so the app also sees `https` as the scheme (OAuth callback urls, the locale cookie's `secure` flag, request logs). |
| HTTPS end to end | Leave it unset. |
| Browsers reach the app over plain HTTP on purpose (an internal network with no TLS) | `SM_SESSION_COOKIE_SECURE=false` — otherwise the browser drops the cookie and every sign-in bounces back to the login page. |
| Local development (`make dev`, e2e) over `http://localhost` | Nothing: development and testing default to off. |

**Symptom of a mismatch:** sign-in "succeeds" but every page bounces back to the login screen, and nothing fails in the request logs. The browser received a `Secure` cookie over `http://` and never sends it back. To make this visible, the app logs one `WARNING` per process (logger `simple_module_hosting.pipeline.session`) the first time a request reaches it over `http` for a non-loopback host while the cookie is `Secure`. The warning names both fixes: `SM_TRUSTED_PROXY` if a TLS proxy sits in front and the app is not trusting its `X-Forwarded-Proto`, or `SM_SESSION_COOKIE_SECURE=false` if browsers really do use plain HTTP. `localhost`, `*.localhost` and loopback IPs never trigger it, because browsers keep `Secure` cookies on those.

Rotate the secret by:

1. Deploying with a new `SM_SECRET_KEY`.
2. Existing sessions and derived reset/verification links become invalid. Users sign back in or request a new link.

There's no built-in key-rollover mechanism — if you need zero-downtime session rotation, fork `SessionMiddleware` to accept a list of keys (first = active, rest = verify-only).

## CSRF

Relies on `SameSite=Lax`. Browsers don't attach the cookie to cross-site POST/PUT/DELETE, so forged submissions land unauthenticated and get rejected at the permission check. No token middleware, no per-form token.

**Caveat:** `SameSite=Lax` does attach on top-level navigations. If you have state-changing GETs (you shouldn't — but), that's an attack surface. Keep side effects out of GET handlers.

## Reverse proxy

Minimum nginx:

```nginx
upstream app { server app:8000; }

server {
    listen 443 ssl http2;
    server_name your-domain.com;

    # TLS config here

    location / {
        proxy_pass http://app;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

Start `uvicorn` with `--proxy-headers` so it trusts `X-Forwarded-For` for client IP logging.

## Static assets

The Vite build outputs to `static/dist/` (the app mounts the `static/` dir at `/static`, so built assets live under `/static/dist/`).

`simpleModule()` from `@simple-module-py/vite-plugin` defaults Vite's `base` to
`/static/dist/` for builds and previews. This makes CSS font URLs and lazy-import
preloads use the same mount as the entry assets; development is unchanged.
An explicit `base` in your Vite config is preserved. If you override it, serve
the bundle at that URL too. Vite's manifest file paths remain relative to the
output directory, so hosting adds its `static/dist` prefix exactly once.

Serve static files via the reverse proxy directly for better performance:

```nginx
location /static/ {
    alias /var/www/app/static/;
    access_log off;
    expires 1y;
    add_header Cache-Control "public, immutable";
}
```

Vite emits filenames with content hashes, so long cache TTLs are safe.

### Production rendering & cache headers

Outside `development`/`testing` (i.e. any other `SM_ENVIRONMENT`), the app serves the built frontend instead of the Vite dev server:

- **Manifest-based Inertia rendering.** In dev/testing the page loads `main.tsx` from the Vite dev server; otherwise the app reads `static/dist/.vite/manifest.json` directly and emits content-hashed `<script>`/`<link>` tags. The adapter looks up Vite's entry key and prefixes its relative JS and CSS paths with `/static/dist/`, without rewriting the manifest. If **no** built manifest is found it logs a warning at boot; production page rendering then fails with a missing-manifest error. Build the frontend before serving production traffic.
- **Immutable cache headers, even through Uvicorn.** The app mounts `static/` with a `StaticFiles` subclass that sets `Cache-Control: public, max-age=31536000, immutable` on anything under `/static/dist/assets/` (Vite content-hashes those filenames, so the bytes for a URL never change). Non-hashed paths keep the default `ETag`/`Last-Modified`. Fronting `/static/` with nginx (above) is still recommended for throughput, but the immutable headers are correct even when assets are served straight from the app.

## Maintenance mode

Serve everyone but admins a 503 page while you do something disruptive — a long migration, a data backfill, a cutover.

Flip `maintenance_mode` on `HostSettings` at `/admin/settings/` under the host section. `maintenance_message` is an optional operator note shown on the page; leave it empty for generic translated copy.

It is a DB-backed flag rather than an env var **on purpose**: turning maintenance on must not require a redeploy, which is exactly the moment you least want one. It also means the switch takes effect on every worker immediately, with no rollout.

What stays reachable while the gate is closed:

| Still served | Why |
|---|---|
| Admins, everywhere | Someone has to reach the settings screen to switch it back off. |
| The auth provider's own routes | An admin who was signed *out* when the switch flipped must still be able to sign in. |
| `/health*` | So orchestrators don't kill the pod mid-maintenance. |
| `/static/`, `/i18n/` | Or the 503 page renders unstyled and untranslated. |
| Module `register_public_routes` rules | Branding's logo/favicon keep the page on-brand; deliberately-public webhooks and STAC/OGC reads keep working. Method-aware, so a GET-only public rule does not let a POST through. |

Everything else gets a 503 carrying `Retry-After: 3600`. The window is a guess by construction — the switch has no end time — but a client that backs off for an hour beats one that hammers.

Two behaviours worth knowing before you rely on it:

- **It fails open.** If the host settings can't be read, traffic passes through. A configuration gap taking the site down is the exact failure this feature would otherwise cause.
- **It is not a security boundary.** It gates on the admin check and the public-route rules, nothing more. Use it to keep users out of a half-migrated app, not to protect anything.

The 503 renders as a real maintenance page rather than the generic "service unavailable" incident copy, because the middleware marks the request as a planned outage. That distinction matters most when you set no message — which is the case where the page has nothing else to say.

## Zero-downtime deploys

1. Build new image.
2. Run `alembic upgrade heads` as a one-shot job.
3. `kubectl rollout restart deployment/web` (rolling).
4. Watch logs for `SM010` (would mean step 2 failed silently).
5. Rollback path: `kubectl rollout undo`; old pods come back up against the new DB. **Make sure** your migrations are backward-compatible for at least one release cycle (expand/contract pattern — see below).

### Expand / contract migrations

- Add a new column **nullable** in release N.
- Release N+1: start writing to the new column, still read from both.
- Release N+2: stop reading the old column; make the new one NOT NULL.
- Release N+3: drop the old column.

Each release is deployable on its own. Each rollback goes to a compatible previous release.

## Disaster recovery

- **DB backups** — Postgres point-in-time recovery via WAL archiving. Standard RDS / Cloud SQL options cover this.
- **Secrets** — back up the database containing the generated root key, or keep an explicit `SM_SECRET_KEY` recoverable from your secrets manager. Rotating the root invalidates sessions, derived reset/verification links and encrypted OIDC refresh tokens.
- **Sessions** — lost sessions mean users re-login; acceptable.
- **Uploads** — the `file_storage` module's `filesystem` backend is ephemeral. For production, point it at S3 or a network filesystem and back that up independently.

## Publishing releases

See [docs/release.md](/release) for the full Python + JS publishing flow (OIDC Trusted Publishing on PyPI, `NPM_TOKEN` on npm, driven from GitHub Actions).
