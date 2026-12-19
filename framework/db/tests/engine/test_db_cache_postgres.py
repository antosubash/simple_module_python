"""Live PostgreSQL concurrency and delayed-stamp backoff regression tests."""

from __future__ import annotations

import asyncio
from collections import deque

import pytest
from simple_module_core.cache._failover import FailoverCacheStore
from simple_module_core.cache._memory import MemoryCacheStore
from simple_module_core.cache._types import CacheUnavailableError
from simple_module_core.cache.manager import CacheManager
from simple_module_db.engine import _cache_sql as _sql
from simple_module_db.engine.cache import _T, CacheRow, DbCacheStore
from sqlalchemy import delete, text


@pytest.mark.postgres
async def test_postgres_add_entry_concurrent_prune_succeeds(db_state, clock) -> None:
    clock.freeze("2026-06-01T12:00:00+00:00")
    async with db_state.engine.begin() as conn:
        await conn.run_sync(lambda sync: CacheRow.__table__.create(sync, checkfirst=True))
    store = DbCacheStore(db_state.engine, prune_interval=None)
    await store.flush()
    await store.put_entry("race:add", '"expired"', ttl=5)
    clock.advance(seconds=10)

    # Hold an uncommitted DELETE lock and prove add_entry is blocked directly by holder_pid.
    locked = asyncio.Event()
    release = asyncio.Event()
    holder_pid: int | None = None

    async def hold_delete() -> None:
        nonlocal holder_pid
        async with db_state.engine.begin() as conn:
            holder_pid = int((await conn.execute(text("SELECT pg_backend_pid()"))).scalar_one())
            await conn.execute(delete(_T).where(_T.c.key == "race:add"))
            locked.set()
            await release.wait()

    holder = asyncio.create_task(hold_delete())
    add_task: asyncio.Task[bool] | None = None
    try:
        await asyncio.wait_for(locked.wait(), timeout=5.0)
        assert holder_pid is not None
        add_task = asyncio.create_task(store.add_entry("race:add", '"winner"', ttl=60))
        blocked_pid: int | None = None
        for _ in range(200):
            async with db_state.engine.connect() as obs:
                row = (
                    await obs.execute(
                        text(
                            "SELECT pid FROM pg_stat_activity "
                            "WHERE pid <> :hp AND :hp = ANY(pg_blocking_pids(pid))"
                        ),
                        {"hp": holder_pid},
                    )
                ).first()
                if row is not None:
                    blocked_pid = int(row[0])
                    break
            await asyncio.sleep(0)
        assert blocked_pid is not None
    finally:
        release.set()
        await asyncio.wait_for(holder, timeout=5.0)
    assert add_task is not None
    assert await asyncio.wait_for(add_task, timeout=5.0) is True
    assert (await store.get_entry("race:add")).raw == '"winner"'  # type: ignore[union-attr]
    assert await store.add_entry("race:add", '"loser"', ttl=60) is False


@pytest.mark.postgres
async def test_postgres_backoff_cutoff_under_delayed_stamp_quarantines_ambiguous_writes(
    db_state,
) -> None:
    async with db_state.engine.begin() as conn:
        await conn.run_sync(lambda sync: CacheRow.__table__.create(sync, checkfirst=True))
    pg = DbCacheStore(db_state.engine, prune_interval=None)
    await pg.flush()
    mem = MemoryCacheStore()
    now = 100.0
    fo = FailoverCacheStore([pg, mem], backoff=5.0, clock=lambda: now)
    mgr1 = CacheManager({"default": fo})
    mgr2 = CacheManager({"default": pg})

    # Establish last_write, then simulate a delayed write stamp followed by an ambiguous DB write.
    await mgr1.default().platform().put("base", "v0", 60)
    orig_stamp = _sql.db_write_stamp

    async def slow_stamp(conn):
        await conn.execute(text("SELECT pg_sleep(0.15)"))
        return await orig_stamp(conn)

    _sql.db_write_stamp = slow_stamp  # type: ignore[assignment]
    try:
        await mgr1.default().platform().put("delay", "stale", 60)
    finally:
        _sql.db_write_stamp = orig_stamp  # type: ignore[assignment]

    await mgr2.default().platform().put("delay", "ambiguous", 60)

    orig_acq, orig_forget = pg.acquire_write_stamp, pg.forget

    async def down(*_a, **_kw):
        raise CacheUnavailableError("pg down")

    pg.acquire_write_stamp = down  # type: ignore[method-assign]
    pg.forget = down  # type: ignore[method-assign]
    await fo.forget("p:delay")
    assert fo._pending_forgets[0]["p:delay"][1] is True
    pg.acquire_write_stamp = orig_acq  # type: ignore[method-assign]
    pg.forget = orig_forget  # type: ignore[method-assign]

    # Advance DB time slightly and recover: ambiguous write is quarantined while fresh writes work.
    async with db_state.engine.begin() as conn:
        await conn.execute(text("SELECT pg_sleep(0.05)"))
    now += 6.0
    assert await mgr1.default().platform().get("delay") is None
    await mgr2.default().platform().put("delay", "after-recovery", 60)
    assert await mgr1.default().platform().get("delay") == "after-recovery"


@pytest.mark.postgres
async def test_postgres_many_entries_handles_over_32767_keys(db_state) -> None:
    async with db_state.engine.begin() as conn:
        await conn.run_sync(lambda sync: CacheRow.__table__.create(sync, checkfirst=True))
    pg = DbCacheStore(db_state.engine, prune_interval=None)
    await pg.put_entry("p:present", '"ok"', ttl=60)
    keys = deque(["p:present"] + [f"p:miss:{i}" for i in range(33_000)])
    res = await pg.many_entries(keys)
    assert list(res) == ["p:present"] and res["p:present"].raw == '"ok"'
