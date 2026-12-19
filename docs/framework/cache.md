# Unified Cache API

SimpleModule ships a tenant-safe, async cache API across `simple_module_core`,
`simple_module_db`, `simple_module_hosting`, `simple_module_cli`, and
`simple_module_test` (GH #1458).

Values are serialized as UTF-8 JSON (with optional Pydantic `TypeAdapter`
validation via `as_type=...`). Pickle is never used.

## Configuration

| Variable | Default | Notes |
| --- | --- | --- |
| `SM_CACHE_STORE` | `auto` | `auto`, `memory`, `database`, `redis`, `failover`, or `discard`. |
| `SM_CACHE_PREFIX` | `""` | Optional prefix prepended as `a:<encoded_prefix>:` to keep prefixed and unprefixed apps isolated. |
| `SM_CACHE_FAILOVER_STORES` | `()` | Ordered store list (JSON array or comma-separated) of `memory`, `database`, `redis`, or `discard` for `failover`; empty falls back to the automatic chain. |

Under `auto`, the host selects `redis` when `SM_REDIS_URL` is set and the
`redis` package is installed, else `database` when PostgreSQL is configured,
else `memory` (avoiding SQLite `StaticPool` shared connections and
`BEGIN IMMEDIATE` write-lock contention). Setting `SM_CACHE_STORE=redis` without
`SM_REDIS_URL` or without `redis` installed fails loudly at boot.

## Stores

- **`MemoryCacheStore`** — single-process dict using `utcnow()`, compatible with `TestClock`.
- **`DbCacheStore`** — framework-owned `sm_cache` table (migration `2d56bf03cf48`, branch `cache`). Uses non-blocking `AUTOCOMMIT` reads on pooled engines, independent write transactions on PostgreSQL/file SQLite (and an isolated private `:memory:` SQLite engine with lazy schema setup when constructed directly on an in-memory `StaticPool` engine so caller transactions are never committed or rolled back), case-sensitive prefix flushes, throttled opportunistic pruning on writes, and backend clock observation (`observed_at`) so host-vs-DB clock skew does not affect freshness (switching to `utcnow()` automatically when `TestClock` is active).
- **`RedisCacheStore`** — lazy-imports `redis.asyncio`, disables automatic command replay (`retry_attempts=0`) so non-idempotent mutations (`add`, `pull`, `increment`) never double-execute on dropped responses, stores JSON envelopes under `sm:cache:` with Lua scripts using Redis `TIME`, uses `SCAN`+`DEL` for `flush()` (never `FLUSHDB`), and shares `RedisClientPool` for per-loop/forked shutdown.
- **`FailoverCacheStore`** — tries configured stores in order on `CacheUnavailableError`, `ConnectionError`, `TimeoutError`, or `OSError` with a short backoff and rate-limited warnings, broadcasts `forget`/`flush`/`prune` across all members, and replays missed invalidations when a degraded member recovers. Locks never fail over.
- **`DiscardCacheStore`** — always misses on reads and no-ops on writes.

## Accessing the cache

In FastAPI endpoints, inject `CacheDep`:

```python
from simple_module_hosting.caching.deps import CacheDep


async def handler(cache: CacheDep):
    return await cache.remember("summary", 60, load_summary)
```

Outside requests (workers, services, CLI), use `get_cache()` or
`app.state.sm.cache.default()` (or `.store(name)`).

## Tenant scoping & key limits

Default repositories scope keys to the active tenant using `%`-escaped segments
(`%` -> `%25`, `:` -> `%3A`) so colons inside tenant IDs or app prefixes never
collide across tenants:

- In **`TenancyMode.MULTI`**, operations fail closed with `MissingTenantError`
  when no valid tenant is bound (including inside `all_tenants()`).
- In **`TenancyMode.SINGLE`**, unbound operations fall back to `default_tenant_id`
  (default `"default"`).
- Call `.platform()` for install-wide keys (`[a:<prefix>:]p:<key>`).
- Call `.for_tenant(tenant_id)` to pin a validated tenant ID (rejects empty
  strings, invalid characters, and `"platform"`).
- Full scoped keys must be non-empty and at most `512` characters (`CACHE_KEY_MAX_LENGTH`),
  enforced across single-key and batch (`many`, `put_many`) operations.

## Core operations

- `get(key, default=None, *, as_type=None)` / `has(key)` / `many(keys, *, as_type=None)`
- `put(key, value, ttl)` / `add(key, value, ttl)` / `put_many(items, ttl)`
- `pull(key, default=None, *, as_type=None)` / `touch(key, ttl)`
- `increment(key, amount=1)` / `increment_or_add(key, amount=1, *, ttl=...)` (exact 53-bit signed integer range `[-(2**53 - 1), 2**53 - 1]` across all backends; raises `OverflowError` on overflow)
- `forget(key)` / `flush()` (scoped to the repository's resolved tenant or platform namespace) / `prune()`
- Administrative whole-app or whole-store clears live on `CacheManager`: `manager.flush_app(store=None)` and `manager.flush_all(store=None)`.

`ttl`, `fresh`, `grace`, and `lock_ttl` accept positive finite seconds or
`datetime.timedelta`.

Schema mismatches and malformed Redis envelopes raise `CacheDecodeError` from
`get()`, `many()`, and `pull()`. `remember()` and `flexible()` treat
`CacheDecodeError` on reads as a miss and recompute.

## Stampede protection (`remember`)

`remember(key, ttl, factory, *, as_type=None, coalesce=True, lock=False, lock_ttl=30)`
serializes concurrent in-process misses per `(pid, loop)` with `SingleFlight`
(`coalesce=True`). Pass `lock=True` to additionally guard computation across
processes using a distributed `lease()`. After acquiring the lock, `remember()`
bypasses the request memo to verify the backing store directly, validates
`factory` output against `as_type` before storing, and guards its final write
with an in-process invalidation epoch + `publish_guard` so concurrent local
`forget`/`put` mutations are never overwritten by stale fills (scoped `flush()`
also bumps active epochs before and after flushing). Exceptions from `factory`
are never cached.

## Stale-while-revalidate (`flexible`)

`flexible(key, fresh, grace, factory, *, as_type=None, lock_ttl=30)` enforces
`0 < fresh < grace`:

- Fresh (`age < fresh`): returns cached value.
- Stale (`fresh <= age < grace`): returns the stale value immediately and
  schedules one background refresh (guarded in-process and by a non-blocking
  `lease()`), tracked by `CacheManager` and bounded-drained then cancelled on
  lifespan shutdown. Invalidations landing while a refresh runs prevent storing
  stale output; invalid `as_type` outputs are logged and preserve the stale entry.
- Expired or missing (`age >= grace`): recomputes inline like `remember()`.

## Request memoization (`memo`)

`repo.memo()` returns a view backed by the active `request_memo_scope()` (via
`get_memo_namespace()`). Writes, `forget`, `pull`, `touch`, `increment`,
`increment_or_add`, and `flush` on any repository sharing the store (or linked
failover aliases) invalidate matching memo entries immediately.

## Distributed locks & invalidation

- `repo.lock(name, ttl, *, owner=None, blocking=True, wait=None)` delegates to
  `simple_module_core.runtime.leases.lease()` under `cache:lock:<full_key>` (or
  a SHA-256 `cache:lock:h:<digest>` when the full key would exceed the 255-char
  lease limit). Locks never fail over across cache stores.
- `repo.bind_invalidation(invalidation_bus, channel, key_fn=None, *, tenant_fn=None)`
  subscribes to `InvalidationBus` messages, resolves the active process
  `CacheManager` at delivery time when obtained via `get_cache()`, applies
  message `tenant_id` (or `tenant_fn`) for unpinned `MULTI`-mode tenant
  repositories, and forgets matching entries (or flushes the scope when
  `invalidation.key is None` and `key_fn` is omitted).

## Scheduled pruning (opt-in)

`DbCacheStore` prunes expired rows opportunistically on writes (at most once per
hour by default). To also run pruning on an explicit schedule (useful on
low-write traffic or for `CacheManager.prune()`), register `cache_prune_job()`
from `simple_module_hosting.caching.builder`:

```python
from simple_module_hosting.caching.builder import cache_prune_job

registry.register(cache_prune_job())
```

It is intentionally **not** auto-registered in `ScheduleRegistry`.

## CLI

```bash
uv run smpy cache clear [--store NAME] [--prefix PREFIX] [--all] [--app SPEC] [--json]
uv run smpy cache prune [--store NAME] [--app SPEC] [--json]
```

By default `clear` flushes only the current application's namespace (`p:` + `t:`
when `SM_CACHE_PREFIX=""`, or `a:<encoded_prefix>:` when set); `--all` clears
every entry in the store; and `--prefix` matches directly against raw encoded
storage keys, bypassing application scoping (for example
`--prefix a:myapp:t:default:`), while rejecting empty strings.

## Testing with `fake_cache`

The `fake_cache` pytest fixture (and `FakeCache` class in `simple_module_test`)
installs a recording `MemoryCacheStore` as the active process cache, works with
the `clock` fixture, exposes `assert_has`, `assert_missing`, `assert_hit`,
`assert_miss`, `assert_put`, and `drain()`, and resets cleanly on teardown.
