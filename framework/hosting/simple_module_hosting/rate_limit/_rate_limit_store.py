"""Window stores behind the rate limiter: Redis when configured, else per-process."""

from __future__ import annotations

import logging
import math
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode

from simple_module_core.web.rate_limit import (
    InProcessWindowStore,
    RateSpec,
    WindowResult,
    WindowStore,
)

logger = logging.getLogger("simple_module.request_guard")

_KEY_PREFIX = "sm:rl:"
# Re-warn about a dead Redis or saturated pool at most this often, not once per request.
_WARN_EVERY = 60.0
# After a Redis error, skip Redis entirely for this long. Without it a blackholed
# Redis costs every anonymous request the full socket timeout.
_BACKOFF = 5.0
# Short timeouts: this is on the request path, and redis-py defaults (5s for
# sockets, 20s for BlockingConnectionPool) would stall requests under load.
_SOCKET_TIMEOUT = 0.5
_POOL_TIMEOUT = 0.5
_DEFAULT_MAX_CONNECTIONS = 100
_POOL_QUERY_PARAMS = frozenset({"timeout", "max_connections"})


def _strip_pool_query_params(url: str) -> str:
    """Drop pool-sizing query params so ``from_url`` kwargs always take precedence."""
    base, sep, rest = url.partition("?")
    if not sep:
        return url
    query, frag_sep, fragment = rest.partition("#")
    kept = [
        (k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k not in _POOL_QUERY_PARAMS
    ]
    new_query = urlencode(kept)
    rebuilt = f"{base}?{new_query}" if new_query else base
    return f"{rebuilt}{frag_sep}{fragment}" if frag_sep else rebuilt


_LUA = """
local c = redis.call('INCR', KEYS[1])
local t = redis.call('PTTL', KEYS[1])
-- t < 0 heals a counter that somehow lost its TTL, which would block that IP forever.
-- ARGV[2] == '1' is a sliding window: every hit restarts it.
if c == 1 or t < 0 or ARGV[2] == '1' then
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
  t = tonumber(ARGV[1])
end
return {c, t}
"""

_RESET_LUA = "redis.call('DEL', KEYS[1]) return 0"

# Read-only twin of ``_LUA``: a missing key is an empty window.
_PEEK_LUA = """
local c = redis.call('GET', KEYS[1])
if not c then return {0, 0} end
return {tonumber(c), redis.call('PTTL', KEYS[1])}
"""


def _parse(reply: Any, empty_retry: int) -> tuple[int, int]:
    """``(count, retry_after)`` from a script's ``{count, pttl}`` reply.

    *empty_retry* is the answer when the key has no TTL left to report.
    """
    count, pttl = int(reply[0]), int(reply[1])
    retry = max(1, -(-pttl // 1000)) if pttl > 0 else empty_retry
    return count, retry


def _is_pool_exhausted(exc: Exception) -> bool:
    """True when *exc* is local connection-pool saturation, not a Redis outage."""
    try:
        from redis.exceptions import ConnectionError as RedisConnectionError
        from redis.exceptions import MaxConnectionsError
    except ImportError:
        return False
    if isinstance(exc, MaxConnectionsError):
        return True
    # BlockingConnectionPool raises redis.exceptions.ConnectionError("No connection available.")
    # when its bounded wait times out (rather than MaxConnectionsError).
    return (
        isinstance(exc, RedisConnectionError)
        and bool(exc.args)
        and exc.args[0] == "No connection available."
    )


class RedisWindowStore:
    """Fixed-window counters in Redis; shared across workers and processes.

    Never takes requests down: on a Redis error the hit is counted in a per-process
    fallback store instead (bounded, weaker than the shared budget but not "no
    limit"), and Redis is re-probed after ``_BACKOFF`` seconds, so recovery is
    automatic and nothing latches. Local pool saturation falls back for the single
    affected request without tripping the outage circuit breaker.
    """

    def __init__(self, client: Any, *, clock=time.monotonic) -> None:
        self._client = client
        self._clock = clock
        self._last_warn = float("-inf")
        self._last_pool_warn = float("-inf")
        self._down_until = float("-inf")
        self._fallback = InProcessWindowStore()

    @classmethod
    def from_url(
        cls,
        url: str,
        *,
        max_connections: int = _DEFAULT_MAX_CONNECTIONS,
        pool_timeout: float = _POOL_TIMEOUT,
    ) -> RedisWindowStore:
        if max_connections < 1:
            raise ValueError("max_connections must be at least 1")
        if not math.isfinite(pool_timeout) or pool_timeout < 0:
            raise ValueError("pool_timeout must be a finite non-negative number")

        import redis.asyncio as aioredis

        # Blocking pool with a short bounded wait so concurrency bursts above
        # max_connections queue briefly instead of immediately raising
        # MaxConnectionsError (redis-py 8 lowered the default pool cap to 100).
        pool = aioredis.BlockingConnectionPool.from_url(
            _strip_pool_query_params(url),
            max_connections=max_connections,
            timeout=pool_timeout,
            socket_connect_timeout=_SOCKET_TIMEOUT,
            socket_timeout=_SOCKET_TIMEOUT,
        )
        # Equivalent to Redis.from_pool(pool), but compatible with redis-py 5.0.0+.
        client = aioredis.Redis(connection_pool=pool)
        client.auto_close_connection_pool = True
        return cls(client)

    async def _eval(self, script: str, key: str, *args: Any) -> Any:
        """Run *script* on *key*; ``None`` means "answer from the per-worker fallback"."""
        if self._clock() < self._down_until:
            return None
        try:
            return await self._client.eval(script, 1, _KEY_PREFIX + key, *args)
        except Exception as exc:
            now = self._clock()
            if _is_pool_exhausted(exc):
                if now - self._last_pool_warn >= _WARN_EVERY:
                    self._last_pool_warn = now
                    logger.warning(
                        "Rate limiter Redis pool saturated (%s); "
                        "using per-worker counter for this request",
                        exc,
                    )
                return None
            self._down_until = now + _BACKOFF
            if now - self._last_warn >= _WARN_EVERY:
                self._last_warn = now
                logger.warning(
                    "Rate limiter Redis unavailable (%s); using per-worker counters", exc
                )
            return None

    async def hit(self, key: str, spec: RateSpec, *, sliding: bool = False) -> WindowResult:
        args = (spec.period * 1000, "1") if sliding else (spec.period * 1000,)
        reply = await self._eval(_LUA, key, *args)
        if reply is None:
            return await self._fallback.hit(key, spec, sliding=sliding)
        count, retry = _parse(reply, spec.period)
        return WindowResult(allowed=count <= spec.limit, retry_after=retry, count=count)

    async def peek(self, key: str, spec: RateSpec) -> WindowResult:
        reply = await self._eval(_PEEK_LUA, key)
        if reply is None:
            return await self._fallback.peek(key, spec)
        count, retry = _parse(reply, 0)
        return WindowResult(allowed=count < spec.limit, retry_after=retry, count=count)

    async def reset(self, key: str) -> None:
        # The fallback too: hits taken during an outage live there.
        await self._fallback.reset(key)
        await self._eval(_RESET_LUA, key)

    async def aclose(self) -> None:
        close = getattr(self._client, "aclose", None) or self._client.close
        await close()


def build_store(redis_url: str | None) -> WindowStore:
    """Redis when configured and importable, else per-process counters."""
    if redis_url:
        try:
            return RedisWindowStore.from_url(redis_url)
        except Exception as exc:  # missing redis package, malformed URL
            logger.warning("Rate limiter cannot use Redis (%s); using per-worker counters", exc)
    return InProcessWindowStore()
