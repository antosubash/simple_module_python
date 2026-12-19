"""Recording cache fake and ``fake_cache`` pytest fixture (GH #1458)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence

import pytest
from simple_module_core.access.tenancy import DEFAULT_TENANT_ID, TenancyMode
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import StoredEntry
from simple_module_core.cache.manager import CacheManager, configure_cache, reset_cache_manager
from simple_module_core.cache.repository import CacheRepository
from simple_module_core.runtime.datetimes import utcnow


class _RecordingMemoryStore(MemoryCacheStore):
    def __init__(self) -> None:
        super().__init__()
        self.hits: list[str] = []
        self.misses: list[str] = []
        self.writes: list[str] = []
        self.forgets: list[str] = []

    async def peek_entry(self, key: str) -> StoredEntry | None:
        return await super().get_entry(key)

    async def get_entry(self, key: str) -> StoredEntry | None:
        entry = await super().get_entry(key)
        if entry is not None and entry.is_fresh(utcnow()):
            self.hits.append(key)
        else:
            self.misses.append(key)
        return entry

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        self.writes.append(key)
        await super().put_entry(key, raw, ttl, stale_ttl=stale_ttl)

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        stored = await super().add_entry(key, raw, ttl, stale_ttl=stale_ttl)
        if stored:
            self.writes.append(key)
        return stored

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        self.writes.extend(items.keys())
        await super().put_many_entries(items, ttl)

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        entries = await super().many_entries(keys)
        now = utcnow()
        for key in keys:
            entry = entries.get(key)
            if entry is not None and entry.is_fresh(now):
                self.hits.append(key)
            else:
                self.misses.append(key)
        return entries

    async def forget(self, key: str) -> bool:
        self.forgets.append(key)
        return await super().forget(key)


class FakeCache:
    """In-memory cache wrapper that records hits, misses, writes, and forgets."""

    def __init__(
        self,
        *,
        prefix: str = "",
        tenancy_mode: TenancyMode = TenancyMode.SINGLE,
        default_tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        self._store = _RecordingMemoryStore()
        self.manager = CacheManager(
            {"default": self._store},
            default_store="default",
            prefix=prefix,
            tenancy_mode=tenancy_mode,
            default_tenant_id=default_tenant_id,
        )
        self.repo: CacheRepository = self.manager.default()

    @property
    def hits(self) -> list[str]:
        return list(self._store.hits)

    @property
    def misses(self) -> list[str]:
        return list(self._store.misses)

    @property
    def writes(self) -> list[str]:
        return list(self._store.writes)

    @property
    def forgets(self) -> list[str]:
        return list(self._store.forgets)

    def _matches(self, recorded: Sequence[str], full_key: str) -> bool:
        return full_key in recorded

    async def _contains(self, key: str) -> bool:
        entry = await self._store.peek_entry(self.repo._full_key(key))
        return entry is not None and entry.is_fresh(utcnow())

    async def assert_has(self, key: str) -> None:
        assert await self._contains(key), f"Expected cache to contain key {key!r}"

    async def assert_missing(self, key: str) -> None:
        assert not await self._contains(key), f"Expected cache NOT to contain key {key!r}"

    def assert_hit(self, key: str) -> None:
        full_key = self.repo._full_key(key)
        assert self._matches(self._store.hits, full_key), (
            f"Expected cache hit for {key!r}; hits={self._store.hits!r}"
        )

    def assert_miss(self, key: str) -> None:
        full_key = self.repo._full_key(key)
        assert self._matches(self._store.misses, full_key), (
            f"Expected cache miss for {key!r}; misses={self._store.misses!r}"
        )

    def assert_put(self, key: str) -> None:
        full_key = self.repo._full_key(key)
        assert self._matches(self._store.writes, full_key), (
            f"Expected cache write for {key!r}; writes={self._store.writes!r}"
        )

    async def drain(self) -> None:
        await self.manager.drain_background()


@pytest.fixture
async def fake_cache() -> AsyncIterator[FakeCache]:
    """Install a fresh :class:`FakeCache` as the active process cache for one test."""
    fake = FakeCache()
    configure_cache(fake.manager)
    try:
        yield fake
    finally:
        await fake.manager.drain_background(cancel=True)
        reset_cache_manager()


__all__ = ["FakeCache", "fake_cache"]
