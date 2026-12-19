"""Queue compaction, version-aware replay, fork recovery, and cleanup helpers."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Sequence
from concurrent.futures import Future

from simple_module_core.cache._coord import await_cross_loop_future
from simple_module_core.cache._keys import scope_prefix_of
from simple_module_core.cache._memo import invalidate_memo_keys, invalidate_memo_prefixes
from simple_module_core.cache._types import CacheStore

logger = logging.getLogger(__name__)

_MAX_PENDING_KEYS = 1000
InFlightReplay = tuple[list[tuple[str | None, int | None]], list[tuple[str, int | None]]]


def _merge_stamp(prev: int | None, new: int | None) -> int | None:
    if prev is None:
        return new
    if new is None:
        return prev
    return max(prev, new)


def _merge_flush_locked(
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int | None],
    prefix: str | None,
    cutoff: int | None,
) -> None:
    was_pending = prefix in pending_flushes
    if not was_pending:
        pending_flushes.append(prefix)
        flush_cutoffs[prefix] = cutoff
    else:
        flush_cutoffs[prefix] = _merge_stamp(flush_cutoffs.get(prefix), cutoff)


def compact_stale_keys_locked(
    pending_forgets: dict[str, int | None],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int | None],
) -> None:
    """Promote overflowing keys to per-scope prefix flushes keeping independent scope cutoffs."""
    if not pending_forgets:
        return
    scope_cutoffs: dict[str, int | None] = {}
    for key, stamp in pending_forgets.items():
        scope = scope_prefix_of(key)
        scope_cutoffs[scope] = (
            stamp if scope not in scope_cutoffs else _merge_stamp(scope_cutoffs[scope], stamp)
        )
    pending_forgets.clear()
    for scope in sorted(scope_cutoffs):
        _merge_flush_locked(pending_flushes, flush_cutoffs, scope, scope_cutoffs[scope])


def mark_stale_keys(
    pending_forgets: dict[str, int | None],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int | None],
    keys: Sequence[str],
    stamp: int | None,
    *,
    compact: bool,
) -> None:
    for key in keys:
        pending_forgets[key] = (
            stamp if key not in pending_forgets else _merge_stamp(pending_forgets[key], stamp)
        )
    if compact and len(pending_forgets) > _MAX_PENDING_KEYS:
        compact_stale_keys_locked(pending_forgets, pending_flushes, flush_cutoffs)


def mark_stale_flush(
    pending_forgets: dict[str, int | None],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int | None],
    prefix: str | None,
    stamp: int | None,
) -> None:
    if prefix is None:
        _merge_flush_locked(pending_flushes, flush_cutoffs, None, stamp)
        gcut = flush_cutoffs[None]
        if gcut is not None:
            for k in [k for k, st in pending_forgets.items() if st is not None and st <= gcut]:
                del pending_forgets[k]
            keep: list[str | None] = []
            for pfx in pending_flushes:
                pcut = flush_cutoffs.get(pfx)
                if pfx is None or pcut is None or pcut > gcut:
                    keep.append(pfx)
                else:
                    flush_cutoffs.pop(pfx, None)
            pending_flushes[:] = keep
        return
    _merge_flush_locked(pending_flushes, flush_cutoffs, prefix, stamp)


async def replay_member_queue(
    store: CacheStore,
    flushes: list[tuple[str | None, int | None]],
    keys: list[tuple[str, int | None]],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int | None],
    pending_forgets: dict[str, int | None],
    lock: threading.Lock,
    *,
    memo_targets: Sequence[object] = (),
) -> None:
    """Replay queued flushes then version-checked key deletions onto *store*."""
    flush_stale = getattr(store, "flush_if_stale", None)
    forget_stale = getattr(store, "forget_if_stale", None)
    for i, (prefix, cutoff) in enumerate(flushes):
        try:
            if callable(flush_stale):
                if cutoff is not None:
                    await flush_stale(prefix=prefix, before_stamp=cutoff)
                else:
                    logger.warning(
                        "Skipping unstamped cache flush replay on %s to protect newer writes",
                        type(store).__name__,
                    )
            else:
                await store.flush(prefix=prefix)
        except BaseException:
            with lock:
                for pfx, cut in flushes[i:]:
                    _merge_flush_locked(pending_flushes, flush_cutoffs, pfx, cut)
                for k, st in keys:
                    pending_forgets[k] = (
                        st if k not in pending_forgets else _merge_stamp(pending_forgets[k], st)
                    )
            raise
        invalidate_memo_prefixes(memo_targets, prefix)
    for i, (key, cutoff) in enumerate(keys):
        try:
            if callable(forget_stale):
                if cutoff is not None:
                    await forget_stale(key, cutoff)
                else:
                    logger.warning(
                        "Skipping unstamped cache key replay on %s to protect newer writes",
                        type(store).__name__,
                    )
            else:
                await store.forget(key)
        except BaseException:
            with lock:
                for k, st in keys[i:]:
                    pending_forgets[k] = (
                        st if k not in pending_forgets else _merge_stamp(pending_forgets[k], st)
                    )
            raise
        invalidate_memo_keys(memo_targets, key)


async def run_serialized_replay(
    store: CacheStore,
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, int | None],
    pending_forgets: dict[str, int | None],
    active_replays: list[Future[None] | None],
    in_flight_items: list[InFlightReplay | None],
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
                in_flight_items[idx] = (flushes, keys)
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
                    in_flight_items[idx] = None


def restore_forked_replays(
    pending_flushes: list[list[str | None]],
    flush_cutoffs: list[dict[str | None, int | None]],
    pending_forgets: list[dict[str, int | None]],
    active_replays: list[Future[None] | None],
    in_flight_items: list[InFlightReplay | None],
) -> None:
    """Clear inherited parent replay ownership in a forked child and restore its work."""
    for idx, snapshot in enumerate(in_flight_items):
        active_replays[idx] = None
        if snapshot is None:
            continue
        flushes, keys = snapshot
        in_flight_items[idx] = None
        for pfx, cut in flushes:
            _merge_flush_locked(pending_flushes[idx], flush_cutoffs[idx], pfx, cut)
        for k, st in keys:
            pending_forgets[idx][k] = (
                st if k not in pending_forgets[idx] else _merge_stamp(pending_forgets[idx][k], st)
            )


__all__ = [
    "_MAX_PENDING_KEYS",
    "InFlightReplay",
    "compact_stale_keys_locked",
    "mark_stale_flush",
    "mark_stale_keys",
    "replay_member_queue",
    "restore_forked_replays",
    "run_serialized_replay",
]
