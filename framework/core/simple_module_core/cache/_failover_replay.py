"""Queue compaction, version-aware replay, and cleanup helpers for failover stores."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from concurrent.futures import Future

from simple_module_core.cache._coord import await_cross_loop_future
from simple_module_core.cache._keys import scope_prefix_of
from simple_module_core.cache._memo import invalidate_memo_keys, invalidate_memo_prefixes
from simple_module_core.cache._types import CacheStore

_MAX_PENDING_KEYS = 1000


def compact_stale_keys_locked(
    pending_forgets: dict[str, int],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int],
) -> None:
    """Promote overflowing queued keys to scoped prefix flushes while preserving latest cutoffs."""
    if not pending_forgets:
        return
    scopes = {scope_prefix_of(k) for k in pending_forgets}
    cutoff = max(pending_forgets.values())
    pending_forgets.clear()
    for scope in sorted(scopes):
        if None in pending_flushes:
            flush_cutoffs[None] = max(flush_cutoffs.get(None, 0), cutoff)
            continue
        if scope in pending_flushes:
            if scope in flush_cutoffs:
                flush_cutoffs[scope] = max(flush_cutoffs[scope], cutoff)
        else:
            pending_flushes.append(scope)
            flush_cutoffs[scope] = cutoff


def mark_stale_keys(
    pending_forgets: dict[str, int],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int],
    keys: Sequence[str],
    stamp: int,
    *,
    compact: bool,
) -> None:
    for key in keys:
        prev = pending_forgets.get(key, 0)
        if stamp > prev:
            pending_forgets[key] = stamp
    if compact and len(pending_forgets) > _MAX_PENDING_KEYS:
        compact_stale_keys_locked(pending_forgets, pending_flushes, flush_cutoffs)


def mark_stale_flush(
    pending_forgets: dict[str, int],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int],
    prefix: str | None,
) -> None:
    if prefix is None:
        pending_forgets.clear()
        flush_cutoffs.clear()
        pending_flushes[:] = [None]
    else:
        flush_cutoffs.pop(prefix, None)
        if None not in pending_flushes and prefix not in pending_flushes:
            pending_flushes.append(prefix)


async def replay_member_queue(
    store: CacheStore,
    flushes: list[tuple[str | None, int | None]],
    keys: list[tuple[str, int]],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int],
    pending_forgets: dict[str, int],
    lock: threading.Lock,
    *,
    memo_targets: Sequence[object] = (),
) -> None:
    """Replay queued flushes then version-checked key deletions onto *store*."""
    flush_stale = getattr(store, "flush_if_stale", None)
    forget_stale = getattr(store, "forget_if_stale", None)
    for i, (prefix, cutoff) in enumerate(flushes):
        try:
            if cutoff is not None and callable(flush_stale):
                await flush_stale(prefix=prefix, before_stamp=cutoff)
            else:
                await store.flush(prefix=prefix)
        except BaseException:
            with lock:
                for pfx, cut in flushes[i:]:
                    if pfx not in pending_flushes:
                        pending_flushes.append(pfx)
                    if cut is None:
                        flush_cutoffs.pop(pfx, None)
                    elif pfx not in pending_flushes or pfx in flush_cutoffs:
                        flush_cutoffs[pfx] = max(flush_cutoffs.get(pfx, 0), cut)
                for k, st in keys:
                    pending_forgets[k] = max(pending_forgets.get(k, 0), st)
            raise
        invalidate_memo_prefixes(memo_targets, prefix)
    for i, (key, cutoff) in enumerate(keys):
        try:
            if callable(forget_stale):
                await forget_stale(key, cutoff)
            else:
                await store.forget(key)
        except BaseException:
            with lock:
                for k, st in keys[i:]:
                    pending_forgets[k] = max(pending_forgets.get(k, 0), st)
            raise
        invalidate_memo_keys(memo_targets, key)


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


async def run_serialized_replay(
    store: CacheStore,
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int],
    pending_forgets: dict[str, int],
    active_replays: list[Future[None] | None],
    idx: int,
    lock: threading.Lock,
    *,
    memo_targets: Sequence[object] = (),
) -> None:
    """Serialize replay for member *idx* across concurrent callers and loops."""
    while True:
        owner: Future[None] | None = None
        wait_fut: Future[None] | None = None
        with lock:
            in_flight = active_replays[idx]
            if in_flight is not None:
                wait_fut = in_flight
            elif not pending_flushes and not pending_forgets:
                return
            else:
                owner = Future()
                active_replays[idx] = owner
                flushes = [(pfx, flush_cutoffs.pop(pfx, None)) for pfx in pending_flushes]
                pending_flushes.clear()
                keys = list(pending_forgets.items())
                pending_forgets.clear()
        if wait_fut is not None:
            await await_cross_loop_future(wait_fut)
            if not wait_fut.cancelled():
                exc = wait_fut.exception()
                if exc is not None:
                    raise exc
            continue
        assert owner is not None
        try:
            await replay_member_queue(
                store,
                flushes,
                keys,
                pending_flushes,
                flush_cutoffs,
                pending_forgets,
                lock,
                memo_targets=memo_targets,
            )
        except BaseException as exc:
            if not owner.done():
                owner.set_result(None) if isinstance(
                    exc, asyncio.CancelledError
                ) else owner.set_exception(exc)
            raise
        else:
            if not owner.done():
                owner.set_result(None)
        finally:
            with lock:
                if active_replays[idx] is owner:
                    active_replays[idx] = None


__all__ = [
    "_MAX_PENDING_KEYS",
    "close_stores",
    "compact_stale_keys_locked",
    "mark_stale_flush",
    "mark_stale_keys",
    "replay_member_queue",
    "run_serialized_replay",
]
