"""Ordered failover ``CacheStore`` with short error backoff and rate-limited warnings."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TypeVar

from simple_module_core.cache._types import CacheStore, CacheUnavailableError, StoredEntry

logger = logging.getLogger(__name__)

_BACKOFF_SECONDS = 5.0
_WARN_EVERY_SECONDS = 60.0
_TRANSIENT_ERRORS = (CacheUnavailableError, ConnectionError, TimeoutError)
_T = TypeVar("_T")


class FailoverCacheStore:
    """Tries configured stores in order on transient unavailability errors.

    Locks are managed outside ``CacheStore`` by ``simple_module_core.runtime.leases``
    and therefore never fail over across stores.
    """

    def __init__(
        self,
        stores: Sequence[CacheStore],
        *,
        backoff: float = _BACKOFF_SECONDS,
        warn_every: float = _WARN_EVERY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not stores:
            raise ValueError("FailoverCacheStore requires at least one store")
        self._stores = tuple(stores)
        self._backoff = backoff
        self._warn_every = warn_every
        self._clock = clock
        self._down_until = [float("-inf")] * len(self._stores)
        self._last_warn = [float("-inf")] * len(self._stores)

    @property
    def stores(self) -> tuple[CacheStore, ...]:
        return self._stores

    async def _call(self, op: Callable[[CacheStore], Awaitable[_T]]) -> _T:
        last_exc: Exception | None = None
        now = self._clock()
        attempted = False
        for idx, store in enumerate(self._stores):
            if now < self._down_until[idx]:
                continue
            attempted = True
            try:
                return await op(store)
            except _TRANSIENT_ERRORS as exc:
                last_exc = exc
                self._record_failure(idx, store, exc)
        # If every store was in backoff, still probe the primary once? No — wait until
        # backoff expires unless we never attempted any store; then probe in order.
        if not attempted:
            for idx, store in enumerate(self._stores):
                try:
                    return await op(store)
                except _TRANSIENT_ERRORS as exc:
                    last_exc = exc
                    self._record_failure(idx, store, exc)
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
                "Cache store %s unavailable (%s); failing over",
                type(store).__name__,
                type(exc).__name__,
            )

    async def get_entry(self, key: str) -> StoredEntry | None:
        return await self._call(lambda s: s.get_entry(key))

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        await self._call(lambda s: s.put_entry(key, raw, ttl, stale_ttl=stale_ttl))

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        return await self._call(lambda s: s.add_entry(key, raw, ttl, stale_ttl=stale_ttl))

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        return await self._call(lambda s: s.many_entries(keys))

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        await self._call(lambda s: s.put_many_entries(items, ttl))

    async def pull_entry(self, key: str) -> StoredEntry | None:
        return await self._call(lambda s: s.pull_entry(key))

    async def touch(self, key: str, ttl: float) -> bool:
        return await self._call(lambda s: s.touch(key, ttl))

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return await self._call(lambda s: s.increment(key, amount))

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        return await self._call(lambda s: s.increment_or_add(key, amount, ttl=ttl))

    async def forget(self, key: str) -> bool:
        return await self._call(lambda s: s.forget(key))

    async def flush(self, *, prefix: str | None = None) -> int:
        return await self._call(lambda s: s.flush(prefix=prefix))

    async def prune(self) -> int:
        return await self._call(lambda s: s.prune())

    async def aclose(self) -> None:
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
