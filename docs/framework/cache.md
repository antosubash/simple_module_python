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
| `SM_CACHE_PREFIX` | `""` | Optional prefix prepended to every key (`<prefix>:t:<tid>:<key>` or `<prefix>:p:<key>`). |
| `SM_CACHE_FAILOVER_STORES` | `()` | Ordered store list (JSON array or comma-separated) for `failover`. |

Under `auto`, the host selects `redis` when `SM_REDIS_URL` is set and the
`redis` package is installed, else `database` when a database engine or URL is
available, else `memory`. Setting `SM_CACHE_STORE=redis` without `SM_REDIS_URL`
or without `redis` installed fails loudly at boot.

## Stores

- **`MemoryCacheStore`** — single-process dict using `utcnow()`, compatible with `TestClock`.
- **`DbCacheStore`** — framework-owned `sm_cache` table (migration `2d56bf03cf48`, branch `cache`). Uses independent transactions so cached writes survive caller rollbacks, throttled opportunistic pruning on writes, and the database clock in production (switching to `utcnow()` automatically when `TestClock` is active).
- **`RedisCacheStore`** — lazy-imports `redis.asyncio`, stores JSON envelopes under `sm:cache:` with Lua scripts for atomic `add`, `pull`, `touch`, `increment`, and `increment_or_add`, uses `SCAN`+`DEL` for `flush()` (never `FLUSHDB`), and closes per-loop/forked clients safely.
- **`FailoverCacheStore`** — tries configured stores in order on `CacheUnavailableError`, `ConnectionError`, or `TimeoutError` with a short backoff and rate-limited warnings. Locks never fail over.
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

## Tenant scoping

Default repositories scope keys to the active tenant:

- In **`TenancyMode.MULTI`**, operations fail closed with `MissingTenantError`
  when no valid tenant is bound (including inside `all_tenants()`).
- In **`TenancyMode.SINGLE`**, unbound operations fall back to `default_tenant_id`
  (default `"default"`).
- Call `.platform()` for install-wide keys (`p:<key>`).
- Call `.for_tenant(tenant_id)` to pin a validated tenant ID (rejects empty
  strings, invalid characters, and `"platform"`).

## Core operations

- `get(key, default=None, *, as_type=None)` / `has(key)` / `many(keys, *, as_type=None)`
- `put(key, value, ttl)` / `add(key, value, ttl)` / `put_many(items, ttl)`
- `pull(key, default=None, *, as_type=None)` / `touch(key, ttl)`
- `increment(key, amount=1)` / `increment_or_add(key, amount=1, *, ttl=...)`
- `forget(key)` / `flush(*, all_prefixes=False)` / `prune()`

`ttl`, `fresh`, `grace`, and `lock_ttl` accept positive finite seconds or
`datetime.timedelta`.

Schema mismatches raise `CacheDecodeError` from `get()`, `many()`, and `pull()`.
`remember()` and `flexible()` treat `CacheDecodeError` as a miss and recompute.

## Stampede protection (`remember`)

`remember(key, ttl, factory, *, as_type=None, coalesce=True, lock=False, lock_ttl=30)`
serializes concurrent in-process misses with `SingleFlight` (`coalesce=True`).
Pass `lock=True` to additionally guard computation across processes using a
distributed `lease()`. Exceptions from `factory` are never cached.

## Stale-while-revalidate (`flexible`)

`flexible(key, fresh, grace, factory, *, as_type=None, lock_ttl=30)` enforces
`0 < fresh < grace`:

- Fresh (`age < fresh`): returns cached value.
- Stale (`fresh <= age < grace`): returns the stale value immediately and
  schedules one background refresh (guarded in-process and by a non-blocking
  `lease()`), tracked by `CacheManager` and drained on shutdown.
- Expired or missing (`age >= grace`): recomputes inline like `remember()`.

## Request memoization (`memo`)

`repo.memo()` returns a view backed by the active `request_memo_scope()` (via
`get_memo_namespace()`). Writes, `forget`, `pull`, `touch`, `increment`,
`increment_or_add`, and `flush` on any repository sharing the store invalidate
matching memo entries immediately.

## Distributed locks & invalidation

- `repo.lock(name, ttl, *, owner=None, blocking=True, wait=None)` delegates to
  `simple_module_core.runtime.leases.lease()` under `cache:lock:<full_key>`.
  Locks never fail over across cache stores.
- `repo.bind_invalidation(invalidation_bus, channel, key_fn=None)` subscribes to
  `InvalidationBus` messages and forgets matching entries (or flushes the scope
  when `invalidation.key is None` and `key_fn` is omitted).

## Scheduled pruning (opt-in)

`DbCacheStore` prunes expired rows opportunistically on writes (at most once per
hour by default). To run pruning on an explicit schedule instead, register
`cache_prune_job()` from `simple_module_hosting.caching.builder`:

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

By default `clear` flushes the configured app prefix; `--all` clears every
entry in the store.

## Testing with `fake_cache`

The `fake_cache` pytest fixture (and `FakeCache` class in `simple_module_test`)
installs a recording `MemoryCacheStore` as the active process cache, works with
the `clock` fixture, exposes `assert_has`, `assert_missing`, `assert_hit`,
`assert_miss`, `assert_put`, and `drain()`, and resets cleanly on teardown.
