"""Tenant-safe async ``CacheRepository`` facade over a :class:`CacheStore`."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from simple_module_core.access.tenancy import DEFAULT_TENANT_ID, TenancyMode, is_valid_tenant_id
from simple_module_core.cache._codec import decode_value, encode_value
from simple_module_core.cache._coord import RepoRuntime
from simple_module_core.cache._keys import (
    build_full_key,
    lease_name_for_cache,
    resolve_scope_prefix,
)
from simple_module_core.cache._memo import (
    bind_cache_invalidation,
    get_value_with_memo,
    invalidate_memo_keys,
    invalidate_memo_prefixes,
    many_values,
    put_many_values,
    read_entry_with_memo,
)
from simple_module_core.cache._remember import remember_value
from simple_module_core.cache._swr import flexible_get
from simple_module_core.cache._types import (
    DEFAULT_LOCK_TTL,
    CacheStore,
    Duration,
    Scope,
    StoredEntry,
    coerce_seconds,
)
from simple_module_core.eventing.invalidation import Invalidation, InvalidationBus
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import Lease, lease


class CacheRepository:
    """High-level, tenant-scoped cache interface backed by one :class:`CacheStore`."""

    def __init__(
        self,
        store: CacheStore,
        *,
        prefix: str = "",
        tenancy_mode: TenancyMode = TenancyMode.SINGLE,
        default_tenant_id: str = DEFAULT_TENANT_ID,
        scope: Scope = "tenant",
        tenant_id: str | None = None,
        memoized: bool = False,
        runtime: RepoRuntime | None = None,
        process_store_name: str | None = None,
    ) -> None:
        if tenant_id is not None and not is_valid_tenant_id(tenant_id):
            raise ValueError(f"Invalid tenant_id for cache scope: {tenant_id!r}")
        self._store = store
        self._prefix = prefix
        self._tenancy_mode = tenancy_mode
        self._default_tenant_id = default_tenant_id
        self._scope: Scope = scope
        self._tenant_id = tenant_id
        self._memoized = memoized
        self._runtime = runtime if runtime is not None else RepoRuntime(store=store)
        self._process_store_name = process_store_name

    @property
    def store(self) -> CacheStore:
        return self._store

    def _clone(
        self,
        *,
        scope: Scope | None = None,
        tenant_id: str | None = None,
        clear_tenant: bool = False,
        memoized: bool | None = None,
        process_store_name: str | None = None,
    ) -> CacheRepository:
        resolved = None if clear_tenant else (self._tenant_id if tenant_id is None else tenant_id)
        return CacheRepository(
            self._store,
            prefix=self._prefix,
            tenancy_mode=self._tenancy_mode,
            default_tenant_id=self._default_tenant_id,
            scope=self._scope if scope is None else scope,
            tenant_id=resolved,
            memoized=self._memoized if memoized is None else memoized,
            runtime=self._runtime,
            process_store_name=(
                self._process_store_name if process_store_name is None else process_store_name
            ),
        )

    def _as_process_bound(self, store_name: str) -> CacheRepository:
        return self._clone(process_store_name=store_name)

    def platform(self) -> CacheRepository:
        """Return a repository scoped to install-wide (non-tenant) keys."""
        return self._clone(scope="platform", clear_tenant=True)

    def for_tenant(self, tenant_id: str) -> CacheRepository:
        """Return a repository pinned to a validated *tenant_id*."""
        return self._clone(scope="tenant", tenant_id=tenant_id)

    def memo(self) -> CacheRepository:
        """Return a request-memoized view backed by the active ``request_memo_scope``."""
        return self._clone(memoized=True)

    def _scope_prefix(self) -> str:
        return resolve_scope_prefix(
            prefix=self._prefix,
            scope=self._scope,
            tenancy_mode=self._tenancy_mode,
            default_tenant_id=self._default_tenant_id,
            tenant_id=self._tenant_id,
        )

    def _full_key(self, key: str) -> str:
        return build_full_key(self._scope_prefix(), key)

    def _invalidate_local(self, full_key: str, *, bump: bool = True) -> None:
        if bump:
            self._runtime.tracker.bump_key(full_key)
        invalidate_memo_keys(self._runtime.memo_targets, full_key)

    async def _read_entry(self, full_key: str) -> StoredEntry | None:
        return await read_entry_with_memo(
            self._store, self._runtime.memo_ns, full_key, memoized=self._memoized
        )

    async def get(self, key: str, default: Any = None, *, as_type: Any = None) -> Any:
        return await get_value_with_memo(
            self._store,
            self._runtime.memo_ns,
            self._full_key(key),
            default,
            as_type=as_type,
            memoized=self._memoized,
        )

    async def has(self, key: str) -> bool:
        entry = await self._read_entry(self._full_key(key))
        return entry is not None and entry.is_fresh(entry.effective_now(utcnow()))

    async def _guarded_write(
        self, key: str, op: Callable[[str], Awaitable[Any]], *, bump_before: bool = False
    ) -> Any:
        full_key = self._full_key(key)
        async with self._runtime.tracker.publish_guard(full_key):
            if bump_before:
                self._invalidate_local(full_key)
            result = await op(full_key)
            self._invalidate_local(full_key)
            return result

    async def pull(self, key: str, default: Any = None, *, as_type: Any = None) -> Any:
        entry = await self._guarded_write(key, self._store.pull_entry, bump_before=True)
        if entry is None or not entry.is_fresh(entry.effective_now(utcnow())):
            return default
        return decode_value(entry.raw, as_type=as_type)

    async def many(self, keys: Sequence[str], *, as_type: Any = None) -> dict[str, Any]:
        return await many_values(self._store, self._scope_prefix(), keys, as_type=as_type)

    async def put(self, key: str, value: Any, ttl: Duration) -> None:
        raw, ttl_s = encode_value(value), coerce_seconds(ttl)
        await self._guarded_write(
            key, lambda fk: self._store.put_entry(fk, raw, ttl_s), bump_before=True
        )

    async def add(self, key: str, value: Any, ttl: Duration) -> bool:
        raw, ttl_s = encode_value(value), coerce_seconds(ttl)
        full_key = self._full_key(key)
        async with self._runtime.tracker.publish_guard(full_key):
            stored = await self._store.add_entry(full_key, raw, ttl_s)
            if stored:
                self._invalidate_local(full_key)
            return stored

    async def put_many(self, items: Mapping[str, Any], ttl: Duration) -> None:
        for full_key in await put_many_values(
            self._store, self._runtime.memo_targets, self._scope_prefix(), items, ttl
        ):
            self._runtime.tracker.bump_key(full_key)

    async def touch(self, key: str, ttl: Duration) -> bool:
        ttl_s = coerce_seconds(ttl)
        return bool(await self._guarded_write(key, lambda fk: self._store.touch(fk, ttl_s)))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._guarded_write(key, lambda fk: self._store.increment(fk, amount))

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: Duration) -> int:
        ttl_s = coerce_seconds(ttl)
        return int(
            await self._guarded_write(
                key, lambda fk: self._store.increment_or_add(fk, amount, ttl=ttl_s)
            )
        )

    async def forget(self, key: str) -> bool:
        return bool(await self._guarded_write(key, self._store.forget, bump_before=True))

    async def flush(self) -> int:
        prefix = self._scope_prefix()
        self._runtime.tracker.bump_prefix(prefix)
        deleted = await self._store.flush(prefix=prefix)
        self._runtime.tracker.bump_prefix(prefix)
        invalidate_memo_prefixes(self._runtime.memo_targets, prefix)
        return deleted

    async def prune(self) -> int:
        return await self._store.prune()

    async def remember(
        self,
        key: str,
        ttl: Duration,
        factory: Callable[[], Awaitable[Any] | Any],
        *,
        as_type: Any = None,
        coalesce: bool = True,
        lock: bool = False,
        lock_ttl: Duration = DEFAULT_LOCK_TTL,
    ) -> Any:
        sf, _ = self._runtime.coordination()
        return await remember_value(
            store=self._store,
            memo_ns=self._runtime.memo_ns,
            memoized=self._memoized,
            full_key=self._full_key(key),
            ttl=ttl,
            factory=factory,
            as_type=as_type,
            coalesce=coalesce,
            lock=lock,
            lock_ttl=lock_ttl,
            single_flight=sf,
            tracker=self._runtime.tracker,
            read_entry=self._read_entry,
            invalidate_memo=lambda fk: self._invalidate_local(fk, bump=False),
        )

    async def flexible(
        self,
        key: str,
        fresh: Duration,
        grace: Duration,
        factory: Callable[[], Awaitable[Any] | Any],
        *,
        as_type: Any = None,
        lock_ttl: Duration = DEFAULT_LOCK_TTL,
    ) -> Any:
        sf, inflight = self._runtime.coordination()
        return await flexible_get(
            store=self._store,
            full_key=self._full_key(key),
            fresh=fresh,
            grace=grace,
            factory=factory,
            as_type=as_type,
            lock_ttl=lock_ttl,
            single_flight=sf,
            tracker=self._runtime.tracker,
            invalidate_memo=lambda fk: self._invalidate_local(fk, bump=False),
            inflight=inflight,
            spawn_task=self._runtime.spawn_task,
        )

    def lock(
        self,
        name: str,
        ttl: Duration,
        *,
        owner: str | None = None,
        blocking: bool = True,
        wait: float | None = None,
    ) -> Lease:
        return lease(
            lease_name_for_cache("lock", self._full_key(name)),
            coerce_seconds(ttl),
            owner=owner,
            blocking=blocking,
            wait=wait,
        )

    def bind_invalidation(
        self,
        invalidation_bus: InvalidationBus,
        channel: str,
        key_fn: Callable[[Invalidation], str | None] | None = None,
        *,
        tenant_fn: Callable[[Invalidation], str | None] | None = None,
    ) -> Callable[[Invalidation], Awaitable[None]]:
        return bind_cache_invalidation(self, invalidation_bus, channel, key_fn, tenant_fn=tenant_fn)


__all__ = ["CacheRepository"]
