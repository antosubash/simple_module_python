"""In-process ``CacheStore`` using ``utcnow()`` for deterministic ``TestClock`` support."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import timedelta

from simple_module_core.cache._codec import check_counter_range, parse_counter
from simple_module_core.cache._coord import register_fork_reset
from simple_module_core.cache._types import StoredEntry
from simple_module_core.runtime.datetimes import utcnow


class MemoryCacheStore:
    """Process-local cache store backed by a dict and ``utcnow()`` timestamps."""

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.RLock()
        self._entries: dict[str, StoredEntry] = {}
        self._stamps: dict[str, int] = {}
        self._last_stamp = 0
        register_fork_reset(self)

    def _reset_forked(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.RLock()

    def _ensure_pid(self) -> None:
        if os.getpid() != self._pid:
            self._reset_forked()

    def _next_stamp_locked(self) -> int:
        self._last_stamp += 1
        return self._last_stamp

    def peek_write_stamp(self) -> int:
        """Non-failing next stamp floor usable during backoff without mutating store state."""
        self._ensure_pid()
        with self._lock:
            return self._last_stamp + 1

    def backoff_write_stamp(self, last_stamp: int | None, elapsed_us: int) -> int:
        """Return an exact non-failing cutoff while this member is in failover backoff."""
        del last_stamp, elapsed_us
        return self.peek_write_stamp()

    async def acquire_write_stamp(self) -> int:
        """Reserve the next monotonic write stamp in this store's local sequence."""
        self._ensure_pid()
        with self._lock:
            return self._next_stamp_locked()

    async def get_entry(self, key: str) -> StoredEntry | None:
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if not entry.is_alive(now):
                del self._entries[key]
                self._stamps.pop(key, None)
                return None
            return entry

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None:
        self._ensure_pid()
        now = utcnow()
        expires_at = now + timedelta(seconds=ttl)
        stale_until = now + timedelta(seconds=stale_ttl) if stale_ttl is not None else None
        with self._lock:
            stamp = self._next_stamp_locked()
            self._entries[key] = StoredEntry(
                raw=raw, expires_at=expires_at, stale_until=stale_until, write_stamp=stamp
            )
            self._stamps[key] = stamp

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool:
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None and existing.is_fresh(now):
                return False
            expires_at = now + timedelta(seconds=ttl)
            stale_until = now + timedelta(seconds=stale_ttl) if stale_ttl is not None else None
            stamp = self._next_stamp_locked()
            self._entries[key] = StoredEntry(
                raw=raw, expires_at=expires_at, stale_until=stale_until, write_stamp=stamp
            )
            self._stamps[key] = stamp
            return True

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]:
        self._ensure_pid()
        now = utcnow()
        out: dict[str, StoredEntry] = {}
        with self._lock:
            for key in keys:
                entry = self._entries.get(key)
                if entry is None:
                    continue
                if not entry.is_alive(now):
                    del self._entries[key]
                    self._stamps.pop(key, None)
                    continue
                out[key] = entry
        return out

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None:
        if not items:
            return
        self._ensure_pid()
        expires_at = utcnow() + timedelta(seconds=ttl)
        with self._lock:
            stamp = self._next_stamp_locked()
            for key, raw in items.items():
                self._entries[key] = StoredEntry(raw=raw, expires_at=expires_at, write_stamp=stamp)
                self._stamps[key] = stamp

    async def pull_entry(self, key: str) -> StoredEntry | None:
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            entry = self._entries.pop(key, None)
            self._stamps.pop(key, None)
            if entry is None or not entry.is_alive(now):
                return None
            return entry

    async def touch(self, key: str, ttl: float) -> bool:
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or not entry.is_fresh(now):
                if entry is not None and not entry.is_alive(now):
                    del self._entries[key]
                    self._stamps.pop(key, None)
                return False
            new_expires = now + timedelta(seconds=ttl)
            new_stale = entry.stale_until
            if new_stale is not None and new_stale < new_expires:
                new_stale = new_expires
            stamp = self._next_stamp_locked()
            self._entries[key] = StoredEntry(
                raw=entry.raw, expires_at=new_expires, stale_until=new_stale, write_stamp=stamp
            )
            self._stamps[key] = stamp
            return True

    async def increment(self, key: str, amount: int = 1) -> int | None:
        check_counter_range(amount)
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or not entry.is_fresh(now):
                if entry is not None and not entry.is_alive(now):
                    del self._entries[key]
                    self._stamps.pop(key, None)
                return None
            updated = check_counter_range(parse_counter(entry.raw) + amount)
            stamp = self._next_stamp_locked()
            self._entries[key] = replace(entry, raw=json.dumps(updated), write_stamp=stamp)
            self._stamps[key] = stamp
            return updated

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int:
        check_counter_range(amount)
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or not entry.is_fresh(now):
                expires_at = now + timedelta(seconds=ttl)
                stamp = self._next_stamp_locked()
                self._entries[key] = StoredEntry(
                    raw=json.dumps(amount), expires_at=expires_at, write_stamp=stamp
                )
                self._stamps[key] = stamp
                return amount
            updated = check_counter_range(parse_counter(entry.raw) + amount)
            stamp = self._next_stamp_locked()
            self._entries[key] = replace(entry, raw=json.dumps(updated), write_stamp=stamp)
            self._stamps[key] = stamp
            return updated

    async def forget(self, key: str) -> bool:
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            entry = self._entries.pop(key, None)
            self._stamps.pop(key, None)
            return entry is not None and entry.is_alive(now)

    async def forget_if_stale(self, key: str, before_stamp: int) -> bool:
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            if self._stamps.get(key, 0) >= before_stamp:
                return False
            entry = self._entries.pop(key, None)
            self._stamps.pop(key, None)
            return entry is not None and entry.is_alive(now)

    async def flush(self, *, prefix: str | None = None) -> int:
        self._ensure_pid()
        with self._lock:
            if prefix is None:
                count = len(self._entries)
                self._entries.clear()
                self._stamps.clear()
                return count
            keys = [k for k in self._entries if k.startswith(prefix)]
            for key in keys:
                del self._entries[key]
                self._stamps.pop(key, None)
            return len(keys)

    async def flush_if_stale(self, *, prefix: str | None = None, before_stamp: int) -> int:
        self._ensure_pid()
        with self._lock:
            keys = [
                k
                for k in self._entries
                if (prefix is None or k.startswith(prefix))
                and self._stamps.get(k, 0) < before_stamp
            ]
            for key in keys:
                del self._entries[key]
                self._stamps.pop(key, None)
            return len(keys)

    async def prune(self) -> int:
        self._ensure_pid()
        now = utcnow()
        with self._lock:
            expired = [k for k, entry in self._entries.items() if not entry.is_alive(now)]
            for key in expired:
                del self._entries[key]
                self._stamps.pop(key, None)
            return len(expired)

    async def aclose(self) -> None:
        return None
