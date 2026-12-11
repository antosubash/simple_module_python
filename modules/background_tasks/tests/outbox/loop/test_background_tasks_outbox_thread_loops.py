"""Concurrent task bodies in one process do not share one outbox loop (GH #459).

Regression test for the delivery verification's N3: under Celery's
``threads`` pool every thread ran its delivery on the process's single loop,
so one handler blocking that loop stalled every other delivery — and their
timeouts could not fire, so they outlived their leases.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from background_tasks.core import sync_db
from background_tasks.outbox import loop as outbox_loop
from background_tasks.outbox import worker as outbox_worker
from background_tasks.outbox.loop import run_on_worker_loop, stop_worker_loop
from sqlalchemy import text


def _in_threads(n: int, body) -> tuple[float, list]:
    results: list = []
    lock = threading.Lock()

    def run() -> None:
        value = body()
        with lock:
            results.append(value)

    threads = [threading.Thread(target=run) for _ in range(n)]
    start = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return time.monotonic() - start, results


def test_threads_get_their_own_loops_and_do_not_serialise():
    stop_worker_loop()

    async def blocking() -> int:
        time.sleep(0.5)  # intentional-sleep: a handler doing blocking I/O on the loop
        return id(asyncio.get_running_loop())

    try:
        elapsed, loops = _in_threads(4, lambda: run_on_worker_loop(blocking))
    finally:
        stop_worker_loop()

    assert len(loops) == 4
    assert len(set(loops)) == 4
    assert elapsed < 1.5, f"deliveries were serialised on one loop ({elapsed:.2f} s)"


def test_a_thread_reuses_its_loop():
    stop_worker_loop()

    async def loop_id() -> int:
        return id(asyncio.get_running_loop())

    try:
        assert run_on_worker_loop(loop_id) == run_on_worker_loop(loop_id)
    finally:
        stop_worker_loop()


def test_each_thread_gets_its_own_engine(sync_sqlite):
    outbox_worker.reset_worker_state()
    try:
        _, factories = _in_threads(3, outbox_worker.worker_session_factory)
        assert len({id(f) for f in factories}) == 3
        # Within a thread the factory is reused.
        assert outbox_worker.worker_session_factory() is outbox_worker.worker_session_factory()
        assert sync_db.async_database_url()
    finally:
        outbox_worker.reset_worker_state()


def test_outbox_engine_keeps_its_own_small_pool(sync_sqlite, monkeypatch):
    seen: dict = {}
    real = outbox_worker.init_db

    def spy(url, **kw):
        seen.update(kw)
        return real(url, **kw)

    monkeypatch.setattr(outbox_worker, "init_db", spy)
    monkeypatch.setattr(sync_db, "database_options", lambda: {"pool_size": 9, "max_overflow": 9})
    outbox_worker.reset_worker_state()
    try:
        outbox_worker.worker_session_factory()
    finally:
        outbox_worker.reset_worker_state()
    assert (seen["pool_size"], seen["max_overflow"]) == (1, 2)


def test_worker_session_factory_inside_run_on_worker_loop_reuses_loop_and_engine(
    sync_sqlite, outbox_loop_threads
):
    outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []

    async def get_factory():
        factory = outbox_worker.worker_session_factory()
        async with factory() as db:
            value = (await db.execute(text("SELECT 1"))).scalar_one()
        return value, factory

    try:
        value, inside_factory = run_on_worker_loop(get_factory)
        assert value == 1
        assert len(outbox_loop_threads()) == 1
        outside_factory = outbox_worker.worker_session_factory()
        assert inside_factory is outside_factory
        assert len(outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []


def test_run_with_worker_session_reuses_loop_and_returns_result(sync_sqlite, outbox_loop_threads):
    outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []

    async def job(factory):
        async with factory() as db:
            value = (await db.execute(text("SELECT 1 + 1"))).scalar_one()
        return value, factory

    try:
        value, used_factory = outbox_worker.run_with_worker_session(job)
        assert value == 2
        assert used_factory is outbox_worker.worker_session_factory()
        assert len(outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []


def test_nested_run_on_worker_loop_raises_without_spawning_second_thread(outbox_loop_threads):
    stop_worker_loop()
    assert outbox_loop_threads() == []

    async def nested() -> None:
        run_on_worker_loop(lambda: asyncio.sleep(0))

    try:
        with pytest.raises(RuntimeError, match="outbox loop itself"):
            run_on_worker_loop(nested)
        assert len(outbox_loop_threads()) == 1
    finally:
        stop_worker_loop()
    assert outbox_loop_threads() == []


def test_stop_worker_loop_stops_all_runners_when_finalizer_raises_synchronously(
    outbox_loop_threads,
):
    stop_worker_loop()
    assert outbox_loop_threads() == []

    def populate_cache() -> None:
        outbox_loop.worker_loop_cache()["marker"] = True

    def bad_finalizer(_cache):
        raise RuntimeError("boom before coroutine creation")

    try:
        _in_threads(2, populate_cache)
        assert len(outbox_loop_threads()) == 2
        stop_worker_loop(bad_finalizer)
        assert outbox_loop_threads() == []
    finally:
        stop_worker_loop()


def test_stop_worker_loop_drains_cancellation_cleanup_on_timeout(monkeypatch, outbox_loop_threads):
    stop_worker_loop()
    assert outbox_loop_threads() == []
    cleaned = threading.Event()
    monkeypatch.setattr(outbox_loop, "_FINALIZE_TIMEOUT_SECONDS", 0.05)

    async def hanging_finalize(_cache):
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned.set()

    try:
        outbox_loop.worker_loop_cache()["marker"] = True
        assert len(outbox_loop_threads()) == 1
        stop_worker_loop(hanging_finalize)
        assert cleaned.is_set()
        assert outbox_loop_threads() == []
    finally:
        stop_worker_loop()
