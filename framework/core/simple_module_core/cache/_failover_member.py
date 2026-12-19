"""Named failover member store proxy applying parent replay and quarantine."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol

from simple_module_core.cache import _failover_quarantine as _q
from simple_module_core.cache._coord import InvalidationTracker
from simple_module_core.cache._types import CacheStore, StoredEntry


class _FailoverSyncParent(Protocol):
    _quarantine: _q.QuarantineState

    def _member_idx(self, member: CacheStore) -> int | None: ...
    async def sync_member(self, member: CacheStore) -> None: ...


class FailoverMemberStore:
    """Wraps a named failover member so direct ops respect parent replay and quarantine."""

    def __init__(self, inner: CacheStore, failovers: Sequence[_FailoverSyncParent]) -> None:
        self._inner = inner
        self._failovers = tuple(failovers)

    async def _run(self, fn: Callable[[CacheStore], Awaitable[Any]]) -> Any:
        for failover in self._failovers:
            await failover.sync_member(self._inner)
        return await fn(self._inner)

    async def _purge(self, keys: Sequence[str]) -> None:
        for failover in self._failovers:
            await failover.sync_member(self._inner)
            if (idx := failover._member_idx(self._inner)) is not None:
                await failover._quarantine.purge_before_mutation(idx, self._inner, keys)

    def _clear_keys(self, keys: Sequence[str]) -> None:
        for failover in self._failovers:
            if (idx := failover._member_idx(self._inner)) is not None:
                for key in keys:
                    failover._quarantine.clear_key(idx, key)

    async def _sync_and_snapshot(
        self, keys: Sequence[str]
    ) -> list[tuple[_FailoverSyncParent, int | None, dict[str, tuple[int, ...]]]]:
        out: list[tuple[_FailoverSyncParent, int | None, dict[str, tuple[int, ...]]]] = []
        for failover in self._failovers:
            await failover.sync_member(self._inner)
            idx = failover._member_idx(self._inner)
            snap = {} if idx is None else failover._quarantine.snapshot_many(idx, keys)
            out.append((failover, idx, snap))
        return out

    async def get_entry(self, key: str) -> StoredEntry | None:
        snaps = await self._sync_and_snapshot((key,))
        entry: StoredEntry | None = await self._inner.get_entry(key)
        for failover, idx, snap in snaps:
            if idx is not None:
                entry = await failover._quarantine.filter_entry_async(
                    idx, self._inner, key, entry, snap.get(key, ())
                )
        return entry

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        await self._run(lambda s: s.put_entry(key, raw, ttl, stale_ttl=stale_ttl))
        self._clear_keys((key,))

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        await self._purge((key,))
        ok = bool(await self._inner.add_entry(key, raw, ttl, stale_ttl=stale_ttl))
        if ok:
            self._clear_keys((key,))
        return ok

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        snaps = await self._sync_and_snapshot(keys)
        res: dict[str, StoredEntry] = await self._inner.many_entries(keys)
        for failover, idx, snap in snaps:
            if idx is not None:
                res = await failover._quarantine.filter_many_async(idx, self._inner, res, snap)
        return res

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        await self._run(lambda s: s.put_many_entries(items, ttl))
        self._clear_keys(tuple(items.keys()))

    async def pull_entry(self, key: str) -> StoredEntry | None:
        snaps = await self._sync_and_snapshot((key,))
        entry: StoredEntry | None = await self._inner.pull_entry(key)
        for failover, idx, snap in snaps:
            if idx is not None:
                entry = await failover._quarantine.filter_entry_async(
                    idx, self._inner, key, entry, snap.get(key, ())
                )
        return entry

    async def touch(self, key: str, ttl: float) -> bool:
        await self._purge((key,))
        return bool(await self._inner.touch(key, ttl))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        await self._purge((key,))
        return await self._inner.increment(key, amount)

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        await self._purge((key,))
        val = int(await self._inner.increment_or_add(key, amount, ttl=ttl))
        self._clear_keys((key,))
        return val

    async def forget(self, key: str) -> bool:
        ok = bool(await self._run(lambda s: s.forget(key)))
        self._clear_keys((key,))
        return ok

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


def restore_forked_replays(
    pending_flushes: list[list[str | None]],
    flush_cutoffs: list[dict[str | None, _q.FlushSpec]],
    pending_forgets: list[dict[str, _q.KeySpec]],
    active_replays: list[Any],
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
            if pfx not in pending_flushes[idx]:
                pending_flushes[idx].append(pfx)
            flush_cutoffs[idx][pfx] = _q.merge_flush_spec(flush_cutoffs[idx].get(pfx), spec, store)
        for k, kspec in keys:
            pending_forgets[idx][k] = _q.merge_key_spec(pending_forgets[idx].get(k), kspec, store)


__all__ = ["FailoverMemberStore", "build_store_links", "restore_forked_replays"]
