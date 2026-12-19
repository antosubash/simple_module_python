"""Stale-while-revalidate (``flexible``) helper with tracked background refreshes."""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from simple_module_core.cache._codec import decode_value, encode_value
from simple_module_core.cache._types import (
    DEFAULT_LOCK_TTL,
    CacheDecodeError,
    CacheStore,
    Duration,
    coerce_seconds,
)
from simple_module_core.runtime.context import execution_context
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import lease
from simple_module_core.runtime.memo import suspend_request_memo_scope
from simple_module_core.runtime.singleflight import SingleFlight

logger = logging.getLogger(__name__)


async def _invoke_factory(factory: Callable[[], Any]) -> Any:
    result = factory()
    if inspect.isawaitable(result):
        return await result
    return result


async def _run_background_refresh(
    *,
    store: CacheStore,
    full_key: str,
    fresh_s: float,
    grace_s: float,
    lock_s: float,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any,
    invalidate_memo: Callable[[str], None],
    inflight: set[str],
) -> None:
    try:
        with execution_context(inherit=False), suspend_request_memo_scope():
            guard = lease(f"cache:swr:{full_key}", ttl=lock_s, blocking=False)
            if not await guard.acquire():
                return
            try:
                value = await _invoke_factory(factory)
                raw = encode_value(value, as_type=as_type)
                await store.put_entry(full_key, raw, fresh_s, stale_ttl=grace_s)
                invalidate_memo(full_key)
            finally:
                await guard.release()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.warning("Cache SWR refresh failed for key %r", full_key, exc_info=True)
    finally:
        inflight.discard(full_key)


def _schedule_refresh(
    *,
    store: CacheStore,
    full_key: str,
    fresh_s: float,
    grace_s: float,
    lock_s: float,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any,
    invalidate_memo: Callable[[str], None],
    inflight: set[str],
    spawn_task: Callable[[asyncio.Task[Any]], None],
) -> None:
    if full_key in inflight:
        return
    inflight.add(full_key)
    ctx = contextvars.copy_context()
    coro = _run_background_refresh(
        store=store,
        full_key=full_key,
        fresh_s=fresh_s,
        grace_s=grace_s,
        lock_s=lock_s,
        factory=factory,
        as_type=as_type,
        invalidate_memo=invalidate_memo,
        inflight=inflight,
    )
    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(coro, context=ctx)
    except Exception:
        coro.close()
        inflight.discard(full_key)
        raise
    spawn_task(task)


async def flexible_get(
    *,
    store: CacheStore,
    full_key: str,
    fresh: Duration,
    grace: Duration,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any = None,
    lock_ttl: Duration = DEFAULT_LOCK_TTL,
    single_flight: SingleFlight,
    invalidate_memo: Callable[[str], None],
    inflight: set[str],
    spawn_task: Callable[[asyncio.Task[Any]], None],
) -> Any:
    """Serve fresh, serve stale while refreshing once in background, or recompute inline."""
    fresh_s = coerce_seconds(fresh, name="fresh")
    grace_s = coerce_seconds(grace, name="grace")
    if fresh_s >= grace_s:
        raise ValueError(f"grace ({grace_s}s) must be greater than fresh ({fresh_s}s)")
    lock_s = coerce_seconds(lock_ttl, name="lock_ttl")

    entry = await store.get_entry(full_key)
    now = utcnow()
    if entry is not None:
        try:
            decoded = decode_value(entry.raw, as_type=as_type)
        except CacheDecodeError:
            decoded = None
            entry = None
        else:
            if entry.is_fresh(now):
                return decoded
            if entry.is_stale(now):
                _schedule_refresh(
                    store=store,
                    full_key=full_key,
                    fresh_s=fresh_s,
                    grace_s=grace_s,
                    lock_s=lock_s,
                    factory=factory,
                    as_type=as_type,
                    invalidate_memo=invalidate_memo,
                    inflight=inflight,
                    spawn_task=spawn_task,
                )
                return decoded

    async with single_flight.hold(full_key):
        entry = await store.get_entry(full_key)
        now = utcnow()
        if entry is not None:
            try:
                decoded = decode_value(entry.raw, as_type=as_type)
            except CacheDecodeError:
                pass
            else:
                if entry.is_fresh(now):
                    return decoded
                if entry.is_stale(now):
                    _schedule_refresh(
                        store=store,
                        full_key=full_key,
                        fresh_s=fresh_s,
                        grace_s=grace_s,
                        lock_s=lock_s,
                        factory=factory,
                        as_type=as_type,
                        invalidate_memo=invalidate_memo,
                        inflight=inflight,
                        spawn_task=spawn_task,
                    )
                    return decoded
        value = await _invoke_factory(factory)
        raw = encode_value(value, as_type=as_type)
        await store.put_entry(full_key, raw, fresh_s, stale_ttl=grace_s)
        invalidate_memo(full_key)
        return value


__all__ = ["flexible_get"]
