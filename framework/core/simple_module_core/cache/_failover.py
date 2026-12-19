"""Ordered multi-store failover wrapper with serialized, scoped recovery replay."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from concurrent.futures import Future
from typing import TypeVar

from simple_module_core.cache._keys import scope_prefix_of
from simple_module_core.cache._types import CacheStore, CacheUnavailableError, StoredEntry

logger = logging.getLogger(__name__)
_T = TypeVar("_T")
_TRANSIENT_ERRORS = (CacheUnavailableError, ConnectionError, TimeoutError, OSError)
_DEFAULT_BACKOFF_SECONDS = 5.0
_DEFAULT_WARN_INTERVAL_SECONDS = 60.0
_MAX_PENDING_KEYS = 1000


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
        self._pending_forgets: list[set[str]] = [set() for _ in range(n)]
        self._pending_flushes: list[list[str | None]] = [[] for _ in range(n)]
        self._active_replays: list[Future[None] | None] = [None] * n

    @property
    def stores(self) -> tuple[CacheStore, ...]:
        return self._stores

    def _mark_stale_keys(self, idx: int, keys: Sequence[str]) -> None:
        if not keys:
            return
        with self._state_lock:
            pending = self._pending_forgets[idx]
            pending.update(keys)
            if len(pending) > _MAX_PENDING_KEYS:
                scopes = {scope_prefix_of(k) for k in pending}
                pending.clear()
                flushes = self._pending_flushes[idx]
                for scope in sorted(scopes):
                    if scope not in flushes and None not in flushes:
                        flushes.append(scope)

    def _mark_stale_flush(self, idx: int, prefix: str | None) -> None:
        with self._state_lock:
            flushes = self._pending_flushes[idx]
            if prefix is None:
                self._pending_forgets[idx].clear()
                flushes[:] = [None]
            elif None not in flushes and prefix not in flushes:
                flushes.append(prefix)

    async def _replay_pending(self, idx: int, store: CacheStore) -> None:
        while True:
            owner_future: Future[None] | None = None
            wait_future: Future[None] | None = None
            with self._state_lock:
                in_flight = self._active_replays[idx]
                if in_flight is not None:
                    wait_future = in_flight
                elif not self._pending_flushes[idx] and not self._pending_forgets[idx]:
                    return
                else:
                    owner_future = Future()
                    self._active_replays[idx] = owner_future
                    flushes = list(self._pending_flushes[idx])
                    self._pending_flushes[idx].clear()
                    keys = list(self._pending_forgets[idx])
                    self._pending_forgets[idx].clear()

            if wait_future is not None:
                loop = asyncio.get_running_loop()
                done_ev = asyncio.Event()

                def _notify(
                    _f: Future[None],
                    lp: asyncio.AbstractEventLoop = loop,
                    ev: asyncio.Event = done_ev,
                ) -> None:
                    if not lp.is_closed():
                        lp.call_soon_threadsafe(ev.set)

                wait_future.add_done_callback(_notify)
                await done_ev.wait()
                if not wait_future.cancelled():
                    exc = wait_future.exception()
                    if exc is not None:
                        raise exc
                continue

            assert owner_future is not None
            try:
                for i, prefix in enumerate(flushes):
                    try:
                        await store.flush(prefix=prefix)
                    except BaseException:
                        with self._state_lock:
                            self._pending_flushes[idx] = flushes[i:] + self._pending_flushes[idx]
                            self._pending_forgets[idx].update(keys)
                        raise
                for i, key in enumerate(keys):
                    try:
                        await store.forget(key)
                    except BaseException:
                        with self._state_lock:
                            self._pending_forgets[idx].update(keys[i:])
                        raise
            except asyncio.CancelledError:
                with self._state_lock:
                    if self._active_replays[idx] is owner_future:
                        self._active_replays[idx] = None
                if not owner_future.done():
                    owner_future.set_result(None)
                raise
            except BaseException as exc:
                with self._state_lock:
                    if self._active_replays[idx] is owner_future:
                        self._active_replays[idx] = None
                if not owner_future.done():
                    owner_future.set_exception(exc)
                raise
            else:
                with self._state_lock:
                    if self._active_replays[idx] is owner_future:
                        self._active_replays[idx] = None
                if not owner_future.done():
                    owner_future.set_result(None)

    async def _call(
        self,
        op: Callable[[CacheStore], Awaitable[_T]],
        *,
        mutate_keys: Sequence[str] = (),
    ) -> _T:
        last_exc: Exception | None = None
        now = self._clock()
        for idx, store in enumerate(self._stores):
            if now < self._down_until[idx]:
                continue
            try:
                await self._replay_pending(idx, store)
                result = await op(store)
            except _TRANSIENT_ERRORS as exc:
                last_exc = exc
                self._record_failure(idx, store, exc)
            else:
                if mutate_keys:
                    for other_idx in range(len(self._stores)):
                        if other_idx != idx:
                            self._mark_stale_keys(other_idx, mutate_keys)
                return result
        if last_exc is None:
            for idx, store in enumerate(self._stores):
                try:
                    await self._replay_pending(idx, store)
                    result = await op(store)
                except _TRANSIENT_ERRORS as exc:
                    last_exc = exc
                    self._record_failure(idx, store, exc)
                else:
                    if mutate_keys:
                        for other_idx in range(len(self._stores)):
                            if other_idx != idx:
                                self._mark_stale_keys(other_idx, mutate_keys)
                    return result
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
            lambda s: s.add_entry(key, raw, ttl, stale_ttl=stale_ttl), mutate_keys=(key,)
        )

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        return await self._call(lambda s: s.many_entries(keys))

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        await self._call(lambda s: s.put_many_entries(items, ttl), mutate_keys=tuple(items.keys()))

    async def pull_entry(self, key: str) -> StoredEntry | None:
        return await self._call(lambda s: s.pull_entry(key), mutate_keys=(key,))

    async def touch(self, key: str, ttl: float) -> bool:
        return await self._call(lambda s: s.touch(key, ttl), mutate_keys=(key,))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._call(lambda s: s.increment(key, amount), mutate_keys=(key,))

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        return await self._call(
            lambda s: s.increment_or_add(key, amount, ttl=ttl), mutate_keys=(key,)
        )

    async def forget(self, key: str) -> bool:
        results = await self._broadcast(
            lambda s: s.forget(key),
            on_fail=lambda idx: self._mark_stale_keys(idx, (key,)),
        )
        return any(results)

    async def flush(self, *, prefix: str | None = None) -> int:
        results = await self._broadcast(
            lambda s: s.flush(prefix=prefix),
            on_fail=lambda idx: self._mark_stale_flush(idx, prefix),
        )
        return max(results, default=0)

    async def prune(self) -> int:
        results = await self._broadcast(lambda s: s.prune())
        return sum(results)

    async def aclose(self) -> None:
        if not self._owns_stores:
            return
        first_error: Exception | None = None
        for store in self._stores:
            try:
                await store.aclose()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error


__all__ = ["FailoverCacheStore"]
