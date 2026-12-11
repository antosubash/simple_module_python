"""Unit tests for RedisWindowStore pool sizing, saturation fallback, and outage backoff."""

from __future__ import annotations

import pytest
import redis.asyncio as aioredis
import redis.exceptions as redis_exc
from simple_module_core.web.rate_limit import RateSpec
from simple_module_hosting.rate_limit._rate_limit_store import RedisWindowStore


class _FakeRedis:
    """Minimal Redis stub that counts eval calls and returns incrementing window replies."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.calls = 0

    async def eval(self, _script: str, _numkeys: int, key: str, ttl_ms: int, *_rest) -> list[int]:
        self.calls += 1
        self.counts[key] = self.counts.get(key, 0) + 1
        return [self.counts[key], ttl_ms]


async def test_from_url_uses_blocking_pool_and_closes_cleanly() -> None:
    store = RedisWindowStore.from_url("redis://127.0.0.1:6379/0", max_connections=128)
    pool = store._client.connection_pool
    assert isinstance(pool, aioredis.BlockingConnectionPool)
    assert pool.max_connections == 128
    assert pool.timeout == 0.5
    assert pool.connection_kwargs["socket_connect_timeout"] == 0.5
    assert pool.connection_kwargs["socket_timeout"] == 0.5
    assert store._client.auto_close_connection_pool is True

    closed = False
    close_attr = "aclose" if hasattr(pool, "aclose") else "disconnect"
    orig_close = getattr(pool, close_attr)

    async def _track_close() -> None:
        nonlocal closed
        closed = True
        await orig_close()

    setattr(pool, close_attr, _track_close)
    await store.aclose()
    assert closed is True


@pytest.mark.parametrize("url_timeout", ["60", "inf"])
async def test_from_url_pool_timeout_overrides_url_query_param(url_timeout: str) -> None:
    store = RedisWindowStore.from_url(f"redis://127.0.0.1:6379/0?timeout={url_timeout}")
    try:
        assert store._client.connection_pool.timeout == 0.5
    finally:
        await store.aclose()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_connections": 0},
        {"max_connections": -5},
        {"pool_timeout": -0.1},
        {"pool_timeout": float("inf")},
        {"pool_timeout": float("nan")},
    ],
)
def test_from_url_rejects_invalid_pool_arguments(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        RedisWindowStore.from_url("redis://127.0.0.1:6379/0", **kwargs)


@pytest.mark.parametrize(
    "exc",
    [
        redis_exc.MaxConnectionsError("Too many connections"),
        redis_exc.ConnectionError("No connection available."),
    ],
    ids=["max-connections-error", "blocking-pool-timeout"],
)
async def test_pool_saturation_falls_back_single_call_without_tripping_circuit(
    exc: Exception, caplog
) -> None:
    class _SaturatedTwice(_FakeRedis):
        def __init__(self) -> None:
            super().__init__()
            self.failures_left = 2

        async def eval(self, *a, **k):
            if self.failures_left > 0:
                self.failures_left -= 1
                raise exc
            return await super().eval(*a, **k)

    now = [100.0]
    redis = _SaturatedTwice()
    store = RedisWindowStore(redis, clock=lambda: now[0])
    spec = RateSpec(1, 60)

    with caplog.at_level("WARNING", logger="simple_module.request_guard"):
        first = await store.hit("k", spec)
        second = await store.hit("k", spec)
        # Circuit breaker must NOT be tripped by local pool saturation.
        assert store._down_until == float("-inf")
        # Next call (same timestamp, no backoff elapsed) hits Redis immediately.
        third = await store.hit("k", spec)

    assert first.allowed is True
    assert second.allowed is False  # per-worker fallback enforces the limit
    assert third.allowed is True
    assert redis.calls == 1
    pool_warnings = [r for r in caplog.records if "pool saturated" in r.getMessage()]
    assert len(pool_warnings) == 1  # throttled, not one per request


async def test_real_blocking_pool_timeout_falls_back_without_tripping_circuit(caplog) -> None:
    """Holding the sole slot of a real BlockingConnectionPool triggers fallback, not backoff."""
    store = RedisWindowStore.from_url(
        "redis://127.0.0.1:6379/0", max_connections=1, pool_timeout=0.02
    )
    pool = store._client.connection_pool
    held = pool.get_available_connection()
    spec = RateSpec(1, 60)
    try:
        with caplog.at_level("WARNING", logger="simple_module.request_guard"):
            first = await store.hit("k", spec)
            second = await store.hit("k", spec)
        assert first.allowed is True
        assert second.allowed is False
        assert store._down_until == float("-inf")
        assert any("pool saturated" in r.getMessage() for r in caplog.records)
    finally:
        await pool.release(held)
        await store.aclose()


@pytest.mark.parametrize(
    "exc",
    [
        redis_exc.ConnectionError("Error 111 connecting to 127.0.0.1:6379. Connection refused."),
        redis_exc.TimeoutError("Timeout reading from socket"),
    ],
    ids=["redis-connection-refused", "redis-socket-timeout"],
)
async def test_genuine_redis_outage_still_trips_backoff_circuit(exc: Exception) -> None:
    calls = 0

    class _OutageRedis:
        async def eval(self, *a, **k):
            nonlocal calls
            calls += 1
            raise exc

    now = [100.0]
    store = RedisWindowStore(_OutageRedis(), clock=lambda: now[0])
    spec = RateSpec(5, 60)
    await store.hit("k", spec)
    await store.hit("k", spec)
    assert calls == 1
    assert store._down_until == 105.0
