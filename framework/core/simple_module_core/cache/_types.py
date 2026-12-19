"""Shared cache types, exceptions, TTL helpers, and the ``CacheStore`` protocol."""

from __future__ import annotations

import inspect
import math
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal, Protocol, runtime_checkable

from simple_module_core.runtime.datetimes import is_clock_overridden

type Scope = Literal["tenant", "platform"]
type Duration = float | int | timedelta

DEFAULT_LOCK_TTL = 30.0
DEFAULT_PRUNE_INTERVAL = 3600.0
CACHE_KEY_MAX_LENGTH: Final = 512
LEASE_NAME_MAX_LENGTH: Final = 255
MAX_SAFE_COUNTER: Final = (1 << 53) - 1
MIN_SAFE_COUNTER: Final = -MAX_SAFE_COUNTER
VALID_CACHE_STORES: Final[frozenset[str]] = frozenset(
    {"auto", "memory", "database", "redis", "failover", "discard"}
)


class CacheError(Exception):
    """Base exception for cache failures."""


class CacheDecodeError(CacheError):
    """Cached JSON payload could not be decoded as the requested type."""


class CacheUnavailableError(CacheError):
    """Cache backend is temporarily unreachable or saturated."""


@dataclass(frozen=True, slots=True)
class StoredEntry:
    """One serialized cache row with fresh expiry and optional SWR grace window."""

    raw: str
    expires_at: datetime
    stale_until: datetime | None = None
    observed_at: datetime | None = None
    observed_mono: float | None = None
    write_stamp: int | None = field(default=None, compare=False, repr=False)

    def effective_now(self, fallback: datetime) -> datetime:
        """Use store observation time (+ monotonic elapsed) unless ``TestClock`` overrides."""
        if self.observed_at is None or is_clock_overridden():
            return fallback
        if self.observed_mono is None:
            return self.observed_at
        elapsed = max(0.0, time.monotonic() - self.observed_mono)
        return self.observed_at + timedelta(seconds=elapsed)

    def is_fresh(self, now: datetime) -> bool:
        """True while the entry may be served without refresh."""
        return self.expires_at > now

    def is_stale(self, now: datetime) -> bool:
        """True after fresh expiry while still inside the SWR grace window."""
        return self.expires_at <= now and self.stale_until is not None and self.stale_until > now

    def is_alive(self, now: datetime) -> bool:
        """True while fresh or inside the SWR grace window."""
        limit = self.stale_until if self.stale_until is not None else self.expires_at
        return limit > now


_STAMP_LOCK = threading.Lock()
_LAST_WRITE_STAMP = 0


def _reset_stamp_lock_after_fork() -> None:
    global _STAMP_LOCK
    _STAMP_LOCK = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_stamp_lock_after_fork)


def next_local_stamp() -> int:
    """Return a strictly monotonic UTC-microsecond stamp within the current process only."""
    global _LAST_WRITE_STAMP
    with _STAMP_LOCK:
        now_us = time.time_ns() // 1000
        stamp = now_us if now_us > _LAST_WRITE_STAMP else _LAST_WRITE_STAMP + 1
        _LAST_WRITE_STAMP = stamp
        return stamp


def coerce_seconds(value: Duration, *, name: str = "ttl") -> float:
    """Validate and convert a positive finite duration to seconds."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive number or timedelta, got bool")
    seconds = value.total_seconds() if isinstance(value, timedelta) else float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return seconds


async def invoke_factory(factory: Callable[[], Any]) -> Any:
    """Invoke a sync or async cache factory and await if needed."""
    result = factory()
    if inspect.isawaitable(result):
        return await result
    return result


@runtime_checkable
class CacheStore(Protocol):
    """Low-level async storage contract shared by memory, DB, Redis, and failover."""

    async def get_entry(self, key: str) -> StoredEntry | None: ...

    async def put_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> None: ...

    async def add_entry(
        self, key: str, raw: str, ttl: float, *, stale_ttl: float | None = None
    ) -> bool: ...

    async def many_entries(self, keys: Sequence[str]) -> dict[str, StoredEntry]: ...

    async def put_many_entries(self, items: Mapping[str, str], ttl: float) -> None: ...

    async def pull_entry(self, key: str) -> StoredEntry | None: ...

    async def touch(self, key: str, ttl: float) -> bool: ...

    async def increment(self, key: str, amount: int = 1) -> int | None: ...

    async def increment_or_add(self, key: str, amount: int = 1, *, ttl: float) -> int: ...

    async def forget(self, key: str) -> bool: ...

    async def flush(self, *, prefix: str | None = None) -> int: ...

    async def prune(self) -> int: ...

    async def aclose(self) -> None: ...


__all__ = [
    "CACHE_KEY_MAX_LENGTH",
    "DEFAULT_LOCK_TTL",
    "DEFAULT_PRUNE_INTERVAL",
    "LEASE_NAME_MAX_LENGTH",
    "MAX_SAFE_COUNTER",
    "MIN_SAFE_COUNTER",
    "VALID_CACHE_STORES",
    "CacheDecodeError",
    "CacheError",
    "CacheStore",
    "CacheUnavailableError",
    "Duration",
    "Scope",
    "StoredEntry",
    "coerce_seconds",
    "invoke_factory",
    "next_local_stamp",
]
