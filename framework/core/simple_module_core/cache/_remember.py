"""Stampede-protected ``remember()`` helper with epoch-checked fills."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from simple_module_core.cache._codec import decode_value, encode_validated
from simple_module_core.cache._coord import RepoRuntime
from simple_module_core.cache._keys import lease_name_for_cache
from simple_module_core.cache._memo import (
    invalidate_memo_keys,
    memo_gen_token,
    update_memo_entry,
)
from simple_module_core.cache._types import (
    DEFAULT_LOCK_TTL,
    CacheDecodeError,
    Duration,
    StoredEntry,
    coerce_seconds,
    invoke_factory,
)
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import lease
from simple_module_core.runtime.singleflight import MAX_FILL_ATTEMPTS


async def fill_with_epoch_retry(
    *,
    runtime: RepoRuntime,
    full_key: str,
    ttl_s: float,
    stale_ttl_s: float | None = None,
    read_existing: Callable[[], Awaitable[tuple[bool, Any]]],
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any = None,
) -> Any:
    """Compute, validate, and store *full_key* unless invalidated mid-fill, retrying on races."""
    store, tracker = runtime.store, runtime.tracker
    for attempt in range(MAX_FILL_ATTEMPTS):
        started_epoch = tracker.begin(full_key)
        try:
            hit, cached = await read_existing()
            if hit:
                return cached
            if not tracker.is_valid(full_key, started_epoch) and attempt + 1 < MAX_FILL_ATTEMPTS:
                continue
            value = await invoke_factory(factory)
            validated, raw = encode_validated(value, as_type=as_type)
            async with tracker.publish_guard(full_key):
                if tracker.is_valid(full_key, started_epoch):
                    if stale_ttl_s is None:
                        await store.put_entry(full_key, raw, ttl_s)
                    else:
                        await store.put_entry(full_key, raw, ttl_s, stale_ttl=stale_ttl_s)
                    tracker.bump_key(full_key)
                    invalidate_memo_keys(runtime.memo_targets, full_key)
                    return validated
            if attempt + 1 >= MAX_FILL_ATTEMPTS:
                return validated
        finally:
            tracker.end(full_key)
    raise AssertionError("unreachable")  # pragma: no cover


async def remember_value(
    *,
    runtime: RepoRuntime,
    memoized: bool,
    full_key: str,
    ttl: Duration,
    factory: Callable[[], Awaitable[Any] | Any],
    as_type: Any = None,
    coalesce: bool = True,
    lock: bool = False,
    lock_ttl: Duration = DEFAULT_LOCK_TTL,
    read_entry: Callable[[str], Awaitable[StoredEntry | None]],
) -> Any:
    """Return a cached value or compute, validate, and store it unless invalidated mid-fill."""
    store, memo_ns = runtime.store, runtime.memo_ns
    single_flight, _ = runtime.coordination()
    ttl_s = coerce_seconds(ttl)
    lock_s = coerce_seconds(lock_ttl, name="lock_ttl")

    async def _try_get(*, bypass_memo: bool) -> tuple[bool, Any]:
        gen_before = memo_gen_token(memo_ns, full_key) if (bypass_memo and memoized) else None
        try:
            entry = await (store.get_entry(full_key) if bypass_memo else read_entry(full_key))
            if entry is None or not entry.is_fresh(entry.effective_now(utcnow())):
                if bypass_memo and memoized:
                    update_memo_entry(memo_ns, full_key, entry, expected_gen=gen_before)
                return False, None
            decoded = decode_value(entry.raw, as_type=as_type)
            if bypass_memo and memoized:
                update_memo_entry(
                    memo_ns,
                    full_key,
                    entry,
                    as_type=as_type,
                    decoded=decoded,
                    expected_gen=gen_before,
                )
            return True, decoded
        except CacheDecodeError:
            invalidate_memo_keys(runtime.memo_targets, full_key)
            return False, None

    hit, cached = await _try_get(bypass_memo=False)
    if hit:
        return cached

    async def _compute() -> Any:
        return await fill_with_epoch_retry(
            runtime=runtime,
            full_key=full_key,
            ttl_s=ttl_s,
            read_existing=lambda: _try_get(bypass_memo=True),
            factory=factory,
            as_type=as_type,
        )

    async def _guarded() -> Any:
        if not lock:
            return await _compute()
        async with lease(lease_name_for_cache("lock", full_key), ttl=lock_s):
            return await _compute()

    if coalesce:
        async with single_flight.hold(full_key):
            return await _guarded()
    return await _guarded()


__all__ = ["fill_with_epoch_retry", "remember_value"]
