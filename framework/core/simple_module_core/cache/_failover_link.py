"""Named failover member store proxy and manager store-linking helpers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol

from simple_module_core.cache._coord import InvalidationTracker
from simple_module_core.cache._failover_replay import _MAX_PENDING_KEYS, compact_stale_keys_locked
from simple_module_core.cache._types import CacheStore, StoredEntry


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


async def reserve_store_stamps(
    owner: Any, skip_idx: int, transient_errors: tuple[type[BaseException], ...]
) -> dict[int, int | None]:
    now = owner._clock()
    stamps: dict[int, int | None] = {}
    for other_idx, other in enumerate(owner._stores):
        if other_idx == skip_idx or now < owner._down_until[other_idx]:
            stamps[other_idx] = None
            continue
        fn = getattr(other, "acquire_write_stamp", None)
        if not callable(fn):
            stamps[other_idx] = None
            continue
        try:
            stamps[other_idx] = int(await fn())
        except transient_errors as exc:
            owner._record_failure(other_idx, other, exc)
            stamps[other_idx] = None
    return stamps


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
    "reserve_store_stamps",
]
