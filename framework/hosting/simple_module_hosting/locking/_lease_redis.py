"""Redis :class:`~simple_module_core.runtime.leases.LeaseBackend` (GH #539).

A lease uses ``SET key token NX PX ttl`` with token-checked Lua scripts;
a semaphore uses a sorted set scored by Redis ``TIME``. Unavailable Redis raises
ConnectionError on acquire, logs/returns False on release, and propagates refresh.
"""

from __future__ import annotations

import asyncio  # noqa: F401 — monkeypatch target in lease cleanup tests
import logging
import os  # noqa: F401 — monkeypatch target in lease cleanup tests
from typing import Any

from simple_module_hosting.locking import _lease_redis_scripts as _scripts
from simple_module_hosting.locking._redis_pool import RedisClientPool, _ClientRecord

logger = logging.getLogger(__name__)
_SOCKET_TIMEOUT = 2.0

# Holder and fence-counter keys live under disjoint prefixes: a name is never
# parsed, so ``foo:fence`` cannot collide with the counter of ``foo``.
_HOLDER_PREFIX = "sm:lease:h:"
_FENCE_PREFIX = "sm:lease:f:"
_SEM_HOLDER_PREFIX = "sm:sem:h:"
_SEM_FENCE_PREFIX = "sm:sem:f:"


def _ms(ttl: float) -> int:
    return max(1, int(ttl * 1000))


class RedisLeaseBackend(RedisClientPool):
    """Leases shared by every process on one Redis."""

    def __init__(self, url: str, *, factory: Any = None) -> None:
        super().__init__(url, factory=factory, socket_timeout=_SOCKET_TIMEOUT, retry_attempts=1)

    def _redis(self) -> Any:
        return self.acquire_client()

    async def _eval(self, script: str, keys: list[str], *args: Any) -> int:
        from redis.exceptions import ConnectionError as RedisConnectionError
        from redis.exceptions import TimeoutError as RedisTimeoutError

        try:
            return int(await self._redis().eval(script, len(keys), *keys, *args))
        except (RedisConnectionError, RedisTimeoutError) as exc:
            if script in (_scripts._ACQUIRE, _scripts._SEM_ACQUIRE):
                raise ConnectionError("Redis lease acquire unavailable") from exc
            if script not in (_scripts._RELEASE, _scripts._SEM_RELEASE):
                raise
            logger.warning("Redis lease release unavailable (%s)", type(exc).__name__)
            return 0

    async def acquire(self, name: str, token: str, ttl: float) -> int | None:
        keys = [_HOLDER_PREFIX + name, _FENCE_PREFIX + name]
        return await self._eval(_scripts._ACQUIRE, keys, token, _ms(ttl)) or None

    async def refresh(self, name: str, token: str, ttl: float) -> bool:
        return bool(await self._eval(_scripts._REFRESH, [_HOLDER_PREFIX + name], token, _ms(ttl)))

    async def release(self, name: str, token: str) -> bool:
        return bool(await self._eval(_scripts._RELEASE, [_HOLDER_PREFIX + name], token))

    async def semaphore_acquire(self, name: str, token: str, slots: int, ttl: float) -> int | None:
        keys = [_SEM_HOLDER_PREFIX + name, _SEM_FENCE_PREFIX + name]
        return await self._eval(_scripts._SEM_ACQUIRE, keys, token, slots, _ms(ttl)) or None

    async def semaphore_refresh(self, name: str, token: str, ttl: float) -> bool:
        k = [_SEM_HOLDER_PREFIX + name]
        return bool(await self._eval(_scripts._SEM_REFRESH, k, token, _ms(ttl)))

    async def semaphore_release(self, name: str, token: str) -> bool:
        return bool(await self._eval(_scripts._SEM_RELEASE, [_SEM_HOLDER_PREFIX + name], token))


__all__ = ["RedisLeaseBackend", "_ClientRecord"]
