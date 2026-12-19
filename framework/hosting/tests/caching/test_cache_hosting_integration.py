"""Tests for cache settings validation, store selection, ``CacheDep``, and lifespan cleanup."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from simple_module_core.cache._discard import DiscardCacheStore
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache.manager import CacheManager, configure_cache, get_cache
from simple_module_db.engine.cache import DbCacheStore
from simple_module_hosting.boot import _lifespan
from simple_module_hosting.caching import builder
from simple_module_hosting.caching._redis import RedisCacheStore
from simple_module_hosting.caching.builder import build_cache_manager, cache_prune_job
from simple_module_hosting.caching.deps import get_cache_dep
from simple_module_hosting.config.bootstrap_settings import BootstrapSettings


def test_bootstrap_settings_cache_validation() -> None:
    s = BootstrapSettings(
        _env_file=None,
        cache_store="FAILOVER",
        cache_failover_stores="redis, database",
    )
    assert s.cache_store == "failover"
    assert s.cache_failover_stores == ("redis", "database")

    s_json = BootstrapSettings(_env_file=None, cache_failover_stores='["database", "memory"]')
    assert s_json.cache_failover_stores == ("database", "memory")

    with pytest.raises(ValueError, match="SM_CACHE_STORE"):
        BootstrapSettings(_env_file=None, cache_store="bogus")
    with pytest.raises(ValueError, match="cache_failover_stores"):
        BootstrapSettings(_env_file=None, cache_failover_stores="[123]")
    with pytest.raises(ValueError, match="failover"):
        BootstrapSettings(_env_file=None, cache_failover_stores='["auto"]')
    with pytest.raises(ValueError, match="Duplicate"):
        BootstrapSettings(_env_file=None, cache_failover_stores="redis,redis")
    with pytest.raises(ValueError, match="Duplicate"):
        BootstrapSettings(_env_file=None, cache_failover_stores='["memory", "memory"]')


def test_auto_selection_and_explicit_errors(engine, monkeypatch) -> None:
    monkeypatch.setattr(builder, "_redis_installed", lambda: True)
    mgr_redis = build_cache_manager(
        store="auto", redis_url="redis://localhost:6379/0", engine=engine
    )
    assert isinstance(mgr_redis.default().store, RedisCacheStore)
    assert mgr_redis.default().store._pool._retry_attempts == 0  # type: ignore[attr-defined]

    # SQLite in auto mode selects MemoryCacheStore; Postgres selects DbCacheStore.
    mgr_sqlite_auto = build_cache_manager(store="auto", redis_url=None, engine=engine)
    assert isinstance(mgr_sqlite_auto.default().store, MemoryCacheStore)

    pg_like = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    mgr_pg_auto = build_cache_manager(store="auto", redis_url=None, engine=pg_like)  # type: ignore[arg-type]
    assert isinstance(mgr_pg_auto.default().store, DbCacheStore)

    mgr_db_explicit = build_cache_manager(store="database", redis_url=None, engine=engine)
    assert isinstance(mgr_db_explicit.default().store, DbCacheStore)

    mgr_mem = build_cache_manager(store="auto", redis_url=None, engine=None)
    assert isinstance(mgr_mem.default().store, MemoryCacheStore)

    mgr_discard = build_cache_manager(store="discard")
    assert isinstance(mgr_discard.default().store, DiscardCacheStore)

    mgr_fo = build_cache_manager(store="failover", failover_stores=("memory", "discard"))
    assert isinstance(mgr_fo.default().store, FailoverCacheStore)
    with pytest.raises(ValueError, match="Duplicate"):
        build_cache_manager(store="failover", failover_stores=("memory", "memory"))

    with pytest.raises(ValueError, match="SM_REDIS_URL"):
        build_cache_manager(store="redis", redis_url=None)

    monkeypatch.setattr(builder, "_redis_installed", lambda: False)
    with pytest.raises(RuntimeError, match="redis"):
        build_cache_manager(store="redis", redis_url="redis://localhost:6379/0")


async def test_services_cache_dep_and_opt_in_prune_job(app) -> None:
    assert isinstance(app.state.sm.cache, CacheManager)
    assert app.state.sm.schedules.get("sm.cache.prune") is None

    req = SimpleNamespace(app=app)
    assert get_cache_dep(req) is app.state.sm.cache.default()

    job = cache_prune_job()
    assert job.name == "sm.cache.prune"
    assert job.scope == "platform"
    await job.handler(SimpleNamespace(app=app))


async def test_lifespan_drains_and_closes_cache_manager(monkeypatch) -> None:
    events: list[str] = []

    class _TrackingCacheManager:
        async def drain_background(self) -> None:
            events.append("drain")

        async def aclose(self) -> None:
            events.append("close")

    mgr = _TrackingCacheManager()
    configure_cache(mgr)  # type: ignore[arg-type]
    app = FastAPI()
    app.state._cache_manager = mgr
    app.state.sm = SimpleNamespace(
        db=SimpleNamespace(engine=object()), rate_limit_store=None, cache=mgr
    )
    monkeypatch.setattr(_lifespan, "migration_status", AsyncMock(return_value={"is_current": True}))
    monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())
    module = SimpleNamespace(on_startup=AsyncMock(), on_shutdown=AsyncMock())

    async with _lifespan.build_lifespan([module], dispose_database=False)(app):
        assert events == []
    assert events == ["drain", "close"]


async def test_lifespan_shutdown_bounds_blocked_swr_refresh(monkeypatch) -> None:
    monkeypatch.setattr(_lifespan, "_CACHE_DRAIN_TIMEOUT_SECONDS", 0.05)
    mgr = CacheManager.in_memory()
    configure_cache(mgr)
    started = asyncio.Event()
    never = asyncio.Event()
    cancelled = False

    async def blocked() -> str:
        nonlocal cancelled
        started.set()
        try:
            await never.wait()
        except asyncio.CancelledError:
            cancelled = True
            raise
        return "never"

    app = FastAPI()
    app.state._cache_manager = mgr
    app.state.sm = SimpleNamespace(
        db=SimpleNamespace(engine=object()), rate_limit_store=None, cache=mgr
    )
    monkeypatch.setattr(_lifespan, "migration_status", AsyncMock(return_value={"is_current": True}))
    monkeypatch.setattr(_lifespan, "hydrate_settings_from_db", AsyncMock())
    module = SimpleNamespace(on_startup=AsyncMock(), on_shutdown=AsyncMock())

    try:
        async with _lifespan.build_lifespan([module], dispose_database=False)(app):
            await mgr.default().store.put_entry("p:k", '"v1"', ttl=10, stale_ttl=30)
            from datetime import UTC, datetime, timedelta

            mgr.default().store._entries["p:k"] = (
                mgr.default()
                .store._entries["p:k"]
                .__class__(  # type: ignore[attr-defined]
                    raw='"v1"',
                    expires_at=datetime.now(UTC) - timedelta(seconds=1),
                    stale_until=datetime.now(UTC) + timedelta(seconds=20),
                )
            )
            assert await mgr.platform().flexible("k", 10, 30, blocked) == "v1"
            await started.wait()
        assert cancelled is True
    finally:
        configure_cache(None)


async def test_process_bound_invalidation_tracks_later_configure_cache() -> None:
    from simple_module_core.eventing.invalidation import InvalidationBus

    bus = InvalidationBus()
    # Bound during Phase 5 before Phase 6 installs the app's CacheManager.
    configure_cache(CacheManager.in_memory())
    get_cache().platform().bind_invalidation(bus, "late")
    real_mgr = CacheManager.in_memory()
    configure_cache(real_mgr)
    try:
        await real_mgr.platform().put("k", "v", 60)
        await bus.publish("late", "k")
        assert await real_mgr.platform().get("k") is None
    finally:
        configure_cache(None)


@pytest.mark.parametrize(
    "database_url",
    [
        "sqlite+aiosqlite:///:memory:",
        "sqlite+aiosqlite:///file::memory:?cache=shared&uri=true",
    ],
)
async def test_build_cache_manager_database_url_memory_sqlite_roundtrip(database_url: str) -> None:
    from simple_module_hosting.caching.builder import build_cache_manager

    mgr = build_cache_manager(store="database", database_url=database_url)
    try:
        await mgr.default().platform().put("mem", {"ok": True}, ttl=30)
        assert await mgr.default().platform().get("mem") == {"ok": True}
    finally:
        await mgr.aclose()
