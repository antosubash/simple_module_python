"""Tests for ``DbCacheStore`` backed by the ``sm_cache`` table."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from simple_module_core.cache._types import (
    MAX_SAFE_COUNTER,
    CacheDecodeError,
    CacheUnavailableError,
)
from simple_module_core.cache.repository import CacheRepository
from simple_module_db.engine.cache import CacheRow, DbCacheStore
from simple_module_db.engine.session import init_db
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, ProgrammingError


async def _make_sqlite_engine(tmp_path, name: str = "cache.db", *, begin_immediate: bool = True):
    db = init_db(f"sqlite+aiosqlite:///{tmp_path / name}", sqlite_begin_immediate=begin_immediate)
    async with db.engine.begin() as conn:
        await conn.run_sync(lambda sync: CacheRow.__table__.create(sync))
    return db.engine


async def test_db_cache_crud_swr_counters_and_like_escape(tmp_path, clock) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    engine = await _make_sqlite_engine(tmp_path)
    store = DbCacheStore(engine, prune_interval=None)
    try:
        await store.put_entry("t:1:k", '"v1"', ttl=10, stale_ttl=30)
        assert await store.add_entry("t:1:k", '"v2"', ttl=10) is False
        entry = await store.get_entry("t:1:k")
        assert entry is not None and entry.raw == '"v1"' and entry.is_fresh(clock.now)

        assert await store.touch("t:1:k", 20) is True
        clock.advance(seconds=21)
        stale = await store.get_entry("t:1:k")
        assert stale is not None and stale.is_stale(clock.now)
        assert await store.add_entry("t:1:k", '"replaced"', ttl=10) is True
        pulled = await store.pull_entry("t:1:k")
        assert pulled is not None and pulled.raw == '"replaced"'
        assert await store.get_entry("t:1:k") is None

        assert await store.increment("cnt") is None
        assert await store.increment_or_add("cnt", 3, ttl=20) == 3
        assert await store.increment("cnt", 4) == 7
        await store.put_entry("str", '"oops"', ttl=20)
        with pytest.raises(CacheDecodeError):
            await store.increment("str")

        await store.put_many_entries({"p%a:1": "1", "pxa:1": "2"}, ttl=20)
        assert await store.flush(prefix="p%a:") == 1
        assert await store.get_entry("pxa:1") is not None
        assert await store.forget("pxa:1") is True
        assert await store.forget("pxa:1") is False

        await store.put_entry("exp", "1", ttl=5)
        clock.advance(seconds=30)
        assert await store.prune() >= 1
    finally:
        await engine.dispose()


async def test_db_cache_opportunistic_prune_and_independent_tx(tmp_path, clock) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    # Disable BEGIN IMMEDIATE on the outer caller connection so SQLite WAL lets
    # DbCacheStore commit its independent write transaction while a reader rolls back.
    engine = await _make_sqlite_engine(tmp_path, "tx.db", begin_immediate=False)
    store = DbCacheStore(engine, prune_interval=0.0)
    try:
        # Independent transaction survives caller rollback.
        with pytest.raises(RuntimeError, match="rollback"):
            async with engine.begin() as conn:
                await conn.execute(text("SELECT 1"))
                await store.put_entry("survive", '"yes"', ttl=10)
                raise RuntimeError("rollback")
        assert (await store.get_entry("survive")) is not None

        clock.advance(seconds=15)
        await store.put_entry("fresh", '"ok"', ttl=10)
        assert await store.get_entry("survive") is None
    finally:
        await engine.dispose()


async def test_db_cache_propagates_missing_table_and_maps_unavailable(tmp_path) -> None:
    db = init_db(f"sqlite+aiosqlite:///{tmp_path / 'empty.db'}")
    store = DbCacheStore(db.engine)
    try:
        with pytest.raises((OperationalError, ProgrammingError)):
            await store.get_entry("k")
    finally:
        await db.engine.dispose()

    class _DownEngine:
        dialect = SimpleNamespace(name="sqlite")

        def connect(self):
            raise ConnectionError("network down")

        def begin(self):
            raise ConnectionError("network down")

    down = DbCacheStore(_DownEngine())  # type: ignore[arg-type]
    with pytest.raises(CacheUnavailableError):
        await down.get_entry("k")


async def test_db_cache_owns_engine_disposes_on_aclose(tmp_path) -> None:
    engine = await _make_sqlite_engine(tmp_path, "owned.db")
    store = DbCacheStore(engine, owns_engine=True)
    await store.put_entry("k", "1", ttl=10)
    await store.aclose()


@pytest.mark.postgres
async def test_db_cache_postgres_roundtrip(engine, clock) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    async with engine.begin() as conn:
        await conn.run_sync(CacheRow.metadata.create_all)
    store = DbCacheStore(engine, prune_interval=None)
    await store.put_entry("pg:k", '"hello"', ttl=10, stale_ttl=30)
    assert await store.add_entry("pg:k", '"nope"', ttl=10) is False
    assert await store.touch("pg:k", 20) is True
    assert await store.increment_or_add("pg:c", 1, ttl=20) == 1
    assert await store.increment("pg:c", 2) == 3

    async def _bump() -> int:
        return await store.increment_or_add("pg:concurrent", 1, ttl=20)

    vals = await asyncio.gather(*(_bump() for _ in range(5)))
    assert sorted(vals) == [1, 2, 3, 4, 5]
    assert await store.flush(prefix="pg:") == 3


async def test_db_cache_sqlite_case_flush_static_pool_autocommit_and_skewed_clock(tmp_path) -> None:
    # 1. Case-sensitive prefix flush + non-blocking AUTOCOMMIT reads under BEGIN IMMEDIATE.
    engine = await _make_sqlite_engine(tmp_path, "iso.db", begin_immediate=True)
    store = DbCacheStore(engine, prune_interval=None)
    try:
        await store.put_entry("t:acme:k", '"low"', ttl=30)
        await store.put_entry("t:Acme:k", '"cap"', ttl=30)
        assert await store.flush(prefix="t:acme:") == 1
        assert await store.get_entry("t:Acme:k") is not None

        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
            # Read uses AUTOCOMMIT and must not block on the outer BEGIN IMMEDIATE write lock.
            assert (await asyncio.wait_for(store.get_entry("t:Acme:k"), timeout=1.0)) is not None

        with pytest.raises(OverflowError):
            await store.increment_or_add("overflow", MAX_SAFE_COUNTER + 1, ttl=10)
        await store.put_entry("too-big", str(MAX_SAFE_COUNTER + 1), ttl=30)
        with pytest.raises(OverflowError):
            await store.increment("too-big", -1)
    finally:
        await engine.dispose()

    # File-backed StaticPool preserves connect listeners/creator while staying
    # isolated from active caller transactions on the original StaticPool engine.
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import StaticPool

    sp_engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'sp.db'}", poolclass=StaticPool
    )

    @event.listens_for(sp_engine.sync_engine, "connect")
    def _set_busy(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA busy_timeout = 2345")
        cur.close()

    async with sp_engine.begin() as conn:
        await conn.run_sync(lambda sync: CacheRow.__table__.create(sync))
    s1, s2 = (
        DbCacheStore(sp_engine, prune_interval=None),
        DbCacheStore(sp_engine, prune_interval=None),
    )
    try:
        async with s1._engine.connect() as clone_conn:
            assert (await clone_conn.execute(text("PRAGMA busy_timeout"))).scalar_one() == 2345
        with pytest.raises(RuntimeError, match="abort-sp"):
            async with sp_engine.begin() as caller:
                await caller.execute(
                    text(
                        "INSERT INTO sm_cache (key, value, expires_at) "
                        "VALUES ('sp:caller', '\"x\"', '2099-01-01 00:00:00+00:00')"
                    )
                )
                assert await s1.get_entry("missing") is None
                raise RuntimeError("abort-sp")
        await s1.put_entry("shared", '"ok"', ttl=30)
        assert (await s2.get_entry("shared")) is not None
        assert await s2.get_entry("sp:caller") is None
    finally:
        await s1.aclose()
        await s2.aclose()
        await sp_engine.dispose()

    # 2. StaticPool (:memory:) cache ops never commit or roll back an outer caller transaction.
    mem_db = init_db("sqlite+aiosqlite:///:memory:")
    async with mem_db.engine.begin() as conn:
        await conn.run_sync(lambda sync: CacheRow.__table__.create(sync))
    mem_store = DbCacheStore(mem_db.engine, prune_interval=None)
    try:
        with pytest.raises(RuntimeError, match="abort"):
            async with mem_db.engine.begin() as caller:
                await caller.execute(
                    text(
                        "INSERT INTO sm_cache (key, value, expires_at) "
                        "VALUES ('caller:row', '\"x\"', '2099-01-01 00:00:00+00:00')"
                    )
                )
                assert await mem_store.get_entry("missing") is None
                await mem_store.put_entry("cache:row", '"y"', ttl=30)
                still_there = (
                    await caller.execute(text("SELECT key FROM sm_cache WHERE key = 'caller:row'"))
                ).first()
                assert still_there is not None
                raise RuntimeError("abort")
        async with mem_db.engine.connect() as verify:
            gone = (
                await verify.execute(text("SELECT key FROM sm_cache WHERE key = 'caller:row'"))
            ).first()
            assert gone is None
        assert await mem_store.get_entry("cache:row") is not None
    finally:
        await mem_store.aclose()
        await mem_db.engine.dispose()

    # 3. Skewed backend clock: observed_at keeps entries fresh even when DB clock lags host.
    skewed_engine = await _make_sqlite_engine(tmp_path, "skew.db")
    skewed_clock = lambda: datetime.now(UTC) - timedelta(hours=2)  # noqa: E731
    skewed_store = DbCacheStore(skewed_engine, clock=skewed_clock, prune_interval=None)
    try:
        repo = CacheRepository(skewed_store)
        await repo.put("skew", "ok", ttl=30)
        assert await repo.get("skew") == "ok"
    finally:
        await skewed_engine.dispose()
