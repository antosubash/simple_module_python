# Unified Cache API Design (GH #1458)

Status: Approved
Date: 2026-12-19
Issue: #1458
Migration revision: `2d56bf03cf48` (`branch_labels = ("cache",)`)

## Problem

Modules need a small, tenant-safe, multi-backend cache API with stampede protection,
stale-while-revalidate (SWR), per-request memoization, and atomic counter/lock
primitives — without importing plugin packages (`SM009`) or hard-coding Redis.
Before this change, modules built ad-hoc in-process dicts or reached directly into
Redis, duplicating TTL handling, missing tenant scoping, and risking stampedes.

## Goals

- Provide a unified async `CacheRepository` / `CacheManager` API in
  `simple_module_core` backed by pluggable `CacheStore` implementations:
  - `MemoryCacheStore` (single process, `utcnow()`-based for `TestClock`).
  - `DiscardCacheStore` (no-op store for disabling caching explicitly).
  - `DbCacheStore` (framework-owned `sm_cache` table in `simple_module_db`).
  - `RedisCacheStore` (lazy-imported `redis.asyncio`, Lua scripts, fork/loop-safe close in `simple_module_hosting`).
  - `FailoverCacheStore` (ordered fallback with short backoff and rate-limited warnings; locks never fail over).
- Fail closed on tenant scoping in multi-tenant mode (`MissingTenantError`), with
  explicit `.platform()` and `.for_tenant(tenant_id)` escapes.
- Support typed JSON encoding via Pydantic `TypeAdapter` (no pickle).
- Prevent stampedes via `SingleFlight` (`coalesce=True`), optional cross-process
  distributed `lease()` (`lock=True`), and `flexible()` SWR background refreshes.
- Support per-request memoization (`repo.memo()`) integrated with `_MemoScope`,
  with immediate write/forget/flush invalidation across repository handles sharing a store.
- Provide `InvalidationBus` bridging, `CacheDep` FastAPI dependency, `smpy cache`
  CLI commands (`clear`, `prune`), and `FakeCache` / `fake_cache` test helper.

## Verified Design Decisions

### 1. Tenancy errors in `simple_module_core`

Move `TenantIsolationError`, `MissingTenantError`, `TENANT_ID_PATTERN`,
`DEFAULT_TENANT_ID`, `PLATFORM_TENANT_ID`, and `is_valid_tenant_id` into
`framework/core/simple_module_core/access/tenancy.py`, and re-export them from
`framework/db/simple_module_db/scoping/tenancy.py`. Existing imports and
`isinstance` checks remain unchanged while allowing `simple_module_core.cache`
to fail closed with `MissingTenantError` without importing `simple_module_db`.

### 2. Core primitives: `is_clock_overridden()` and `_MemoScope.namespaces`

- `simple_module_core.runtime.datetimes.is_clock_overridden()` returns
  `_clock_override.get() is not None`. `DbCacheStore` uses the database clock in
  production and switches to `utcnow()` when `is_clock_overridden()` is true (or
  when an explicit `clock=` callable is passed), making `TestClock` deterministic.
- `_MemoScope` in `simple_module_core.runtime.memo` gains a
  `namespaces: dict[Any, dict[Any, Any]]` field cleared on scope exit and
  `reset_request_memo()`. `get_memo_namespace(ns)` enforces open scope and event-loop
  affinity so `cache.memo()` automatically inherits `request_memo_scope()`,
  `suspend_request_memo_scope()`, and `reset_request_memo()`.

### 3. Core cache area (`framework/core/simple_module_core/cache/`)

- `_types.py`: `CacheStore` protocol, `StoredEntry(raw, expires_at, stale_until, observed_at, observed_mono, write_stamp)`,
  `Scope = Literal["tenant", "platform"]`, `CacheError`, `CacheDecodeError`,
  `CacheUnavailableError`.
- `_codec.py`: JSON + Pydantic `TypeAdapter` codec (primitives, dicts/lists,
  Pydantic models, dataclasses, `datetime`/`UUID`/`Decimal`; no pickle). `get()`,
  `many()`, and `pull()` raise `CacheDecodeError` on schema mismatch; `remember()`
  and `flexible()` treat `CacheDecodeError` as a cache miss and recompute.
- `_memory.py`: `MemoryCacheStore` using `utcnow()` and supporting every
  `CacheStore` method.
- `_discard.py`: `DiscardCacheStore` (misses on reads, no-ops on writes/deletes).
- `_failover.py`: `FailoverCacheStore` tries stores in order on
  `CacheUnavailableError`, `ConnectionError`, `TimeoutError`, or `OSError`, applying a 5 s
  monotonic backoff per failed store and rate-limited warning logs (60 s interval).
  Locks always use the process lease backend directly and never fail over.
- `_swr.py`: `flexible(key, fresh, grace, factory)` validates `0 < fresh < grace`:
  - Fresh (`expires_at > now`): returns cached value.
  - Stale (`expires_at <= now < stale_until`): returns stale value immediately and
    schedules at most one background refresh (deduplicated in-process per `(pid, loop)` and guarded
    cross-process by non-blocking `lease(lease_name_for_cache("swr", full_key), ttl=lock_ttl, blocking=False)`).
    The refresh runs in `contextvars.copy_context()` with `execution_context(inherit=False)`
    (detaching request `sm_context` bags while keeping copied tenant/clock bindings)
    and `suspend_request_memo_scope()`, checks an in-flight invalidation epoch before writing,
    and logs failures inside `_run_background_refresh()`.
  - Expired or missing (or `CacheDecodeError`): recomputes inline like `remember()`.
- `repository.py`: `CacheRepository` with `%`-escaped key prefixing (`%` -> `%25`, `:` -> `%3A`) and `512`-char limit:
  - Tenant scope (default): `[a:<enc_prefix>:]t:<enc_tid>:<key>`. Under `TenancyMode.MULTI`, requires a valid
    `sm_context.tenant_id` and not `sm_context.all_tenants`, else raises
    `MissingTenantError`. Under `TenancyMode.SINGLE`, falls back to
    `default_tenant_id` (default `"default"`).
  - `.platform()`: `[a:<enc_prefix>:]p:<key>`.
  - `.for_tenant(tenant_id)`: validates `tenant_id` via `is_valid_tenant_id`
    (rejecting empty, invalid characters, and `"platform"`).
  - `.memo()`: returns a request-memoized view backed by `get_memo_namespace(...)`
    keyed per store object (linked across failover aliases). Writes, `forget`, `pull`, `increment`, `increment_or_add`,
    `touch`, and `flush` on any repository handle sharing that store invalidate
    matching memo entries immediately.
  - `.lock(name, ttl, ...)`: delegates to `simple_module_core.runtime.leases.lease(...)`
    with bounded name `cache:lock:<full_key>` (or SHA-256 `cache:lock:h:<digest>` when > 255 chars). Never fails over across cache stores.
  - `.bind_invalidation(bus, channel, key_fn=..., *, tenant_fn=...)`: subscribes to `InvalidationBus`
    messages (resolving the active process `CacheManager` at delivery time for `get_cache()`), applies `tenant_id`/`tenant_fn` for unpinned `MULTI` repos, and forgets matching local entries.
- `manager.py`: `CacheManager` owning named stores, the default store, background
  SWR task tracking (`drain_background()`), and `aclose()`. Exposes process-global
  `get_cache()`, `get_cache_manager()`, `configure_cache()`, `reset_cache_manager()`,
  and listener registration mirroring `simple_module_core.runtime.leases`.
- `Services.cache` defaults to `CacheManager.in_memory` so apps constructed
  outside `create_app()` still receive a working in-memory cache.

### 4. Database store and independent Alembic branch

- `DbCacheStore` in `framework/db/simple_module_db/engine/cache.py` (with dialect
  SQL helpers in `_cache_sql.py`) stores entries in `sm_cache` (`key` PK
  `VARCHAR(512)`, `value` `TEXT`, `expires_at` indexed `AwareDateTime`,
  `stale_until` nullable indexed `AwareDateTime`, `written_at` nullable `BIGINT`).
- Uses non-blocking `AUTOCOMMIT` reads on pooled engines, independent write transactions on PostgreSQL/file SQLite (and an isolated private `:memory:` SQLite engine when given an in-memory `StaticPool` engine), case-sensitive prefix flushes, `INSERT ... ON CONFLICT DO NOTHING` + `FOR UPDATE` counter initialization, and backend clock observation (`observed_at`).
- Maps transport/busy/outage errors to `CacheUnavailableError`, while letting
  `ProgrammingError` / missing-table errors propagate so first-run `/setup` is never masked.
- Runs throttled opportunistic pruning on writes (default interval 3600 s; `None`
  disables), plus explicit `prune()`.
- Independent root migration `host/migrations/versions/2d56bf03cf48_cache_table.py`
  with `down_revision = None` and `branch_labels = ("cache",)`. Registered in
  `build_module_metadata()` and `simple_module_test.db._schema`.

### 5. Hosting, Redis store, scheduling, and worker bootstrap

- `RedisCacheStore` in `framework/hosting/simple_module_hosting/caching/` lazy-imports
  `redis.asyncio`, disables transparent command retries (`retry_attempts=0`), stores JSON envelopes `{"v": raw, "e": expires_ms, "s": stale_ms_or_null, "ep": epoch, "g": gen, "wt": seq}` (with optional `ep`/`g`/`wt` recovery stamp fields)
  under prefix `sm:cache:`, uses Lua scripts for atomic `get`, `mget`, `add`, `pull`, `increment` (53-bit signed range),
  `increment_or_add`, and `touch`, scans/deletes by prefix on `flush()` (never
  `FLUSHDB`), and shares `RedisClientPool` (`locking._redis_pool`) with `RedisLeaseBackend` for
  per-loop and post-fork safe shutdown.
- `BootstrapSettings` adds:
  - `SM_CACHE_STORE` (`auto|memory|database|redis|failover|discard`, default `auto`).
  - `SM_CACHE_PREFIX` (default `""`).
  - `SM_CACHE_FAILOVER_STORES` (JSON array or comma-separated store names).
  - Under `auto`: selects `redis` if `redis_url` is set and `redis` is importable,
    else `database` for PostgreSQL, else `memory`.
  - Explicit `redis` without `redis_url` or the `redis` package raises a clear error.
- `cache_prune_job()` returns an opt-in `ScheduledJob` helper. It is **not**
  auto-registered in `ScheduleRegistry`, keeping host schedules explicit and
  leaving `test_run_due_schedules_respects_clock_interval` untouched.
- `_lifespan.py` tracks observed `CacheManager` instances with ref-counted
  ownership mirroring `_LeaseTracker`, calling bounded `drain_background()` (5s timeout)
  then `aclose()` (cancelling remaining tasks) when the final lifespan owner exits.
- `modules/background_tasks/background_tasks/worker/runner.py` calls
  `configure_process_cache(...)` using a `NullPool` engine when the database cache
  store is active in workers.

### 6. CLI and testing helpers

- `framework/cli/simple_module_cli/commands/cache_cmd.py` adds `smpy cache clear`
  and `smpy cache prune` (with `--store`, `--prefix`, `--all`, `--app`, `--json`).
  `simple_module_hosting` is imported lazily inside command bodies so
  `simple_module_cli` retains its minimal runtime dependencies.
- `framework/testing/simple_module_test/fakes/cache.py` provides `FakeCache`
  (recording hits, misses, writes, and forgets with assertion helpers and
  `drain()`) and the `fake_cache` pytest fixture. `reset_process_state()` calls
  `reset_cache_manager()`.

## Key Trade-offs

- **Opt-in prune job vs. auto-registration:** Opportunistic pruning handles
  single-host/dev cleanup automatically while `cache_prune_job()` gives operators
  explicit scheduled pruning without surprising apps or tests with hidden jobs.
- **Independent `cache` Alembic branch:** Mirrors `leases` (`sm_lease`), avoiding
  coupling to any module migration chain.
- **Separate `_keys.py` / `_swr.py` / `_cache_sql.py` / `_redis_scripts.py` / `locking/_redis_pool.py`:**
  Keeps every source and test file focused and under the repository's 300-line cap.
