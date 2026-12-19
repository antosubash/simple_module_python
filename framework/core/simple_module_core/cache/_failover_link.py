"""Named failover member store proxy and manager store-linking helpers."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol

from simple_module_core.cache._coord import InvalidationTracker
from simple_module_core.cache._failover_replay import _MAX_PENDING_KEYS, compact_stale_keys_locked
from simple_module_core.cache._types import CacheStore, StoredEntry

logger = logging.getLogger(__name__)


class _FailoverSyncParent(Protocol):
    async def sync_member(self, member: CacheStore) -> None: ...


class FailoverMemberStore:
    """Wraps a named failover member so direct ops drain pending replay first."""

    def __init__(self, inner: CacheStore, failovers: Sequence[_FailoverSyncParent]) -> None:
        self._inner = inner
        self._failovers = tuple(failovers)

    async def _run(self, fn: Callable[[CacheStore], Awaitable[Any]]) -> Any:
        for failover in self._failovers:
            await failover.sync_member(self._inner)
        return await fn(self._inner)

    async def get_entry(self, key: str) -> StoredEntry | None:
        return await self._run(lambda s: s.get_entry(key))

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        await self._run(lambda s: s.put_entry(key, raw, ttl, stale_ttl=stale_ttl))

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        return bool(await self._run(lambda s: s.add_entry(key, raw, ttl, stale_ttl=stale_ttl)))

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        return await self._run(lambda s: s.many_entries(keys))

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        await self._run(lambda s: s.put_many_entries(items, ttl))

    async def pull_entry(self, key: str) -> StoredEntry | None:
        return await self._run(lambda s: s.pull_entry(key))

    async def touch(self, key: str, ttl: float) -> bool:
        return bool(await self._run(lambda s: s.touch(key, ttl)))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._run(lambda s: s.increment(key, amount))

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        return int(await self._run(lambda s: s.increment_or_add(key, amount, ttl=ttl)))

    async def forget(self, key: str) -> bool:
        return bool(await self._run(lambda s: s.forget(key)))

    async def flush(self, *, prefix: str | None = None) -> int:
        return int(await self._run(lambda s: s.flush(prefix=prefix)))

    async def prune(self) -> int:
        return int(await self._run(lambda s: s.prune()))

    async def aclose(self) -> None:
        await self._inner.aclose()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def build_store_links(
    stores: Mapping[str, Any],
) -> tuple[dict[int, tuple[object, ...]], dict[int, InvalidationTracker], dict[int, Any]]:
    ns_by_id = {id(s): ("sm_cache", id(s)) for s in stores.values()}
    links: dict[int, set[object]] = {sid: {ns} for sid, ns in ns_by_id.items()}
    trackers: dict[int, InvalidationTracker] = {
        id(s): InvalidationTracker() for s in stores.values()
    }
    parents_by_member: dict[int, list[Any]] = {}
    for store in stores.values():
        members = getattr(store, "stores", ())
        if not members:
            continue
        parent_ns = ns_by_id[id(store)]
        shared_tracker = trackers[id(store)]
        for member in members:
            if id(member) in links:
                links[id(store)].add(ns_by_id[id(member)])
                links[id(member)].add(parent_ns)
                trackers[id(member)] = shared_tracker
                parents = parents_by_member.setdefault(id(member), [])
                if store not in parents:
                    parents.append(store)
    resolved_links = {sid: tuple(targets) for sid, targets in links.items()}
    for store in stores.values():
        bind = getattr(store, "bind_memo_targets", None)
        if callable(bind):
            bind(resolved_links[id(store)])
    synced = {
        sid: FailoverMemberStore(next(s for s in stores.values() if id(s) == sid), parents)
        for sid, parents in parents_by_member.items()
    }
    return resolved_links, trackers, synced


def _backoff_stamp(owner: Any, idx: int, store: Any, mono_us: int) -> int | None:
    peek_fn = getattr(store, "peek_write_stamp", None)
    if callable(peek_fn):
        return int(peek_fn())
    last = owner._last_stamps[idx]
    backoff_fn = getattr(store, "backoff_write_stamp", None)
    if callable(backoff_fn):
        last_mono = owner._last_stamp_mono[idx]
        elapsed_us = 0 if last_mono is None else max(0, mono_us - last_mono)
        res = backoff_fn(last, elapsed_us)
        return int(res) if res is not None else None
    return None


async def _sample_stamp(
    owner: Any,
    idx: int,
    store: Any,
    mono_us: int,
    transient_errors: tuple[type[BaseException], ...],
    *,
    record_failure: bool = True,
) -> int | None:
    fn = getattr(store, "acquire_write_stamp", None)
    if not callable(fn):
        return None
    try:
        stamp = int(await fn())
    except transient_errors as exc:
        if record_failure:
            owner._record_failure(idx, store, exc)
        return _backoff_stamp(owner, idx, store, mono_us)
    owner._last_stamps[idx] = stamp
    owner._last_stamp_mono[idx] = mono_us
    return stamp


async def reserve_store_stamps(
    owner: Any, skip_idx: int, transient_errors: tuple[type[BaseException], ...]
) -> dict[int, int | None]:
    now = owner._clock()
    mono_us = time.monotonic_ns() // 1000
    stamps: dict[int, int | None] = {}
    for idx, store in enumerate(owner._stores):
        if idx == skip_idx:
            if owner._last_stamps[idx] is None and now >= owner._down_until[idx]:
                await _sample_stamp(
                    owner, idx, store, mono_us, transient_errors, record_failure=False
                )
            stamps[idx] = None
            continue
        if now < owner._down_until[idx]:
            stamps[idx] = _backoff_stamp(owner, idx, store, mono_us)
            continue
        stamps[idx] = await _sample_stamp(owner, idx, store, mono_us, transient_errors)
    return stamps


async def propagate_member_invalidations(
    owner: Any,
    skip_idx: int,
    keys: Sequence[str],
    stamps: Mapping[int, int | None],
    transient_errors: tuple[type[BaseException], ...],
) -> None:
    """Invalidate reachable siblings right away so other workers never read stale fallback."""
    now = owner._clock()
    for other_idx, other in enumerate(owner._stores):
        if other_idx == skip_idx:
            continue
        stamp = stamps.get(other_idx)
        if now < owner._down_until[other_idx]:
            owner._mark_stale_keys(other_idx, keys, stamp=stamp, compact=False)
            continue
        forget_stale = getattr(other, "forget_if_stale", None)
        for pos, key in enumerate(keys):
            try:
                if callable(forget_stale):
                    if stamp is not None:
                        await forget_stale(key, stamp)
                    else:
                        logger.warning(
                            "Skipping unstamped invalidation on %s to protect newer writes",
                            type(other).__name__,
                        )
                else:
                    await other.forget(key)
            except transient_errors as exc:
                owner._record_failure(other_idx, other, exc)
                owner._mark_stale_keys(other_idx, keys[pos:], stamp=stamp, compact=False)
                break


async def bound_member_overflow(
    owner: Any, skip_idx: int, transient_errors: tuple[type[BaseException], ...]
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
        with owner._state_lock:
            compact_stale_keys_locked(
                owner._pending_forgets[idx], owner._pending_flushes[idx], owner._flush_cutoffs[idx]
            )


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
    "build_store_links",
    "close_stores",
    "propagate_member_invalidations",
    "reserve_store_stamps",
]
