"""Ordered multi-store failover wrapper with serialized, scoped recovery replay."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from concurrent.futures import Future
from typing import TypeVar

from simple_module_core.cache._failover_replay import (
    _MAX_PENDING_KEYS,
    close_stores,
    compact_stale_keys_locked,
    mark_stale_flush,
    mark_stale_keys,
    run_serialized_replay,
)
from simple_module_core.cache._types import (
    CacheStore,
    CacheUnavailableError,
    StoredEntry,
    next_write_stamp,
)

logger = logging.getLogger(__name__)
_T = TypeVar("_T")
_TRANSIENT_ERRORS = (CacheUnavailableError, ConnectionError, TimeoutError, OSError)
_DEFAULT_BACKOFF_SECONDS = 5.0
_DEFAULT_WARN_INTERVAL_SECONDS = 60.0


class FailoverCacheStore:
    """Tries configured :class:`CacheStore` members in order on transient unavailability."""

    def __init__(
        self,
        stores: Sequence[CacheStore],
        *,
        backoff: float = _DEFAULT_BACKOFF_SECONDS,
        warn_every: float = _DEFAULT_WARN_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        owns_stores: bool = True,
    ) -> None:
        if not stores:
            raise ValueError("FailoverCacheStore requires at least one store")
        self._stores = tuple(stores)
        self._backoff = backoff
        self._warn_every = warn_every
        self._clock = clock
        self._owns_stores = owns_stores
        n = len(self._stores)
        self._down_until = [float("-inf")] * n
        self._last_warn = [float("-inf")] * n
        self._state_lock = threading.Lock()
        self._pending_forgets: list[dict[str, int]] = [{} for _ in range(n)]
        self._pending_flushes: list[list[str | None]] = [[] for _ in range(n)]
        self._flush_cutoffs: list[dict[str | None, int]] = [{} for _ in range(n)]
        self._active_replays: list[Future[None] | None] = [None] * n
        self._memo_targets: tuple[object, ...] = ()

    @property
    def stores(self) -> tuple[CacheStore, ...]:
        return self._stores

    def bind_memo_targets(self, memo_targets: Sequence[object]) -> None:
        self._memo_targets = tuple(memo_targets)

    def _mark_stale_keys(
        self, idx: int, keys: Sequence[str], *, stamp: int | None = None, compact: bool = True
    ) -> None:
        cutoff = next_write_stamp() if stamp is None else stamp
        with self._state_lock:
            mark_stale_keys(
                self._pending_forgets[idx],
                self._pending_flushes[idx],
                self._flush_cutoffs[idx],
                keys,
                cutoff,
                compact=compact,
            )

    def _mark_stale_flush(self, idx: int, prefix: str | None) -> None:
        with self._state_lock:
            mark_stale_flush(
                self._pending_forgets[idx],
                self._pending_flushes[idx],
                self._flush_cutoffs[idx],
                prefix,
            )

    async def _replay_pending(self, idx: int, store: CacheStore) -> None:
        await run_serialized_replay(
            store,
            self._pending_flushes[idx],
            self._flush_cutoffs[idx],
            self._pending_forgets[idx],
            self._active_replays,
            idx,
            self._state_lock,
            memo_targets=self._memo_targets,
        )

    async def sync_member(self, member: CacheStore) -> None:
        """Flush any queued failover invalidations targeting *member* before a direct op."""
        for idx, store in enumerate(self._stores):
            if store is member:
                await self._replay_pending(idx, store)

    async def _bound_overflow(self, skip_idx: int) -> None:
        now = self._clock()
        for idx, store in enumerate(self._stores):
            if idx == skip_idx or len(self._pending_forgets[idx]) <= _MAX_PENDING_KEYS:
                continue
            if now >= self._down_until[idx]:
                try:
                    await self._replay_pending(idx, store)
                    continue
                except _TRANSIENT_ERRORS as exc:
                    self._record_failure(idx, store, exc)
            with self._state_lock:
                compact_stale_keys_locked(
                    self._pending_forgets[idx],
                    self._pending_flushes[idx],
                    self._flush_cutoffs[idx],
                )

    async def _try_member(
        self,
        idx: int,
        store: CacheStore,
        op: Callable[[CacheStore], Awaitable[_T]],
        mutate_keys: Sequence[str],
        mark_if: Callable[[_T], bool] | None,
    ) -> tuple[tuple[_T] | None, Exception | None]:
        op_stamp = next_write_stamp() if mutate_keys else 0
        try:
            await self._replay_pending(idx, store)
            result = await op(store)
        except _TRANSIENT_ERRORS as exc:
            self._record_failure(idx, store, exc)
            return None, exc
        if mutate_keys and (mark_if is None or mark_if(result)):
            for other_idx in range(len(self._stores)):
                if other_idx != idx:
                    self._mark_stale_keys(other_idx, mutate_keys, stamp=op_stamp, compact=False)
            await self._bound_overflow(idx)
        return (result,), None

    async def _call(
        self,
        op: Callable[[CacheStore], Awaitable[_T]],
        *,
        mutate_keys: Sequence[str] = (),
        mark_if: Callable[[_T], bool] | None = None,
    ) -> _T:
        last_exc: Exception | None = None
        now = self._clock()
        for idx, store in enumerate(self._stores):
            if now < self._down_until[idx]:
                continue
            wrapped, exc = await self._try_member(idx, store, op, mutate_keys, mark_if)
            if wrapped is not None:
                return wrapped[0]
            last_exc = exc
        if last_exc is None:
            for idx, store in enumerate(self._stores):
                wrapped, exc = await self._try_member(idx, store, op, mutate_keys, mark_if)
                if wrapped is not None:
                    return wrapped[0]
                last_exc = exc
        assert last_exc is not None
        raise CacheUnavailableError(f"All cache failover stores unavailable: {last_exc}") from (
            last_exc
        )

    def _record_failure(self, idx: int, store: CacheStore, exc: Exception) -> None:
        now = self._clock()
        self._down_until[idx] = now + self._backoff
        if now - self._last_warn[idx] >= self._warn_every:
            self._last_warn[idx] = now
            logger.warning(
                "Cache store %s failed (%s); failing over",
                type(store).__name__,
                type(exc).__name__,
            )

    async def _broadcast(
        self,
        op: Callable[[CacheStore], Awaitable[_T]],
        *,
        on_fail: Callable[[int], None] | None = None,
    ) -> list[_T]:
        results: list[_T] = []
        last_exc: Exception | None = None
        for idx, store in enumerate(self._stores):
            try:
                results.append(await op(store))
            except _TRANSIENT_ERRORS as exc:
                last_exc = exc
                self._record_failure(idx, store, exc)
                if on_fail is not None:
                    on_fail(idx)
            except BaseException:
                if on_fail is not None:
                    for rem_idx in range(idx, len(self._stores)):
                        on_fail(rem_idx)
                raise
        if not results and last_exc is not None:
            raise CacheUnavailableError(f"All cache failover stores unavailable: {last_exc}") from (
                last_exc
            )
        return results

    async def get_entry(self, key: str) -> StoredEntry | None:
        return await self._call(lambda s: s.get_entry(key))

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        await self._call(
            lambda s: s.put_entry(key, raw, ttl, stale_ttl=stale_ttl), mutate_keys=(key,)
        )

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        return await self._call(
            lambda s: s.add_entry(key, raw, ttl, stale_ttl=stale_ttl),
            mutate_keys=(key,),
            mark_if=bool,
        )

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        return await self._call(lambda s: s.many_entries(keys))

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        await self._call(lambda s: s.put_many_entries(items, ttl), mutate_keys=tuple(items.keys()))

    async def pull_entry(self, key: str) -> StoredEntry | None:
        return await self._call(
            lambda s: s.pull_entry(key),
            mutate_keys=(key,),
            mark_if=lambda r: r is not None,
        )

    async def touch(self, key: str, ttl: float) -> bool:
        return await self._call(lambda s: s.touch(key, ttl), mutate_keys=(key,), mark_if=bool)

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._call(
            lambda s: s.increment(key, amount),
            mutate_keys=(key,),
            mark_if=lambda r: r is not None,
        )

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        return await self._call(
            lambda s: s.increment_or_add(key, amount, ttl=ttl), mutate_keys=(key,)
        )

    async def forget(self, key: str) -> bool:
        return any(
            await self._broadcast(
                lambda s: s.forget(key), on_fail=lambda idx: self._mark_stale_keys(idx, (key,))
            )
        )

    async def flush(self, *, prefix: str | None = None) -> int:
        return max(
            await self._broadcast(
                lambda s: s.flush(prefix=prefix),
                on_fail=lambda idx: self._mark_stale_flush(idx, prefix),
            ),
            default=0,
        )

    async def prune(self) -> int:
        return sum(await self._broadcast(lambda s: s.prune()))

    async def aclose(self) -> None:
        if self._owns_stores:
            await close_stores(self._stores)


__all__ = ["FailoverCacheStore"]
