"""Exercise the real PostgreSQL pool, including repeated use of a request session."""

import asyncio
from contextlib import AsyncExitStack

import pytest
from simple_module_core.eventing.invalidation import InvalidationBus
from simple_module_core.eventing.invalidation_refresh import InvalidationRefresh
from simple_module_db import PageParams, committed_read_session, finalize_session, init_db, paginate
from simple_module_db.engine.transaction import rollback_session
from sqlalchemy import literal, select, text
from sqlalchemy.exc import TimeoutError as PoolTimeout

pytestmark = pytest.mark.postgres


async def test_default_web_pool_discards_overflow_after_burst(settings):
    db = init_db(settings.database_url, pool_timeout=0.1)
    pool = db.engine.pool
    try:
        async with AsyncExitStack() as stack:
            for _ in range(10):
                await stack.enter_async_context(db.engine.connect())
            assert pool.checkedout() == 10
            with pytest.raises(PoolTimeout):
                async with db.engine.connect():
                    pytest.fail("default web pool exceeded ten connections")
        assert pool.checkedout() == 0
        assert pool.checkedin() == 4
    finally:
        await db.engine.dispose()


@pytest.fixture
async def state(settings):
    db = init_db(settings.database_url, pool_size=1, max_overflow=0, pool_timeout=1)
    try:
        yield db
    finally:
        await db.engine.dispose()


async def test_committed_read_waits_for_sql(state):
    pool = state.engine.pool
    async with committed_read_session(state) as db:
        assert pool.checkedout() == 0
        assert (await db.scalar(text("select 1"))) == 1
        assert pool.checkedout() == 1
        assert (await db.connection()).sync_connection.get_execution_options()[
            "isolation_level"
        ] == "AUTOCOMMIT"
    assert pool.checkedout() == 0


@pytest.mark.parametrize("finish", [finalize_session, rollback_session])
async def test_second_read_is_released_before_session_exit(state, finish):
    async with state.session_factory() as db:
        for _ in range(2):
            await db.execute(text("select 1"))
            assert state.engine.pool.checkedout() == 1
            await finish(db)
            assert state.engine.pool.checkedout() == 0


async def test_page_releases_own_read_but_keeps_transaction(state):
    stmt = select(literal(1)).order_by(literal(1))
    async with state.session_factory() as db:
        assert (await paginate(db, stmt, PageParams(), release_read=True)).items == [1]
        assert state.engine.pool.checkedout() == 0
        async with db.begin():
            await paginate(db, stmt, PageParams(), release_read=True)
            assert state.engine.pool.checkedout() == 1
    assert state.engine.pool.checkedout() == 0


async def test_cancelled_committed_reader_returns_checkout(state):
    ready = asyncio.Event()

    async def read():
        async with committed_read_session(state) as db:
            await db.execute(text("select 1"))
            ready.set()
            await asyncio.Future()

    async with asyncio.TaskGroup() as group:
        task = group.create_task(read())
        await asyncio.wait_for(ready.wait(), timeout=5)
        assert state.engine.pool.checkedout() == 1
        task.cancel()
    assert task.cancelled()
    assert state.engine.pool.checkedout() == 0


@pytest.mark.parametrize("fail", [False, True])
async def test_mutations_hold_one_checkout_until_settled(state, fail):
    from simple_module_db import mark_written, postgres_read

    pool = state.engine.pool
    async with state.engine.begin() as conn:
        await conn.execute(text("create temporary table lease_test (n integer)"))
    callbacks = []
    async with state.session_factory() as db:
        db.on_commit(lambda: callbacks.append(pool.checkedout()))
        await db.execute(text("insert into lease_test values (1), (2)"))
        mark_written(db)
        async with postgres_read(db):
            assert await db.scalar(text("select count(*) from lease_test")) == 2
        async with db.begin_nested():
            await db.execute(text("update lease_test set n = 3 where n = 2"))
        await db.execute(text("delete from lease_test where n = 1"))
        assert pool.checkedout() == 1
        if fail:
            await rollback_session(db)
        else:
            await finalize_session(db)
        assert pool.checkedout() == 0
        assert callbacks == ([] if fail else [0])
        assert await db.scalar(text("select sum(n) from lease_test")) == (None if fail else 3)
    assert pool.checkedout() == 0


async def test_periodic_refresh_does_not_keep_last_backend_alive(state, monkeypatch):
    monkeypatch.setattr("simple_module_core.eventing.invalidation_refresh.REFRESH_SECONDS", 0.001)
    pid = text("select pg_backend_pid()")
    refreshed = asyncio.Event()
    seen = []

    async def reload(key):
        async with state.engine.connect() as conn:
            seen.append(await conn.scalar(pid))
        refreshed.set()

    refresh = InvalidationRefresh(InvalidationBus(), "test.snapshot", reload)
    await refresh.refresh()
    refreshed.clear()
    refresh.start()
    try:
        await asyncio.wait_for(refreshed.wait(), timeout=3)
    finally:
        await refresh.stop()
    assert seen[0] == seen[1]  # Regular refresh left its connection available for reuse.
    async with state.engine.connect() as conn:
        assert await conn.scalar(pid) != seen[-1]


async def test_first_core_write_inside_read_scope_survives_until_finalization(state):
    from simple_module_db import postgres_read
    from simple_module_db.models.listeners import attach_session_listeners
    from sqlalchemy import Integer, column, insert, table

    attach_session_listeners(state.sync_session_class)
    async with state.engine.begin() as conn:
        await conn.execute(text("create temporary table first_write (n integer)"))
    rows = table("first_write", column("n", Integer))
    async with state.session_factory() as db:
        async with postgres_read(db):
            await db.execute(insert(rows).values(n=1))
        assert db.in_transaction()
        await db.commit()
        async with postgres_read(db):
            assert await db.scalar(select(rows.c.n)) == 1
        assert not db.in_transaction()
        await finalize_session(db)
    async with state.session_factory() as db:
        assert await db.scalar(select(rows.c.n)) == 1
