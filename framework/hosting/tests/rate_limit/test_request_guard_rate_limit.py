"""Shared rate limiter (GH #347): policy, 429 shape, per-rule override, Redis fail-open."""

from __future__ import annotations

import httpx
import pytest
import redis.asyncio as aioredis
import redis.exceptions as redis_exc
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_core.web.rate_limit import (
    InProcessWindowStore,
    RateLimitError,
    RateSpec,
    parse_rate,
)
from simple_module_hosting.rate_limit._rate_limit import RateLimitMiddleware
from simple_module_hosting.rate_limit._rate_limit_store import RedisWindowStore
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class _Auth:
    """Stand-in for AuthMiddleware: marks a request signed in via a header."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (b"x-user", b"1") in scope["headers"]:
            scope.setdefault("state", {})["user"] = object()
        await self.app(scope, receive, send)


def _build(
    public: PublicRouteRegistry,
    *,
    public_rate: str | None = "3/minute",
    authenticated_rate: str | None = None,
    store=None,
) -> Starlette:
    async def ok(request):
        return JSONResponse({"ok": True})

    app = Starlette(
        routes=[
            Route("/api/pub/thing", ok),
            Route("/api/pub/fast", ok),
            Route("/api/private/thing", ok),
        ]
    )
    app.state.public_routes = public
    app.add_middleware(
        RateLimitMiddleware,
        public_rate=public_rate,
        authenticated_rate=authenticated_rate,
        store=store,
    )
    app.add_middleware(_Auth)  # outermost: runs first, like AuthMiddleware
    return app


def _client(app: Starlette) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _public() -> PublicRouteRegistry:
    reg = PublicRouteRegistry()
    reg.add_prefix("/api/pub/")
    return reg


class TestParseRate:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("120/minute", RateSpec(120, 60)),
            ("5/second", RateSpec(5, 1)),
            ("10/10s", RateSpec(10, 10)),
            ("1000/hours", RateSpec(1000, 3600)),
            ("2/day", RateSpec(2, 86400)),
        ],
    )
    def test_valid(self, raw: str, expected: RateSpec) -> None:
        assert parse_rate(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "off", "none", "0", "0/minute"])
    def test_disabled(self, raw) -> None:
        assert parse_rate(raw) is None

    @pytest.mark.parametrize("raw", ["fast", "10", "10/fortnight", "/minute"])
    def test_invalid_raises(self, raw: str) -> None:
        with pytest.raises(RateLimitError):
            parse_rate(raw)

    def test_public_rule_validates_rate_at_registration(self) -> None:
        with pytest.raises(RateLimitError):
            PublicRouteRegistry().add_prefix("/x", rate="bogus")


class TestPolicy:
    async def test_anonymous_public_route_gets_429_with_retry_after(self) -> None:
        async with _client(_build(_public())) as c:
            for _ in range(3):
                assert (await c.get("/api/pub/thing")).status_code == 200
            r = await c.get("/api/pub/thing")
        assert r.status_code == 429
        assert 1 <= int(r.headers["retry-after"]) <= 60
        assert r.json()["retry_after"] == int(r.headers["retry-after"])
        assert r.headers["content-type"].startswith("application/json")

    async def test_authenticated_traffic_untouched(self) -> None:
        async with _client(_build(_public())) as c:
            for _ in range(10):
                r = await c.get("/api/pub/thing", headers={"x-user": "1"})
                assert r.status_code == 200

    async def test_authenticated_opt_in(self) -> None:
        app = _build(_public(), authenticated_rate="2/minute")
        async with _client(app) as c:
            codes = [
                (await c.get("/api/private/thing", headers={"x-user": "1"})).status_code
                for _ in range(3)
            ]
        assert codes == [200, 200, 429]

    async def test_non_public_route_untouched(self) -> None:
        async with _client(_build(_public())) as c:
            for _ in range(10):
                assert (await c.get("/api/private/thing")).status_code == 200

    async def test_per_rule_override_replaces_default(self) -> None:
        reg = PublicRouteRegistry()
        reg.add_exact("/api/pub/fast", rate="1/minute")
        reg.add_prefix("/api/pub/")
        async with _client(_build(reg)) as c:
            assert (await c.get("/api/pub/fast")).status_code == 200
            assert (await c.get("/api/pub/fast")).status_code == 429
            # a sibling still gets the default 3/minute — its own bucket
            for _ in range(3):
                assert (await c.get("/api/pub/thing")).status_code == 200
            assert (await c.get("/api/pub/thing")).status_code == 429

    async def test_rule_rate_off_exempts_rule(self) -> None:
        reg = PublicRouteRegistry()
        reg.add_prefix("/api/pub/", rate="off")
        async with _client(_build(reg)) as c:
            for _ in range(10):
                assert (await c.get("/api/pub/thing")).status_code == 200

    async def test_disabled_default_skips_limiting(self) -> None:
        async with _client(_build(_public(), public_rate="off")) as c:
            for _ in range(10):
                assert (await c.get("/api/pub/thing")).status_code == 200

    async def test_buckets_are_per_client_ip(self) -> None:
        app = _build(_public())
        transports = [
            httpx.ASGITransport(app=app, client=("1.1.1.1", 1)),
            httpx.ASGITransport(app=app, client=("2.2.2.2", 1)),
        ]
        a = httpx.AsyncClient(transport=transports[0], base_url="http://t")
        b = httpx.AsyncClient(transport=transports[1], base_url="http://t")
        async with a, b:
            for _ in range(3):
                await a.get("/api/pub/thing")
            assert (await a.get("/api/pub/thing")).status_code == 429
            assert (await b.get("/api/pub/thing")).status_code == 200


class TestInProcessStore:
    async def test_window_resets(self) -> None:
        clock = _FakeClock()
        store = InProcessWindowStore(clock=clock)
        spec = RateSpec(2, 60)
        assert (await store.hit("k", spec)).allowed
        assert (await store.hit("k", spec)).allowed
        denied = await store.hit("k", spec)
        assert not denied.allowed and denied.retry_after == 60
        clock.now += 61
        assert (await store.hit("k", spec)).allowed


class _FakeRedis:
    """Implements just the Lua script's contract: INCR + PEXPIRE + PTTL."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.calls = 0

    async def eval(self, script: str, numkeys: int, key: str, period_ms: int):
        self.calls += 1
        self.counts[key] = self.counts.get(key, 0) + 1
        return [self.counts[key], period_ms]


class _DeadRedis:
    calls = 0

    async def eval(self, *a, **k):
        type(self).calls += 1
        raise ConnectionError("redis down")


class TestRedisStore:
    async def test_counts_in_redis_and_limits(self) -> None:
        fake = _FakeRedis()
        app = _build(_public(), store=RedisWindowStore(fake))
        async with _client(app) as c:
            codes = [(await c.get("/api/pub/thing")).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        assert fake.calls == 4
        assert any(k.startswith("sm:rl:public:") for k in fake.counts)

    async def test_retry_after_comes_from_pttl(self) -> None:
        store = RedisWindowStore(_FakeRedis())
        result = await store.hit("k", RateSpec(1, 30))
        assert result.retry_after == 30

    async def test_redis_down_falls_back_to_per_worker_limit(self, caplog) -> None:
        app = _build(_public(), store=RedisWindowStore(_DeadRedis()))
        with caplog.at_level("WARNING", logger="simple_module.request_guard"):
            async with _client(app) as c:
                codes = [(await c.get("/api/pub/thing")).status_code for _ in range(10)]
        assert codes[:3] == [200, 200, 200]  # an outage must not take the site down...
        assert set(codes[3:]) == {429}  # ...nor silently remove the limit
        warnings = [r for r in caplog.records if "per-worker counters" in r.getMessage()]
        assert len(warnings) == 1  # throttled, not one per request

    async def test_redis_down_backs_off_instead_of_retrying_each_request(self) -> None:
        _DeadRedis.calls = 0
        now = [100.0]
        store = RedisWindowStore(_DeadRedis(), clock=lambda: now[0])
        for _ in range(20):
            await store.hit("k", RateSpec(1, 60))
        assert _DeadRedis.calls == 1
        now[0] += 6  # backoff elapsed: Redis is probed again
        await store.hit("k", RateSpec(1, 60))
        assert _DeadRedis.calls == 2

    async def test_redis_recovers_and_limits_apply_again(self) -> None:
        class _Flaky(_FakeRedis):
            down = True

            async def eval(self, *a, **k):
                if self.down:
                    raise ConnectionError("redis down")
                return await super().eval(*a, **k)

        now = [100.0]
        redis = _Flaky()
        store = RedisWindowStore(redis, clock=lambda: now[0])
        spec = RateSpec(2, 60)
        await store.hit("k", spec)  # outage: served by the per-worker fallback
        assert redis.calls == 0
        redis.down = False
        now[0] += 6  # backoff elapsed: Redis is the source of truth again
        results = [await store.hit("k", spec) for _ in range(3)]
        assert [r.allowed for r in results] == [True, True, False]
        assert redis.calls == 3

    def test_script_heals_a_counter_without_ttl(self) -> None:
        from simple_module_hosting.rate_limit._rate_limit_store import _LUA

        # A key that lost its TTL would block that IP forever; the script re-arms it.
        assert "t < 0" in _LUA and "PEXPIRE" in _LUA

    async def test_from_url_uses_blocking_pool_and_closes_cleanly(self) -> None:
        store = RedisWindowStore.from_url("redis://127.0.0.1:6379/0", max_connections=128)
        pool = store._client.connection_pool
        assert isinstance(pool, aioredis.BlockingConnectionPool)
        assert pool.max_connections == 128
        assert pool.timeout == 0.5
        assert pool.connection_kwargs["socket_connect_timeout"] == 0.5
        assert pool.connection_kwargs["socket_timeout"] == 0.5
        assert store._client.auto_close_connection_pool is True

        closed = False
        orig_aclose = pool.aclose

        async def _track_aclose() -> None:
            nonlocal closed
            closed = True
            await orig_aclose()

        pool.aclose = _track_aclose  # type: ignore[method-assign]
        await store.aclose()
        assert closed is True

    @pytest.mark.parametrize(
        "exc",
        [
            redis_exc.MaxConnectionsError("Too many connections"),
            redis_exc.ConnectionError("No connection available."),
        ],
        ids=["max-connections-error", "blocking-pool-timeout"],
    )
    async def test_pool_saturation_falls_back_single_call_without_tripping_circuit(
        self, exc: Exception, caplog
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
        spec = RateSpec(5, 60)

        with caplog.at_level("WARNING", logger="simple_module.request_guard"):
            first = await store.hit("k", spec)
            second = await store.hit("k", spec)
            # Circuit breaker must NOT be tripped by local pool saturation.
            assert store._down_until == float("-inf")
            # Next call (same timestamp, no backoff elapsed) hits Redis immediately.
            third = await store.hit("k", spec)

        assert first.allowed is True
        assert second.allowed is True
        assert third.allowed is True
        assert redis.calls == 1
        pool_warnings = [r for r in caplog.records if "pool saturated" in r.getMessage()]
        assert len(pool_warnings) == 1  # throttled, not one per request

    @pytest.mark.parametrize(
        "exc",
        [
            redis_exc.ConnectionError(
                "Error 111 connecting to 127.0.0.1:6379. Connection refused."
            ),
            redis_exc.TimeoutError("Timeout reading from socket"),
        ],
        ids=["redis-connection-refused", "redis-socket-timeout"],
    )
    async def test_genuine_redis_outage_still_trips_backoff_circuit(self, exc: Exception) -> None:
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


class TestWiredIntoApp:
    async def test_real_pipeline_limits_registered_public_route(self, app, client) -> None:
        app.state.public_routes.add_exact("/health", rate="2/minute")
        codes = [(await client.get("/health")).status_code for _ in range(3)]
        assert 429 not in codes[:2]
        assert codes[2] == 429

    async def test_authenticated_client_untouched(self, app, authenticated_client) -> None:
        app.state.public_routes.add_exact("/health", rate="1/minute")
        for _ in range(4):
            assert (await authenticated_client.get("/health")).status_code != 429

    async def test_html_request_gets_error_page(self, app, client) -> None:
        app.state.public_routes.add_exact("/health", rate="1/minute")
        await client.get("/health")
        r = await client.get("/health", headers={"accept": "text/html", "x-inertia": "true"})
        assert r.status_code == 429
        assert r.json()["component"] == "Error"
        assert "retry-after" in r.headers
