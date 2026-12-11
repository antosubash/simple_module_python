"""GH #1407: SQLite file DBs use BEGIN IMMEDIATE so read->write waits on busy_timeout."""

from __future__ import annotations

import asyncio
from sqlite3 import SQLITE_BUSY_SNAPSHOT

import pytest
from simple_module_db.engine.session import init_db
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.pool import NullPool


async def _create_items_table(state) -> None:
    async with state.engine.begin() as conn:
        await conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT NOT NULL)"))
        await conn.execute(text("INSERT INTO items VALUES (1, 'initial')"))


async def test_read_then_write_waits_for_concurrent_writer_instead_of_busy_snapshot(tmp_path):
    """Two concurrent sessions doing read->write and insert->commit both succeed."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'race.db'}"
    state = init_db(url, sqlite_busy_timeout_ms=5000)
    try:
        await _create_items_table(state)

        a_started_read = asyncio.Event()
        b_waiting = asyncio.Event()

        @event.listens_for(state.engine.sync_engine, "before_cursor_execute")
        def _note_second_begin(conn, cursor, statement, parameters, context, executemany):
            if a_started_read.is_set() and statement.strip().upper() == "BEGIN IMMEDIATE":
                b_waiting.set()

        async def session_a() -> None:
            async with state.session_factory() as db:
                val = (await db.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
                assert val == "initial"
                a_started_read.set()
                await asyncio.wait_for(b_waiting.wait(), 5)
                await db.execute(text("UPDATE items SET val = 'from-a' WHERE id = 1"))
                await db.commit()

        async def session_b() -> None:
            await asyncio.wait_for(a_started_read.wait(), 5)
            async with state.session_factory() as db:
                await db.execute(text("INSERT INTO items VALUES (2, 'from-b')"))
                await db.commit()

        await asyncio.gather(session_a(), session_b())

        async with state.session_factory() as check:
            rows = (await check.execute(text("SELECT id, val FROM items ORDER BY id"))).all()
            assert rows == [(1, "from-a"), (2, "from-b")]
    finally:
        await state.engine.dispose()


async def test_read_then_write_after_in_flight_writer_waits_and_sees_committed_row(tmp_path):
    """Session A starts read->write while Session B holds a write; A waits and succeeds."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'wait.db'}"
    state = init_db(url, sqlite_busy_timeout_ms=5000)
    try:
        await _create_items_table(state)

        b_wrote = asyncio.Event()
        a_waiting = asyncio.Event()

        @event.listens_for(state.engine.sync_engine, "before_cursor_execute")
        def _note_contender(conn, cursor, statement, parameters, context, executemany):
            if b_wrote.is_set() and statement.strip().upper() == "BEGIN IMMEDIATE":
                a_waiting.set()

        async def session_b() -> None:
            async with state.session_factory() as db:
                await db.execute(text("INSERT INTO items VALUES (2, 'from-b')"))
                b_wrote.set()
                await asyncio.wait_for(a_waiting.wait(), 5)
                await db.commit()

        async def session_a() -> None:
            await asyncio.wait_for(b_wrote.wait(), 5)
            async with state.session_factory() as db:
                count = (await db.execute(text("SELECT count(*) FROM items"))).scalar_one()
                assert count == 2
                await db.execute(text("UPDATE items SET val = 'updated' WHERE id = 1"))
                await db.commit()

        await asyncio.gather(session_b(), session_a())

        async with state.session_factory() as check:
            rows = (await check.execute(text("SELECT id, val FROM items ORDER BY id"))).all()
            assert rows == [(1, "updated"), (2, "from-b")]
    finally:
        await state.engine.dispose()


async def test_opt_out_preserves_deferred_transactions_and_busy_snapshot(tmp_path):
    """Disabling ``sqlite_begin_immediate`` reproduces the deferred snapshot upgrade failure."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'deferred.db'}"
    state = init_db(url, sqlite_busy_timeout_ms=5000, sqlite_begin_immediate=False)
    try:
        await _create_items_table(state)

        async with state.session_factory() as session_a, state.session_factory() as session_b:
            # Explicit deferred BEGIN + SELECT pins session_a to the pre-write WAL snapshot.
            await session_a.execute(text("BEGIN"))
            val = (await session_a.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
            assert val == "initial"

            await session_b.execute(text("INSERT INTO items VALUES (2, 'from-b')"))
            await session_b.commit()

            with pytest.raises(OperationalError, match="locked") as exc_info:
                await session_a.execute(text("UPDATE items SET val = 'from-a' WHERE id = 1"))
            assert getattr(exc_info.value.orig, "sqlite_errorcode", None) == SQLITE_BUSY_SNAPSHOT
            await session_a.rollback()
    finally:
        await state.engine.dispose()


@pytest.mark.parametrize("begin_immediate", [True, False])
async def test_savepoints_work_under_begin_immediate_and_opt_out(tmp_path, begin_immediate):
    """Outermost and nested savepoints roll back cleanly with BEGIN IMMEDIATE on or off."""
    url = f"sqlite+aiosqlite:///{tmp_path / f'sp_{begin_immediate}.db'}"
    state = init_db(url, sqlite_begin_immediate=begin_immediate)
    try:
        await _create_items_table(state)

        async with state.session_factory() as db:
            async with db.begin_nested():
                await db.execute(text("INSERT INTO items VALUES (10, 'rolled-back')"))
            await db.rollback()

        async with state.session_factory() as db:
            await db.execute(text("INSERT INTO items VALUES (11, 'kept')"))
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    await db.execute(text("INSERT INTO items VALUES (12, 'inner')"))
                    await db.execute(text("INSERT INTO items VALUES (11, 'dup')"))
            await db.commit()

        async with state.session_factory() as check:
            rows = (await check.execute(text("SELECT id, val FROM items ORDER BY id"))).all()
            assert rows == [(1, "initial"), (11, "kept")]
    finally:
        await state.engine.dispose()


@pytest.mark.parametrize("level", ["AUTOCOMMIT", "autocommit"])
async def test_autocommit_read_session_does_not_block_on_begin_immediate(tmp_path, level):
    """AUTOCOMMIT skips BEGIN IMMEDIATE in any case; pooled reuse still begins immediately."""
    url = f"sqlite+aiosqlite:///{tmp_path / f'autocommit_{level}.db'}"
    state = init_db(url, sqlite_busy_timeout_ms=200)
    try:
        await _create_items_table(state)

        async with state.session_factory() as writer:
            assert (await writer.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
            async with state.session_factory() as reader:
                await reader.connection(execution_options={"isolation_level": level})
                val = (
                    await reader.execute(text("SELECT val FROM items WHERE id = 1"))
                ).scalar_one()
                assert val == "initial"
            await writer.rollback()

        begins: list[str] = []

        @event.listens_for(state.engine.sync_engine, "before_cursor_execute")
        def _record_begin(conn, cursor, statement, parameters, context, executemany):
            if statement.strip().upper().startswith("BEGIN"):
                begins.append(statement.strip().upper())

        async with state.session_factory() as reused:
            await reused.execute(text("INSERT INTO items VALUES (99, 'rolled-back')"))
            await reused.rollback()

        assert "BEGIN IMMEDIATE" in begins
        async with state.session_factory() as check:
            rows = (await check.execute(text("SELECT id FROM items ORDER BY id"))).scalars().all()
            assert rows == [1]
    finally:
        await state.engine.dispose()


@pytest.mark.parametrize(
    "query", ["mode=ro&uri=true", "mode=ro&uri=t", "immutable=1&uri=true", "immutable=2&uri=true"]
)
async def test_readonly_uri_skips_begin_immediate_and_serves_selects(tmp_path, query):
    """Read-only / immutable SQLite URIs skip BEGIN IMMEDIATE and PRAGMA journal_mode=WAL."""
    db_file = tmp_path / "readonly.db"
    writer_state = init_db(f"sqlite+aiosqlite:///{db_file}")
    try:
        await _create_items_table(writer_state)
    finally:
        await writer_state.engine.dispose()

    ro_state = init_db(f"sqlite+aiosqlite:///file:{db_file}?{query}")
    try:
        async with ro_state.session_factory() as db:
            val = (await db.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
            assert val == "initial"
    finally:
        await ro_state.engine.dispose()


@pytest.mark.parametrize(
    "url_kind",
    ["mode=ro", "URI=true&mode=ro", "mode=memory", "file_upper_mode"],
)
async def test_non_uri_query_flags_keep_wal_and_begin_immediate(tmp_path, url_kind):
    """Unrecognized / non-URI query flags keep WAL and BEGIN IMMEDIATE."""
    db_file = tmp_path / f"plain_{url_kind.replace('=', '_').replace('&', '_')}.db"
    if url_kind == "file_upper_mode":
        url = f"sqlite+aiosqlite:///file:{db_file}?uri=true&MODE=ro"
    else:
        url = f"sqlite+aiosqlite:///{db_file}?{url_kind}"
    state = init_db(url)
    try:
        begins: list[str] = []

        @event.listens_for(state.engine.sync_engine, "before_cursor_execute")
        def _record_begin(conn, cursor, statement, parameters, context, executemany):
            if statement.strip().upper().startswith("BEGIN"):
                begins.append(statement.strip().upper())

        async with state.session_factory() as db:
            mode = (await db.execute(text("PRAGMA journal_mode"))).scalar_one()
            assert str(mode).lower() == "wal"
        assert "BEGIN IMMEDIATE" in begins
    finally:
        await state.engine.dispose()


@pytest.mark.parametrize(
    "uri_kind",
    ["shared_file", "shared_memory"],
)
async def test_shared_cache_and_memory_uris_skip_begin_immediate(tmp_path, uri_kind):
    """Shared-cache file and named shared-memory URIs allow overlapping reads even with NullPool."""
    if uri_kind == "shared_file":
        url = f"sqlite+aiosqlite:///file:{tmp_path / 'shared.db'}?cache=shared&uri=true"
    else:
        url = f"sqlite+aiosqlite:///file:mem_{tmp_path.name}?mode=memory&cache=shared&uri=true"

    state = init_db(url, poolclass=NullPool, sqlite_busy_timeout_ms=200)
    try:
        # Hold an anchor connection so shared-memory DBs persist across NullPool checkouts.
        async with state.engine.connect() as anchor:
            await anchor.execute(
                text("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT NOT NULL)")
            )
            await anchor.execute(text("INSERT INTO items VALUES (1, 'initial')"))
            await anchor.commit()

            async with state.session_factory() as first, state.session_factory() as second:
                v1 = (await first.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
                v2 = (await second.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
                assert v1 == v2 == "initial"
    finally:
        await state.engine.dispose()


async def test_memory_database_skips_begin_immediate():
    """In-memory SQLite shares one StaticPool connection so overlapping reads must not collide."""
    state = init_db("sqlite+aiosqlite:///:memory:")
    try:
        await _create_items_table(state)

        async with state.session_factory() as first, state.session_factory() as second:
            v1 = (await first.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
            v2 = (await second.execute(text("SELECT val FROM items WHERE id = 1"))).scalar_one()
            assert v1 == v2 == "initial"
    finally:
        await state.engine.dispose()
