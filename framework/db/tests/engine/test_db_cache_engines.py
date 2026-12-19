"""Tests for ``StaticPool`` engine cloning and SQLite memory/file URL classification."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from simple_module_db.engine._cache_sql import _is_in_memory_sqlite, resolve_cache_engine
from simple_module_db.engine.cache import CacheRow, DbCacheStore
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool


async def test_static_pool_clone_preserves_connect_args_and_begin_listeners(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "static_clone.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file}",
        poolclass=StaticPool,
        connect_args={"timeout": 3.456},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_conn, _record) -> None:
        dbapi_conn.isolation_level = None
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    @event.listens_for(engine.sync_engine, "begin")
    def _on_begin(conn) -> None:
        if conn.get_execution_options().get("isolation_level") == "AUTOCOMMIT":
            return
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: CacheRow.__table__.create(sync))

    store = DbCacheStore(engine, prune_interval=None)
    try:
        # 1. Verify connect_args timeout was preserved independently of listener behavior.
        creator_cells = store._engine.sync_engine.pool._creator.__closure__ or ()  # type: ignore[attr-defined]
        assert any(
            isinstance(cell.cell_contents, dict) and cell.cell_contents.get("timeout") == 3.456
            for cell in creator_cells
        )

        # 2. Clone rollback under isolation_level=None + begin listener must truly roll back.
        with pytest.raises(RuntimeError, match="abort-clone"):
            async with store._engine.begin() as c:
                await c.execute(
                    text(
                        "INSERT INTO sm_cache (key, value, expires_at) "
                        "VALUES ('rolled:back', '\"x\"', '2099-01-01 00:00:00+00:00')"
                    )
                )
                raise RuntimeError("abort-clone")
        assert await store.get_entry("rolled:back") is None

        # 3. Caller read transaction stays isolated from cache commits, and caller writes roll back.
        with pytest.raises(RuntimeError, match="abort-caller"):
            async with engine.begin() as caller:
                await caller.execute(
                    text(
                        "INSERT INTO sm_cache (key, value, expires_at) "
                        "VALUES ('caller:row', '\"x\"', '2099-01-01 00:00:00+00:00')"
                    )
                )
                assert await store.get_entry("caller:row") is None
                raise RuntimeError("abort-caller")
        assert await store.get_entry("caller:row") is None
        await store.put_entry("cache:row", '"kept"', ttl=30)
        async with engine.connect() as caller_read:
            assert (
                await caller_read.execute(
                    text("SELECT value FROM sm_cache WHERE key = 'cache:row'")
                )
            ).scalar_one() == '"kept"'

        totals = await asyncio.gather(
            *(store.increment_or_add("ctr", 1, ttl=60) for _ in range(10))
        )
        assert sorted(totals) == list(range(1, 11))
    finally:
        await store.aclose()
        await engine.dispose()


@pytest.mark.parametrize(
    ("url_suffix", "expected_mem"),
    [
        ("sqlite+aiosqlite:///:memory:", True),
        ("sqlite+aiosqlite:///file::memory:?cache=shared&uri=true", True),
        ("sqlite+aiosqlite:///file:named_mem?mode=memory&cache=shared&uri=true", True),
        ("file:plain.db", False),
        ("file:not_uri.db?mode=memory", False),
    ],
)
async def test_static_pool_sqlite_url_classification_and_sharing(
    tmp_path: Path, url_suffix: str, expected_mem: bool
) -> None:
    if url_suffix.startswith("file:") and not expected_mem:
        name = url_suffix.removeprefix("file:")
        db_url = f"sqlite+aiosqlite:///{tmp_path / name}"
    else:
        db_url = url_suffix

    engine = create_async_engine(db_url, poolclass=StaticPool)
    assert _is_in_memory_sqlite(engine) is expected_mem

    if not expected_mem:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: CacheRow.__table__.create(sync))

    s1 = DbCacheStore(engine, prune_interval=None)
    s2 = DbCacheStore(engine, prune_interval=None)
    try:
        _, _, iso = resolve_cache_engine(engine, owns_engine=False)
        assert iso is expected_mem

        # Schema stays alive across separate operations even for memory URIs.
        await s1.put_entry("k1", '"v1"', ttl=60)
        assert (await s1.get_entry("k1")).raw == '"v1"'  # type: ignore[union-attr]

        if not expected_mem:
            assert (await s2.get_entry("k1")).raw == '"v1"'  # type: ignore[union-attr]
    finally:
        await s1.aclose()
        await s2.aclose()
        await engine.dispose()
