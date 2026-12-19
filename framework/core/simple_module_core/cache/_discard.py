"""No-op ``CacheStore`` that always misses and discards all writes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from simple_module_core.cache._types import StoredEntry


class DiscardCacheStore:
    """Explicitly disables caching while preserving the ``CacheStore`` contract."""

    async def get_entry(self, key: str) -> StoredEntry | None:
        return None

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        return None

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        return True

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        return {}

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        return None

    async def pull_entry(self, key: str) -> StoredEntry | None:
        return None

    async def touch(self, key: str, ttl: float) -> bool:
        return False

    async def increment(self, key: str, amount: int = 1) -> int | None:
        return None

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        return amount

    async def forget(self, key: str) -> bool:
        return False

    async def flush(self, *, prefix: str | None = None) -> int:
        return 0

    async def prune(self) -> int:
        return 0

    async def aclose(self) -> None:
        return None


__all__ = ["DiscardCacheStore"]
