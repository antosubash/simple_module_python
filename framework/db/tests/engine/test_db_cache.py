"""Tests for ``DbCacheStore`` backed by the ``sm_cache`` table."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from simple_module_core.cache._types import CacheDecodeError, CacheUnavailableError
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
    assert await store.flush(prefix="pg:") == 2
