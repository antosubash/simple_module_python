"""Tenant-safe async ``CacheRepository`` facade over a :class:`CacheStore`."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from simple_module_core.access.tenancy import DEFAULT_TENANT_ID, TenancyMode, is_valid_tenant_id
from simple_module_core.cache._codec import decode_value, encode_value
from simple_module_core.cache._memo import (
    bind_cache_invalidation,
    get_value_with_memo,
    invalidate_memo_key,
    invalidate_memo_prefix,
    many_values,
    put_many_values,
    read_entry_with_memo,
    resolve_scope_prefix,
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
from simple_module_core.runtime.singleflight import SingleFlight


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
        single_flight: SingleFlight | None = None,
        swr_inflight: set[str] | None = None,
        task_tracker: Callable[[asyncio.Task[Any]], None] | None = None,
        memo_ns: object | None = None,
    ) -> None:
        if tenant_id is not None and not is_valid_tenant_id(tenant_id):
            raise ValueError(f"Invalid tenant_id for cache scope: {tenant_id!r}")
        self._store = store
        self._prefix = prefix.strip(":")
        self._tenancy_mode = tenancy_mode
        self._default_tenant_id = default_tenant_id
        self._scope: Scope = scope
        self._tenant_id = tenant_id
        self._memoized = memoized
        self._single_flight = single_flight if single_flight is not None else SingleFlight()
        self._swr_inflight = swr_inflight if swr_inflight is not None else set()
        self._task_tracker = task_tracker
        self._memo_ns = memo_ns if memo_ns is not None else ("sm_cache", id(store))
        self._local_tasks: set[asyncio.Task[Any]] = set()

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
            single_flight=self._single_flight,
            swr_inflight=self._swr_inflight,
            task_tracker=self._task_tracker or self._track_local_task,
            memo_ns=self._memo_ns,
        )

    def _track_local_task(self, task: asyncio.Task[Any]) -> None:
        self._local_tasks.add(task)
        task.add_done_callback(self._local_tasks.discard)

    def _spawn_task(self, task: asyncio.Task[Any]) -> None:
        (self._task_tracker or self._track_local_task)(task)

    def platform(self) -> CacheRepository:
        """Return a repository scoped to install-wide (non-tenant) keys."""
        return self._clone(scope="platform", clear_tenant=True)

    def for_tenant(self, tenant_id: str) -> CacheRepository:
        """Return a repository pinned to a validated *tenant_id*."""
        if not is_valid_tenant_id(tenant_id):
            raise ValueError(f"Invalid tenant_id for cache scope: {tenant_id!r}")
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
        if not isinstance(key, str) or not key:
            raise ValueError("Cache key must be a non-empty string")
        return f"{self._scope_prefix()}{key}"

    def _invalidate_memo(self, full_key: str) -> None:
        invalidate_memo_key(self._memo_ns, full_key)

    async def _read_entry(self, full_key: str) -> StoredEntry | None:
        return await read_entry_with_memo(
            self._store, self._memo_ns, full_key, memoized=self._memoized
        )

    async def get(self, key: str, default: Any = None, *, as_type: Any = None) -> Any:
        return await get_value_with_memo(
            self._store,
            self._memo_ns,
            self._full_key(key),
            default,
            as_type=as_type,
            memoized=self._memoized,
        )

    async def has(self, key: str) -> bool:
        entry = await self._read_entry(self._full_key(key))
        return entry is not None and entry.is_fresh(utcnow())

    async def pull(self, key: str, default: Any = None, *, as_type: Any = None) -> Any:
        full_key = self._full_key(key)
        entry = await self._store.pull_entry(full_key)
        self._invalidate_memo(full_key)
        if entry is None or not entry.is_fresh(utcnow()):
            return default
        return decode_value(entry.raw, as_type=as_type)

    async def many(self, keys: Sequence[str], *, as_type: Any = None) -> dict[str, Any]:
        return await many_values(self._store, self._scope_prefix(), keys, as_type=as_type)

    async def put(self, key: str, value: Any, ttl: Duration) -> None:
        full_key = self._full_key(key)
        await self._store.put_entry(full_key, encode_value(value), coerce_seconds(ttl))
        self._invalidate_memo(full_key)

    async def add(self, key: str, value: Any, ttl: Duration) -> bool:
        full_key = self._full_key(key)
        stored = await self._store.add_entry(full_key, encode_value(value), coerce_seconds(ttl))
        if stored:
            self._invalidate_memo(full_key)
        return stored

    async def put_many(self, items: Mapping[str, Any], ttl: Duration) -> None:
        await put_many_values(self._store, self._memo_ns, self._scope_prefix(), items, ttl)

    async def touch(self, key: str, ttl: Duration) -> bool:
        full_key = self._full_key(key)
        updated = await self._store.touch(full_key, coerce_seconds(ttl))
        self._invalidate_memo(full_key)
        return updated

    async def increment(self, key: str, amount: int = 1) -> int | None:
        full_key = self._full_key(key)
        value = await self._store.increment(full_key, amount)
        self._invalidate_memo(full_key)
        return value

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: Duration) -> int:
        full_key = self._full_key(key)
        value = await self._store.increment_or_add(full_key, amount, ttl=coerce_seconds(ttl))
        self._invalidate_memo(full_key)
        return value

    async def forget(self, key: str) -> bool:
        full_key = self._full_key(key)
        removed = await self._store.forget(full_key)
        self._invalidate_memo(full_key)
        return removed

    async def flush(self, *, all_prefixes: bool = False) -> int:
        prefix = None if all_prefixes else self._scope_prefix()
        deleted = await self._store.flush(prefix=prefix)
        invalidate_memo_prefix(self._memo_ns, prefix)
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
        return await remember_value(
            store=self._store,
            full_key=self._full_key(key),
            ttl=ttl,
            factory=factory,
            as_type=as_type,
            coalesce=coalesce,
            lock=lock,
            lock_ttl=lock_ttl,
            single_flight=self._single_flight,
            read_entry=self._read_entry,
            invalidate_memo=self._invalidate_memo,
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
        return await flexible_get(
            store=self._store,
            full_key=self._full_key(key),
            fresh=fresh,
            grace=grace,
            factory=factory,
            as_type=as_type,
            lock_ttl=lock_ttl,
            single_flight=self._single_flight,
            invalidate_memo=self._invalidate_memo,
            inflight=self._swr_inflight,
            spawn_task=self._spawn_task,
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
            f"cache:lock:{self._full_key(name)}",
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
    ) -> Callable[[Invalidation], Awaitable[None]]:
        return bind_cache_invalidation(self, invalidation_bus, channel, key_fn)


__all__ = ["CacheRepository"]
