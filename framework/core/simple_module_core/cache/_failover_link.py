"""Member proxy ensuring named failover member stores stay consistent with queued replays."""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol

from simple_module_core.cache._keys import scope_prefix_of
from simple_module_core.cache._types import CacheStore, StoredEntry

_MAX_PENDING_KEYS = 1000


def mark_stale_keys(
    pending_forgets: set[str], pending_flushes: list[str | None], keys: Sequence[str]
) -> None:
    if not keys:
        return
    pending_forgets.update(keys)
    if len(pending_forgets) > _MAX_PENDING_KEYS:
        scopes = {scope_prefix_of(k) for k in pending_forgets}
        pending_forgets.clear()
        for scope in sorted(scopes):
            if scope not in pending_flushes and None not in pending_flushes:
                pending_flushes.append(scope)


def mark_stale_flush(
    pending_forgets: set[str], pending_flushes: list[str | None], prefix: str | None
) -> None:
    if prefix is None:
        pending_forgets.clear()
        pending_flushes[:] = [None]
    elif None not in pending_flushes and prefix not in pending_flushes:
        pending_flushes.append(prefix)


async def replay_member_queue(
    store: CacheStore,
    flushes: list[str | None],
    keys: list[str],
    pending_flushes: list[str | None],
    pending_forgets: set[str],
    lock: threading.Lock,
) -> None:
    """Replay queued flushes then key deletions onto *store*, restoring leftovers on abort."""
    for i, prefix in enumerate(flushes):
        try:
            await store.flush(prefix=prefix)
        except BaseException:
            with lock:
                pending_flushes[:] = flushes[i:] + pending_flushes
                pending_forgets.update(keys)
            raise
    for i, key in enumerate(keys):
        try:
            await store.forget(key)
        except BaseException:
            with lock:
                pending_forgets.update(keys[i:])
            raise


class _FailoverSyncParent(Protocol):
    async def sync_member(self, member: CacheStore) -> None: ...


class FailoverMemberStore:
    """Wraps a failover member store so direct operations flush pending replay first."""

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


__all__ = ["FailoverMemberStore", "mark_stale_flush", "mark_stale_keys", "replay_member_queue"]
