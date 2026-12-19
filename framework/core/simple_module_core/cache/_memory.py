"""In-process ``CacheStore`` using ``utcnow()`` for deterministic ``TestClock`` support."""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping, Sequence
from datetime import timedelta

from simple_module_core.cache._codec import parse_counter
from simple_module_core.cache._types import StoredEntry
from simple_module_core.runtime.datetimes import utcnow


class MemoryCacheStore:
    """Process-local cache store backed by a dict and ``utcnow()`` timestamps."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[str, StoredEntry] = {}

    async def get_entry(self, key: str) -> StoredEntry | None:
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if not entry.is_alive(now):
                del self._entries[key]
                return None
            return entry

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        now = utcnow()
        expires_at = now + timedelta(seconds=ttl)
        stale_until = now + timedelta(seconds=stale_ttl) if stale_ttl is not None else None
        with self._lock:
            self._entries[key] = StoredEntry(
                raw=raw, expires_at=expires_at, stale_until=stale_until
            )

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        now = utcnow()
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None and existing.is_fresh(now):
                return False
            expires_at = now + timedelta(seconds=ttl)
            stale_until = now + timedelta(seconds=stale_ttl) if stale_ttl is not None else None
            self._entries[key] = StoredEntry(
                raw=raw, expires_at=expires_at, stale_until=stale_until
            )
            return True

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        now = utcnow()
        out: dict[str, StoredEntry] = {}
        with self._lock:
            for key in keys:
                entry = self._entries.get(key)
                if entry is None:
                    continue
                if not entry.is_alive(now):
                    del self._entries[key]
                    continue
                out[key] = entry
        return out

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        if not items:
            return
        expires_at = utcnow() + timedelta(seconds=ttl)
        with self._lock:
            for key, raw in items.items():
                self._entries[key] = StoredEntry(raw=raw, expires_at=expires_at)

    async def pull_entry(self, key: str) -> StoredEntry | None:
        now = utcnow()
        with self._lock:
            entry = self._entries.pop(key, None)
            if entry is None or not entry.is_alive(now):
                return None
            return entry

    async def touch(self, key: str, ttl: float) -> bool:
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or not entry.is_fresh(now):
                if entry is not None and not entry.is_alive(now):
                    del self._entries[key]
                return False
            new_expires = now + timedelta(seconds=ttl)
            new_stale = entry.stale_until
            if new_stale is not None and new_stale < new_expires:
                new_stale = new_expires
            self._entries[key] = StoredEntry(
                raw=entry.raw, expires_at=new_expires, stale_until=new_stale
            )
            return True

    async def increment(self, key: str, amount: int = 1) -> int | None:
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or not entry.is_fresh(now):
                if entry is not None and not entry.is_alive(now):
                    del self._entries[key]
                return None
            updated = parse_counter(entry.raw) + amount
            self._entries[key] = StoredEntry(
                raw=json.dumps(updated),
                expires_at=entry.expires_at,
                stale_until=entry.stale_until,
            )
            return updated

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or not entry.is_fresh(now):
                expires_at = now + timedelta(seconds=ttl)
                self._entries[key] = StoredEntry(raw=json.dumps(amount), expires_at=expires_at)
                return amount
            updated = parse_counter(entry.raw) + amount
            self._entries[key] = StoredEntry(
                raw=json.dumps(updated),
                expires_at=entry.expires_at,
                stale_until=entry.stale_until,
            )
            return updated

    async def forget(self, key: str) -> bool:
        now = utcnow()
        with self._lock:
            entry = self._entries.pop(key, None)
            return entry is not None and entry.is_alive(now)

    async def flush(self, *, prefix: str | None = None) -> int:
        with self._lock:
            if prefix is None:
                count = len(self._entries)
                self._entries.clear()
                return count
            keys = [k for k in self._entries if k.startswith(prefix)]
            for key in keys:
                del self._entries[key]
            return len(keys)

    async def prune(self) -> int:
        now = utcnow()
        with self._lock:
            expired = [k for k, entry in self._entries.items() if not entry.is_alive(now)]
            for key in expired:
                del self._entries[key]
            return len(expired)

    async def aclose(self) -> None:
        return None


__all__ = ["MemoryCacheStore"]
