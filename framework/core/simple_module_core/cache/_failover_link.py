"""Failover stamp reservation, immediate invalidation, overflow bounding, and broadcast helpers."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from simple_module_core.cache._failover_member import FailoverMemberStore, build_store_links
from simple_module_core.cache._failover_replay import _MAX_PENDING_KEYS, compact_stale_keys_locked
from simple_module_core.cache._types import CacheStore, CacheUnavailableError

logger = logging.getLogger(__name__)


def _is_newer_or_equal(store: Any, prev: int | None, new: int) -> bool:
    if prev is None:
        return True
    checker = getattr(store, "is_stamp_after_or_equal", None)
    if callable(checker):
        return bool(checker(new, prev))
    return new >= prev


def _record_last_stamp(owner: Any, idx: int, store: Any, stamp: int, mono_us: int) -> None:
    if _is_newer_or_equal(store, owner._last_stamps[idx], stamp):
        owner._last_stamps[idx] = stamp
        owner._last_stamp_mono[idx] = mono_us


def _backoff_stamp(owner: Any, idx: int, store: Any, mono_us: int) -> tuple[int | None, bool]:
    peek_fn = getattr(store, "peek_write_stamp", None)
    if callable(peek_fn):
        return int(peek_fn()), False
    last = owner._last_stamps[idx]
    backoff_fn = getattr(store, "backoff_write_stamp", None)
    if callable(backoff_fn):
        last_mono = owner._last_stamp_mono[idx]
        elapsed_us = 0 if last_mono is None else max(0, mono_us - last_mono)
        res = backoff_fn(last, elapsed_us)
        uncertain = bool(getattr(store, "uncertain_backoff_stamps", False))
        return (int(res), uncertain) if res is not None else (None, True)
    return None, False


def sync_member_stamp(owner: Any, idx: int, store: Any) -> None:
    """Capture the post-mutation authoritative write stamp without regressing newer writes."""
    info = getattr(store, "last_write_stamp_info", None)
    if callable(info) and (pair := info()) is not None:
        _record_last_stamp(owner, idx, store, pair[0], pair[1])


async def reserve_store_stamps(
    owner: Any, skip_idx: int, transient_errors: tuple[type[Exception], ...]
) -> tuple[dict[int, int | None], set[int], set[int]]:
    stamps: dict[int, int | None] = {}
    failed: set[int] = set()
    uncertain: set[int] = set()
    for idx, store in enumerate(owner._stores):
        if idx == skip_idx:
            stamps[idx] = None
            continue
        fn = getattr(store, "acquire_write_stamp", None)
        if not callable(fn):
            stamps[idx] = None
            continue
        try:
            stamp = int(await fn())
        except transient_errors as exc:
            owner._record_failure(idx, store, exc)
            failed.add(idx)
            cutoff, is_uncertain = _backoff_stamp(owner, idx, store, time.monotonic_ns() // 1000)
            stamps[idx] = cutoff
            if is_uncertain:
                uncertain.add(idx)
            continue
        _record_last_stamp(owner, idx, store, stamp, time.monotonic_ns() // 1000)
        stamps[idx] = stamp
    return stamps, failed, uncertain


async def propagate_member_invalidations(
    owner: Any,
    skip_idx: int,
    keys: Sequence[str],
    stamps: Mapping[int, int | None],
    failed_in_call: set[int],
    uncertain: set[int],
    transient_errors: tuple[type[Exception], ...],
) -> None:
    """Invalidate siblings right away; enqueue remaining keys on transient errors or cancel."""
    for other_idx, other in enumerate(owner._stores):
        if other_idx == skip_idx:
            continue
        stamp = stamps.get(other_idx)
        is_uncertain = other_idx in uncertain
        if other_idx in failed_in_call:
            owner._mark_stale_keys(
                other_idx, keys, stamp=stamp, uncertain=is_uncertain, compact=False
            )
            continue
        forget_checked = getattr(other, "forget_if_stale_checked", None)
        forget_stale = getattr(other, "forget_if_stale", None)
        for pos, key in enumerate(keys):
            try:
                if callable(forget_checked) or callable(forget_stale):
                    if stamp is not None:
                        if callable(forget_checked):
                            _, unresolved = await forget_checked(key, stamp)
                            if unresolved:
                                owner._quarantine.mark_key(
                                    other_idx, other, key, stamp, cap=_MAX_PENDING_KEYS
                                )
                        elif callable(forget_stale):
                            await forget_stale(key, stamp)
                    else:
                        owner._mark_stale_keys(
                            other_idx, (key,), stamp=None, uncertain=True, compact=False
                        )
                else:
                    await other.forget(key)
            except transient_errors as exc:
                owner._record_failure(other_idx, other, exc)
                owner._mark_stale_keys(
                    other_idx, keys[pos:], stamp=stamp, uncertain=is_uncertain, compact=False
                )
                break
            except BaseException:
                owner._mark_stale_keys(
                    other_idx, keys[pos:], stamp=stamp, uncertain=is_uncertain, compact=False
                )
                for rem_idx in range(other_idx + 1, len(owner._stores)):
                    if rem_idx != skip_idx:
                        owner._mark_stale_keys(
                            rem_idx,
                            keys,
                            stamp=stamps.get(rem_idx),
                            uncertain=rem_idx in uncertain,
                            compact=False,
                        )
                raise


async def bound_member_overflow(
    owner: Any, skip_idx: int, transient_errors: tuple[type[Exception], ...]
) -> None:
    now = owner._clock()
    for idx, store in enumerate(owner._stores):
        if idx == skip_idx or len(owner._pending_forgets[idx]) <= _MAX_PENDING_KEYS:
            continue
        if now >= owner._down_until[idx]:
            try:
                await owner._replay_pending(idx, store)
                continue
            except transient_errors as exc:
                owner._record_failure(idx, store, exc)
        owner._ensure_pid()
        with owner._state_lock:
            compact_stale_keys_locked(
                owner._pending_forgets[idx],
                owner._pending_flushes[idx],
                owner._flush_cutoffs[idx],
                store,
            )


def record_member_failure(owner: Any, idx: int, store: CacheStore, exc: Exception) -> None:
    now = owner._clock()
    owner._down_until[idx] = now + owner._backoff
    if now - owner._last_warn[idx] >= owner._warn_every:
        owner._last_warn[idx] = now
        logger.warning(
            "Cache store %s failed (%s); failing over",
            type(store).__name__,
            type(exc).__name__,
        )


async def try_member(
    owner: Any, idx: int, store: CacheStore, op: Callable[[CacheStore], Awaitable[Any]], *spec: Any
) -> tuple[tuple[Any] | None, Exception | None]:
    mutate_keys, mark_if, post_filter, purge_q, clear_q, read_keys = spec
    stamps, failed, uncertain = (
        await reserve_store_stamps(owner, idx, owner._transient_errors)
        if mutate_keys
        else ({}, set(), set())
    )
    try:
        await owner._replay_pending(idx, store)
        if purge_q and mutate_keys:
            await owner._quarantine.purge_before_mutation(idx, store, mutate_keys)
        captured = owner._quarantine.snapshot_many(idx, read_keys) if read_keys else {}
        result = await op(store)
        if post_filter is not None:
            result = await post_filter(idx, store, result, captured)
    except owner._transient_errors as exc:
        owner._record_failure(idx, store, exc)
        return None, exc
    if mutate_keys:
        sync_member_stamp(owner, idx, store)
    should_mark = mark_if is None or mark_if(result)
    if clear_q and should_mark:
        for key in mutate_keys:
            owner._quarantine.clear_key(idx, key)
    if mutate_keys and should_mark:
        await propagate_member_invalidations(
            owner, idx, mutate_keys, stamps, failed, uncertain, owner._transient_errors
        )
        await bound_member_overflow(owner, idx, owner._transient_errors)
    return (result,), None


async def call_members(owner: Any, op: Callable[[CacheStore], Awaitable[Any]], *spec: Any) -> Any:
    last_exc: Exception | None = None
    now = owner._clock()
    for idx, store in enumerate(owner._stores):
        if now < owner._down_until[idx]:
            continue
        wrapped, exc = await try_member(owner, idx, store, op, *spec)
        if wrapped is not None:
            return wrapped[0]
        last_exc = exc
    if last_exc is None:
        for idx, store in enumerate(owner._stores):
            wrapped, exc = await try_member(owner, idx, store, op, *spec)
            if wrapped is not None:
                return wrapped[0]
            last_exc = exc
    assert last_exc is not None
    raise CacheUnavailableError(f"All cache failover stores unavailable: {last_exc}") from last_exc


async def broadcast_members(
    owner: Any,
    op: Callable[[CacheStore], Awaitable[Any]],
    transient_errors: tuple[type[Exception], ...],
    *,
    on_fail: Callable[[int], None] | None = None,
) -> list[Any]:
    results: list[Any] = []
    last_exc: Exception | None = None
    for idx, store in enumerate(owner._stores):
        try:
            results.append(await op(store))
        except transient_errors as exc:
            last_exc = exc
            owner._record_failure(idx, store, exc)
            if on_fail is not None:
                on_fail(idx)
        except BaseException:
            if on_fail is not None:
                for rem_idx in range(idx, len(owner._stores)):
                    on_fail(rem_idx)
            raise
    if not results and last_exc is not None:
        raise CacheUnavailableError(f"All cache failover stores unavailable: {last_exc}") from (
            last_exc
        )
    return results


async def close_stores(stores: Sequence[CacheStore]) -> None:
    first_error: Exception | None = None
    for store in stores:
        try:
            await store.aclose()
        except Exception as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error


__all__ = [
    "FailoverMemberStore",
    "bound_member_overflow",
    "broadcast_members",
    "build_store_links",
    "call_members",
    "close_stores",
    "propagate_member_invalidations",
    "record_member_failure",
    "reserve_store_stamps",
    "sync_member_stamp",
]
