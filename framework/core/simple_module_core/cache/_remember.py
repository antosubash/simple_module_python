"""Stampede-protected ``remember()`` helper for :class:`CacheRepository`."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from simple_module_core.cache._codec import decode_value, encode_value
from simple_module_core.cache._types import (
    DEFAULT_LOCK_TTL,
    CacheDecodeError,
    CacheStore,
    Duration,
    StoredEntry,
    coerce_seconds,
)
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import lease
from simple_module_core.runtime.singleflight import SingleFlight


async def _call_factory(factory: Callable[[], Any]) -> Any:
    result = factory()
    if inspect.isawaitable(result):
        return await result
    return result


async def remember_value(
    *,
    store: CacheStore,
    full_key: str,
    ttl: Duration,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any = None,
    coalesce: bool = True,
    lock: bool = False,
    lock_ttl: Duration = DEFAULT_LOCK_TTL,
    single_flight: SingleFlight,
    read_entry: Callable[[str], Awaitable[StoredEntry | None]],
    invalidate_memo: Callable[[str], None],
) -> Any:
    """Return a cached value or compute, store, and return it (never caching errors)."""
    ttl_s = coerce_seconds(ttl)
    lock_s = coerce_seconds(lock_ttl, name="lock_ttl")

    async def _try_get() -> tuple[bool, Any]:
        entry = await read_entry(full_key)
        if entry is None or not entry.is_fresh(utcnow()):
            return False, None
        try:
            return True, decode_value(entry.raw, as_type=as_type)
        except CacheDecodeError:
            invalidate_memo(full_key)
            return False, None

    hit, cached = await _try_get()
    if hit:
        return cached

    async def _compute() -> Any:
        hit_inner, cached_inner = await _try_get()
        if hit_inner:
            return cached_inner
        value = await _call_factory(factory)
        await store.put_entry(full_key, encode_value(value, as_type=as_type), ttl_s)
        invalidate_memo(full_key)
        return value

    async def _guarded() -> Any:
        if not lock:
            return await _compute()
        async with lease(f"cache:lock:{full_key}", ttl=lock_s):
            return await _compute()

    if coalesce:
        async with single_flight.hold(full_key):
            return await _guarded()
    return await _guarded()


__all__ = ["remember_value"]
