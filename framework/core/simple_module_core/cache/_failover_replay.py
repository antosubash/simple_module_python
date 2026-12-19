"""Queue compaction, version-aware replay, fork recovery, and cleanup helpers."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Sequence
from concurrent.futures import Future
from typing import Any

from simple_module_core.cache import _failover_quarantine as _q
from simple_module_core.cache._coord import await_cross_loop_future
from simple_module_core.cache._failover_quarantine import FlushSpec, KeySpec
from simple_module_core.cache._keys import scope_prefix_of
from simple_module_core.cache._memo import invalidate_memo_keys, invalidate_memo_prefixes
from simple_module_core.cache._types import CacheStore

logger = logging.getLogger(__name__)

_MAX_PENDING_KEYS = 1000


def _merge_flush_locked(
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, FlushSpec],
    prefix: str | None,
    spec: FlushSpec,
    store: object = None,
) -> None:
    if prefix not in pending_flushes:
        pending_flushes.append(prefix)
    flush_cutoffs[prefix] = _q.merge_flush_spec(flush_cutoffs.get(prefix), spec, store)


def compact_stale_keys_locked(
    pending_forgets: dict[str, KeySpec],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, FlushSpec],
    store: object = None,
) -> None:
    """Compact overflowing keys per scope: flush conservatively at min, quarantine at max."""
    if not pending_forgets:
        return
    scope_bounds: dict[str, FlushSpec] = {}
    for key, (stamp, need_q) in pending_forgets.items():
        scope = scope_prefix_of(key)
        if scope not in scope_bounds:
            scope_bounds[scope] = (stamp, stamp, need_q or stamp is None)
        else:
            lo, hi, rq = scope_bounds[scope]
            new_lo, inc_lo = _q.min_opt(lo, stamp, store)
            new_hi, inc_hi = _q.max_opt(hi, stamp, store)
            scope_bounds[scope] = (new_lo, new_hi, rq or need_q or inc_lo or inc_hi)
    pending_forgets.clear()
    for scope in sorted(scope_bounds):
        # Keep q_cut=hi on compacted scopes so repeated compactions preserve min deletion cutoff.
        _merge_flush_locked(pending_flushes, flush_cutoffs, scope, scope_bounds[scope], store)


def mark_stale_keys(
    pending_forgets: dict[str, KeySpec],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, FlushSpec],
    keys: Sequence[str],
    stamp: int | None,
    *,
    store: object = None,
    uncertain: bool = False,
    compact: bool,
) -> None:
    spec: KeySpec = (stamp, stamp is None or uncertain)
    for key in keys:
        pending_forgets[key] = _q.merge_key_spec(pending_forgets.get(key), spec, store)
    if compact and len(pending_forgets) > _MAX_PENDING_KEYS:
        compact_stale_keys_locked(pending_forgets, pending_flushes, flush_cutoffs, store)


def mark_stale_flush(
    pending_forgets: dict[str, KeySpec],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, FlushSpec],
    prefix: str | None,
    stamp: int | None,
    *,
    store: object = None,
    uncertain: bool = False,
) -> None:
    spec: FlushSpec = (stamp, None, stamp is None or uncertain)
    _merge_flush_locked(pending_flushes, flush_cutoffs, prefix, spec, store)
    if prefix is not None:
        return
    gd, gq, gr = flush_cutoffs[None]
    if gd is None or gq is not None or gr:
        return
    for k in [
        k
        for k, (st, q) in pending_forgets.items()
        if not q
        and st is not None
        and _q.same_epoch_opt(store, st, gd)
        and _q.stamp_pair_order(store, st, gd)[1] == gd
    ]:
        del pending_forgets[k]
    keep: list[str | None] = []
    for pfx in pending_flushes:
        if pfx is None:
            keep.append(pfx)
            continue
        pd, pq, pr = flush_cutoffs[pfx]
        if (
            pq is None
            and not pr
            and pd is not None
            and _q.same_epoch_opt(store, pd, gd)
            and _q.stamp_pair_order(store, pd, gd)[1] == gd
        ):
            del flush_cutoffs[pfx]
        else:
            keep.append(pfx)
    pending_flushes[:] = keep


async def replay_member_queue(
    idx: int,
    store: CacheStore,
    flushes: list[tuple[str | None, FlushSpec]],
    keys: list[tuple[str, KeySpec]],
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, FlushSpec],
    pending_forgets: dict[str, KeySpec],
    lock: threading.Lock,
    *,
    quarantine: _q.QuarantineState,
    memo_targets: Sequence[object] = (),
) -> None:
    """Replay queued flushes/keys safely onto *store* and quarantine unverified ranges."""
    flush_stale = getattr(store, "flush_if_stale", None)
    forget_stale = getattr(store, "forget_if_stale", None)
    stamp_fn = getattr(store, "acquire_write_stamp", None)
    epoch_scoped = bool(getattr(store, "conditional_delete_epoch_scoped", False))
    recover_w: int | None = None

    async def _recover_watermark() -> int | None:
        nonlocal recover_w
        if recover_w is None and callable(stamp_fn):
            recover_w = int(await stamp_fn())
        return recover_w

    def _requeue(rf: Any, rk: Any) -> None:
        with lock:
            for pfx, spec in rf:
                _merge_flush_locked(pending_flushes, flush_cutoffs, pfx, spec, store)
            for k, kspec in rk:
                pending_forgets[k] = _q.merge_key_spec(pending_forgets.get(k), kspec, store)

    for i, (prefix, (d_cut, q_cut, need_w)) in enumerate(flushes):
        try:
            if callable(flush_stale):
                if d_cut is not None:
                    await flush_stale(prefix=prefix, before_stamp=d_cut)
                    if epoch_scoped:
                        quarantine.mark_prefix(idx, store, prefix, d_cut)
                if q_cut is not None:
                    quarantine.mark_prefix(idx, store, prefix, q_cut)
                if need_w:
                    w = await _recover_watermark()
                    if w is not None:
                        quarantine.mark_prefix(idx, store, prefix, w)
                    else:
                        await store.flush(prefix=prefix)
            else:
                await store.flush(prefix=prefix)
        except BaseException:
            _requeue(flushes[i:], keys)
            raise
        invalidate_memo_prefixes(memo_targets, prefix)
    for i, (key, (d_cut, need_w)) in enumerate(keys):
        try:
            if callable(forget_stale):
                if d_cut is not None:
                    await forget_stale(key, d_cut)
                    if epoch_scoped:
                        quarantine.mark_key(idx, store, key, d_cut, cap=_MAX_PENDING_KEYS)
                if need_w:
                    w = await _recover_watermark()
                    if w is not None:
                        quarantine.mark_key(idx, store, key, w, cap=_MAX_PENDING_KEYS)
                    else:
                        await store.forget(key)
            else:
                await store.forget(key)
        except BaseException:
            _requeue([], keys[i:])
            raise
        invalidate_memo_keys(memo_targets, key)


async def run_serialized_replay(
    store: CacheStore,
    pending_flushes: list[str | None],
    flush_cutoffs: dict[str | None, FlushSpec],
    pending_forgets: dict[str, KeySpec],
    active_replays: list[Future[None] | None],
    in_flight_items: list[_q.InFlightReplay | None],
    idx: int,
    lock: threading.Lock,
    *,
    quarantine: _q.QuarantineState,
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
                flushes = [
                    (pfx, flush_cutoffs[pfx]) for pfx in pending_flushes if pfx in flush_cutoffs
                ]
                keys = list(pending_forgets.items())
                # Publish snapshot BEFORE clearing pending structures so os.fork() cannot drop work.
                in_flight_items[idx] = (flushes, keys)
                pending_flushes.clear()
                flush_cutoffs.clear()
                pending_forgets.clear()
        if wait_fut is not None:
            await await_cross_loop_future(wait_fut)
            if not wait_fut.cancelled() and (exc := wait_fut.exception()) is not None:
                raise exc
            continue
        assert owner is not None
        try:
            await replay_member_queue(
                idx,
                store,
                flushes,
                keys,
                pending_flushes,
                flush_cutoffs,
                pending_forgets,
                lock,
                quarantine=quarantine,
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
    flush_cutoffs: list[dict[str | None, FlushSpec]],
    pending_forgets: list[dict[str, KeySpec]],
    active_replays: list[Future[None] | None],
    in_flight_items: list[_q.InFlightReplay | None],
    stores: Sequence[object] = (),
) -> None:
    """Clear inherited parent replay ownership in a forked child and restore its work."""
    for idx, snapshot in enumerate(in_flight_items):
        active_replays[idx] = None
        if snapshot is None:
            continue
        flushes, keys = snapshot
        in_flight_items[idx] = None
        store = stores[idx] if idx < len(stores) else None
        for pfx, spec in flushes:
            _merge_flush_locked(pending_flushes[idx], flush_cutoffs[idx], pfx, spec, store)
        for k, kspec in keys:
            pending_forgets[idx][k] = _q.merge_key_spec(pending_forgets[idx].get(k), kspec, store)


__all__ = [
    "_MAX_PENDING_KEYS",
    "compact_stale_keys_locked",
    "mark_stale_flush",
    "mark_stale_keys",
    "replay_member_queue",
    "restore_forked_replays",
    "run_serialized_replay",
]
