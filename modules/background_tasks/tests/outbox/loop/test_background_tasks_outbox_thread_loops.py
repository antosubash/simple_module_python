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
from background_tasks.outbox import worker as outbox_worker
from background_tasks.outbox.loop import run_on_worker_loop, stop_worker_loop
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


def _outbox_loop_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "outbox-loop" and t.is_alive()]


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


def test_worker_session_factory_inside_run_on_worker_loop_reuses_loop_and_engine(sync_sqlite):
    outbox_worker.reset_worker_state()
    assert _outbox_loop_threads() == []

    async def get_factory():
        factory = outbox_worker.worker_session_factory()
        async with factory() as db:
            value = (await db.execute(text("SELECT 1"))).scalar_one()
        return value, factory

    try:
        value, inside_factory = run_on_worker_loop(get_factory)
        assert value == 1
        assert len(_outbox_loop_threads()) == 1
        outside_factory = outbox_worker.worker_session_factory()
        assert inside_factory is outside_factory
        assert len(_outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert _outbox_loop_threads() == []


def test_run_with_worker_session_reuses_loop_and_returns_result(sync_sqlite):
    outbox_worker.reset_worker_state()
    assert _outbox_loop_threads() == []

    async def job(factory):
        async with factory() as db:
            value = (await db.execute(text("SELECT 1 + 1"))).scalar_one()
        return value, factory

    try:
        value, used_factory = outbox_worker.run_with_worker_session(job)
        assert value == 2
        assert used_factory is outbox_worker.worker_session_factory()
        assert len(_outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert _outbox_loop_threads() == []


def test_nested_run_on_worker_loop_raises_without_spawning_second_thread():
    stop_worker_loop()
    assert _outbox_loop_threads() == []

    async def nested() -> None:
        run_on_worker_loop(lambda: asyncio.sleep(0))

    try:
        with pytest.raises(RuntimeError, match="outbox loop itself"):
            run_on_worker_loop(nested)
        assert len(_outbox_loop_threads()) == 1
    finally:
        stop_worker_loop()
    assert _outbox_loop_threads() == []


def test_reconfigured_worker_session_factory_inside_loop_disposes_old_engine(
    sync_sqlite, monkeypatch
):
    outbox_worker.reset_worker_state()
    disposed = threading.Event()
    options = {"pool_timeout": 30}
    monkeypatch.setattr(sync_db, "database_options", lambda: dict(options))

    try:
        first_factory = outbox_worker.worker_session_factory()
        old_engine = outbox_worker.worker_loop_cache()[outbox_worker._ENGINE_KEY][2]
        real_dispose = AsyncEngine.dispose

        async def spy_dispose(self, *args, **kwargs):
            await real_dispose(self, *args, **kwargs)
            if self is old_engine:
                disposed.set()

        monkeypatch.setattr(AsyncEngine, "dispose", spy_dispose)
        options["pool_timeout"] = 45

        async def reacquire():
            new_factory = outbox_worker.worker_session_factory()
            await asyncio.sleep(0)
            return new_factory

        second_factory = run_on_worker_loop(reacquire)
        assert second_factory is not first_factory
        assert disposed.wait(timeout=5)
        assert len(_outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert _outbox_loop_threads() == []


def test_reset_worker_state_awaits_pending_in_loop_disposal(sync_sqlite, monkeypatch):
    outbox_worker.reset_worker_state()
    disposal_started = threading.Event()
    disposal_finished = threading.Event()
    release_holder: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Event]] = {}
    options = {"pool_timeout": 30}
    monkeypatch.setattr(sync_db, "database_options", lambda: dict(options))

    try:
        first_factory = outbox_worker.worker_session_factory()
        old_engine = outbox_worker.worker_loop_cache()[outbox_worker._ENGINE_KEY][2]
        real_dispose = AsyncEngine.dispose

        async def use_connection():
            async with first_factory() as db:
                assert (await db.execute(text("SELECT 1"))).scalar_one() == 1

        run_on_worker_loop(use_connection)

        async def paused_dispose(self, *args, **kwargs):
            if self is old_engine:
                gate = asyncio.Event()
                release_holder["gate"] = (asyncio.get_running_loop(), gate)
                disposal_started.set()
                await gate.wait()
            await real_dispose(self, *args, **kwargs)
            if self is old_engine:
                disposal_finished.set()

        monkeypatch.setattr(AsyncEngine, "dispose", paused_dispose)
        options["pool_timeout"] = 45

        async def reacquire_and_start_disposal():
            outbox_worker.worker_session_factory()
            await asyncio.sleep(0)

        run_on_worker_loop(reacquire_and_start_disposal)
        assert disposal_started.wait(timeout=5)
        assert not disposal_finished.is_set()

        def release_after_reset_begins():
            loop, gate = release_holder["gate"]
            loop.call_soon_threadsafe(gate.set)

        releaser = threading.Timer(0.1, release_after_reset_begins)
        releaser.start()
        try:
            outbox_worker.reset_worker_state()
        finally:
            releaser.cancel()
            releaser.join(timeout=5)

        assert disposal_finished.is_set()
        assert _outbox_loop_threads() == []
    finally:
        outbox_worker.reset_worker_state()


def test_concurrent_reconfigure_between_caller_and_loop_shares_replacement(
    sync_sqlite, monkeypatch
):
    outbox_worker.reset_worker_state()
    disposed_engines: list[AsyncEngine] = []
    loop_factories: list[object] = []
    options = {"pool_timeout": 30}
    monkeypatch.setattr(sync_db, "database_options", lambda: dict(options))

    try:
        first_factory = outbox_worker.worker_session_factory()
        old_engine = outbox_worker.worker_loop_cache()[outbox_worker._ENGINE_KEY][2]
        real_dispose = AsyncEngine.dispose

        async def spy_dispose(self, *args, **kwargs):
            if self is old_engine:
                # Simulate an in-flight coroutine on the loop reacquiring during caller disposal.
                loop_factories.append(outbox_worker.worker_session_factory())
            await real_dispose(self, *args, **kwargs)
            disposed_engines.append(self)

        monkeypatch.setattr(AsyncEngine, "dispose", spy_dispose)
        options["pool_timeout"] = 60

        caller_factory = outbox_worker.worker_session_factory()
        assert caller_factory is not first_factory
        assert loop_factories == [caller_factory]
        assert old_engine in disposed_engines
        assert len(_outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert _outbox_loop_threads() == []
