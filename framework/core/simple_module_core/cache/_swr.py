"""Stale-while-revalidate (``flexible``) helper with epoch-checked background refreshes."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from simple_module_core.cache._codec import decode_value, encode_validated
from simple_module_core.cache._coord import InvalidationTracker, RepoRuntime
from simple_module_core.cache._keys import lease_name_for_cache
from simple_module_core.cache._memo import invalidate_memo_keys
from simple_module_core.cache._types import (
    DEFAULT_LOCK_TTL,
    CacheDecodeError,
    CacheStore,
    Duration,
    coerce_seconds,
    invoke_factory,
)
from simple_module_core.runtime.context import execution_context
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import lease
from simple_module_core.runtime.memo import suspend_request_memo_scope
from simple_module_core.runtime.singleflight import MAX_FILL_ATTEMPTS

logger = logging.getLogger(__name__)


async def _run_background_refresh(
    *,
    store: CacheStore,
    full_key: str,
    fresh_s: float,
    grace_s: float,
    lock_s: float,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any,
    tracker: InvalidationTracker,
    started_epoch: int,
    inflight: set[str],
) -> None:
    try:
        with execution_context(inherit=False), suspend_request_memo_scope():
            guard = lease(lease_name_for_cache("swr", full_key), ttl=lock_s, blocking=False)
            if not await guard.acquire():
                return
            try:
                if not tracker.is_valid(full_key, started_epoch):
                    return
                value = await invoke_factory(factory)
                _, raw = encode_validated(value, as_type=as_type)
                async with tracker.publish_guard(full_key):
                    if tracker.is_valid(full_key, started_epoch):
                        await store.put_entry(full_key, raw, fresh_s, stale_ttl=grace_s)
                        tracker.bump_key(full_key)
            finally:
                await guard.release()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        key_hash = hashlib.sha256(full_key.encode("utf-8")).hexdigest()[:12]
        logger.warning(
            "Cache SWR refresh failed for key hash %s (%s)", key_hash, type(exc).__name__
        )


def _schedule_refresh(
    *,
    store: CacheStore,
    full_key: str,
    fresh_s: float,
    grace_s: float,
    lock_s: float,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any,
    tracker: InvalidationTracker,
    inflight: set[str],
    spawn_task: Callable[[asyncio.Task[Any]], None],
    started_epoch: int,
) -> bool:
    if full_key in inflight or not tracker.is_valid(full_key, started_epoch):
        return False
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
        tracker=tracker,
        started_epoch=started_epoch,
        inflight=inflight,
    )
    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(coro, context=ctx)
    except Exception:
        coro.close()
        inflight.discard(full_key)
        raise

    def _cleanup(_done: asyncio.Task[Any]) -> None:
        tracker.end(full_key)
        inflight.discard(full_key)

    task.add_done_callback(_cleanup)
    spawn_task(task)
    return True


async def flexible_get(
    *,
    runtime: RepoRuntime,
    full_key: str,
    fresh: Duration,
    grace: Duration,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any = None,
    lock_ttl: Duration = DEFAULT_LOCK_TTL,
) -> Any:
    """Serve fresh, serve stale while refreshing once in background, or recompute inline."""
    store, tracker = runtime.store, runtime.tracker
    single_flight, inflight = runtime.coordination()
    fresh_s = coerce_seconds(fresh, name="fresh")
    grace_s = coerce_seconds(grace, name="grace")
    if fresh_s >= grace_s:
        raise ValueError(f"grace ({grace_s}s) must be greater than fresh ({fresh_s}s)")
    lock_s = coerce_seconds(lock_ttl, name="lock_ttl")

    async def _try_get() -> tuple[bool, Any]:
        for _ in range(MAX_FILL_ATTEMPTS):
            read_epoch = tracker.begin(full_key)
            transferred = False
            try:
                try:
                    entry = await store.get_entry(full_key)
                    if entry is None:
                        return False, None
                    now = entry.effective_now(utcnow())
                    decoded = decode_value(entry.raw, as_type=as_type)
                except CacheDecodeError:
                    invalidate_memo_keys(runtime.memo_targets, full_key)
                    return False, None
                if not tracker.is_valid(full_key, read_epoch):
                    continue
                if entry.is_fresh(now):
                    return True, decoded
                if entry.is_stale(now):
                    transferred = _schedule_refresh(
                        store=store,
                        full_key=full_key,
                        fresh_s=fresh_s,
                        grace_s=grace_s,
                        lock_s=lock_s,
                        factory=factory,
                        as_type=as_type,
                        tracker=tracker,
                        inflight=inflight,
                        spawn_task=runtime.spawn_task,
                        started_epoch=read_epoch,
                    )
                    return True, decoded
                return False, None
            finally:
                if not transferred:
                    tracker.end(full_key)
        return False, None

    hit, cached = await _try_get()
    if hit:
        return cached

    async with single_flight.hold(full_key):
        for attempt in range(MAX_FILL_ATTEMPTS):
            started_epoch = tracker.begin(full_key)
            try:
                hit, cached = await _try_get()
                if hit:
                    return cached
                if (
                    not tracker.is_valid(full_key, started_epoch)
                    and attempt + 1 < MAX_FILL_ATTEMPTS
                ):
                    continue
                value = await invoke_factory(factory)
                validated, raw = encode_validated(value, as_type=as_type)
                async with tracker.publish_guard(full_key):
                    if tracker.is_valid(full_key, started_epoch):
                        await store.put_entry(full_key, raw, fresh_s, stale_ttl=grace_s)
                        tracker.bump_key(full_key)
                        invalidate_memo_keys(runtime.memo_targets, full_key)
                        return validated
                if attempt + 1 >= MAX_FILL_ATTEMPTS:
                    return validated
            finally:
                tracker.end(full_key)
    raise AssertionError("unreachable")  # pragma: no cover


__all__ = ["flexible_get"]
