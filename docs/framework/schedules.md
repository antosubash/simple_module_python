# Periodic schedules

Modules can declare periodic jobs without running Celery Beat or Redis. Every
module uses one hook — `ModuleBase.register_schedules(registry)` — and the same
registered jobs run under:

- **One-shot CLI** (`smpy schedule run [--job NAME]`): suited for Kubernetes
  `CronJob`, systemd timers, or system `cron`.
- **Opt-in in-process runner** (`SM_IN_PROCESS_SCHEDULER=true`, disabled by
  default): runs background `asyncio` loops inside the web process lifespan.
- **Deterministic tests** (`await run_schedule(app, "name")` from
  `simple_module_test`): executes a job immediately with zero sleeps and full
  `clock` fixture integration.

## Registering a job

Override `register_schedules` on your `ModuleBase` subclass and register
`ScheduledJob` entries on `ScheduleRegistry` (exposed at
`app.state.sm.schedules`):

```python
from simple_module_core import (
    ModuleBase,
    ModuleMeta,
    ScheduleContext,
    ScheduledJob,
    ScheduleRegistry,
)


async def cleanup_expired_sessions(ctx: ScheduleContext) -> None:
    # ctx.db is a fresh AsyncSession (committed on clean return, rolled back on error)
    # ctx.tenant_id is None for scope="platform", or the active tenant ID for scope="per_tenant"
    # ctx.now comes from simple_module_core.runtime.datetimes.utcnow()
    ...


class BillingModule(ModuleBase):
    meta = ModuleMeta(name="Billing")

    def register_schedules(self, registry: ScheduleRegistry) -> None:
        registry.register(
            ScheduledJob(
                name="billing.cleanup_expired_sessions",
                handler=cleanup_expired_sessions,
                interval_seconds=3600.0,
                scope="per_tenant",
                ttl=300.0,
                timeout=120.0,
                run_on_shutdown=False,
                jitter_fraction=0.1,
                description="Purge expired billing sessions per tenant.",
            )
        )
```

Every `ScheduledJob` validates at registration time:

- `name`: non-blank, unique across all modules, at most 246 characters (so the `schedule:<name>` lease key fits in PostgreSQL `varchar(255)`).
- `interval_seconds`: positive finite number.
- `scope`: required — `"platform"` or `"per_tenant"` (no implicit default).
- `timeout` and `ttl`: positive finite numbers with `0 < timeout < ttl` so a
  lease cannot expire while a run is still within its own timeout.
- `run_on_shutdown`: defaults to `False`.
- `jitter_fraction`: between `0.0` and `1.0` (defaults to `0.1`).

## Execution guarantees

- **Fail-closed leases.** Every run acquires `lease(f"schedule:{job.name}", ttl=job.ttl, blocking=False)` through `simple_module_core.runtime.leases`. Leases guarantee mutual exclusion (no two processes run the same job concurrently) and fail closed: if the lease is held elsewhere (`skipped_locked`) or the lease backend errors (`skipped_lease_error`), the run is skipped and logged at `WARNING`.
- **Cooperative cancellation timeout.** Execution is bounded by `asyncio.timeout(...)` (shrunk by any lease acquisition latency). If the deadline expires before commit — even if a handler catches `CancelledError` — the transaction rolls back instead of committing and the run is recorded as `timed_out`. Post-commit `on_commit` callbacks run after the transaction commits; a callback that outlasts the deadline leaves the committed writes durable while still reporting `timed_out`.
- **Fresh request-free context.** Each run binds a fresh `correlation_id`, sets `current_user_id = None`, suspends request memoization (`@request_once`), clears ambient Sentry request scope, and enters an isolated `ExecutionContext` (`sm_context`) with `public={"schedule": job.name}` (scoped per tenant for `per_tenant` jobs so context values never leak across tenants).
- **Strict tenant isolation.**
  - `scope="platform"` runs inside `no_tenant()`. Handlers that intentionally read across tenants must explicitly opt into `all_tenants()`.
  - `scope="per_tenant"` runs against `single_tenant_id(app)` in `single_tenant` mode, and in `multi_tenant` mode discovers active tenant IDs via `active_tenants(app)` inside `no_tenant()` (failing closed to `[]` if no provider is installed). Each tenant runs inside `tenant_context(tid)` with its own DB session and exception isolation so one failing tenant is logged and reported to Sentry under its tenant tag without aborting other tenants.
- **Non-probe health check.** The scheduler registers `hosting.scheduler` with `probe=False`, matching external dependency checks so a failing periodic job never pulls healthy web pods out of load balancers (`/health/ready`). Skipped attempts (`skipped_locked`, `skipped_lease_error`) do not clear a degraded health state until an execution succeeds.

## CLI commands

```bash
# Inspect registered schedules
uv run smpy schedule list
uv run smpy schedule list --json

# Run all registered schedules once (e.g. from a Kubernetes CronJob)
uv run smpy schedule run

# Run a single named job (recommended per CronJob when jobs have different intervals)
uv run smpy schedule run --job billing.cleanup_expired_sessions

# Target a custom host app or factory (needed if jobs are registered in customize())
uv run smpy schedule list --app host.main:app --json
uv run smpy schedule run --app host.main:create_app --job billing.cleanup_expired_sessions
```

External schedulers (Kubernetes `CronJob`, systemd timers, `cron`) manage
cadence across invocations; `smpy schedule run` runs each matched job once per
invocation and exits non-zero on `failed`, `timed_out`, or
`skipped_lease_error`. `smpy schedule list` inspects the app offline (without
reading or writing the database, so DB-only `auth_provider` or `customize()`
overrides are not evaluated); `--json` writes allowlisted job metadata as a
JSON envelope (`ok`, `count`, `schedules`, `error`) to `stdout` and routes
framework output/logs to `stderr`.

## Opt-in in-process runner

Set `SM_IN_PROCESS_SCHEDULER=true` to run registered schedules inside the web
app's lifespan. It is **disabled by default** (and disabled in
`simple_module_test`).

- Outside `development` and `testing`, booting with `SM_IN_PROCESS_SCHEDULER=true`
  and `InProcessLeaseBackend` is refused with `RuntimeError`; configure a
  database (`DbLeaseBackend`) or Redis (`RedisLeaseBackend`) lease backend.
  Leases prevent concurrent overlapping runs across replicas, not shared
  cross-replica cadence; for multi-replica deployments with distinct intervals,
  prefer external `CronJob` triggers (`smpy schedule run --job NAME`).
- On SQLite (detected from the active engine dialect), both the base interval
  and the final jittered delay are floored at `30s` to avoid write-lock
  contention.
- On unmigrated first runs where module startup is deferred to the setup wizard,
  the scheduler waits until `run_deferred_startup` completes before starting.
- On shutdown, task draining and any `run_on_shutdown=True` jobs share one
  aggregate `5.0s` cooperative cancellation deadline before module `on_shutdown`
  hooks and database engine disposal.

## Testing

Use `run_schedule(app, "name")` from `simple_module_test` together with the
`clock` fixture to test scheduled jobs deterministically without sleeps:

```python
from datetime import UTC, datetime

from simple_module_test import run_schedule


async def test_my_schedule(app, clock):
    clock.freeze(datetime(2026, 6, 1, 12, 0, tzinfo=UTC))
    result = await run_schedule(app, "billing.cleanup_expired_sessions")
    assert result.status == "succeeded"
```
