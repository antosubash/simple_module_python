"""Reconfiguration, disposal, and concurrency tests for worker_session_factory (GH #1433)."""

from __future__ import annotations

import asyncio
import threading

import pytest
from background_tasks.core import sync_db
from background_tasks.outbox import worker as outbox_worker
from background_tasks.outbox.loop import run_on_worker_loop
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


def test_invalid_database_url_does_not_start_loop_thread(monkeypatch, outbox_loop_threads):
    outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []
    monkeypatch.setattr(
        sync_db, "async_database_url", lambda: (_ for _ in ()).throw(ValueError("bad url"))
    )
    with pytest.raises(ValueError, match="bad url"):
        outbox_worker.worker_session_factory()
    assert outbox_loop_threads() == []


def test_reconfigured_worker_session_factory_inside_loop_disposes_old_engine(
    sync_sqlite, monkeypatch, outbox_loop_threads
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
        assert len(outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []


@pytest.mark.parametrize("current_dispose_fails", [False, True])
def test_reset_worker_state_awaits_pending_in_loop_disposal(
    sync_sqlite, monkeypatch, current_dispose_fails, outbox_loop_threads
):
    outbox_worker.reset_worker_state()
    disposal_started = threading.Event()
    disposal_finished = threading.Event()
    gate_holder: dict[str, asyncio.Event] = {}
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

        async def controlled_dispose(self, *args, **kwargs):
            if self is old_engine:
                gate = asyncio.Event()
                gate_holder["gate"] = gate
                disposal_started.set()
                await gate.wait()
                await real_dispose(self, *args, **kwargs)
                disposal_finished.set()
                return
            # Current engine is being disposed by _dispose_cached during reset_worker_state().
            # Release the paused old-engine disposal only once shutdown has reached finalization.
            if "gate" in gate_holder:
                gate_holder["gate"].set()
            if current_dispose_fails:
                await real_dispose(self, *args, **kwargs)
                raise RuntimeError("simulated current engine dispose failure")
            await real_dispose(self, *args, **kwargs)

        monkeypatch.setattr(AsyncEngine, "dispose", controlled_dispose)
        options["pool_timeout"] = 45

        async def reacquire_and_start_disposal():
            outbox_worker.worker_session_factory()
            await asyncio.sleep(0)

        run_on_worker_loop(reacquire_and_start_disposal)
        assert disposal_started.wait(timeout=5)
        assert not disposal_finished.is_set()

        outbox_worker.reset_worker_state()

        assert disposal_finished.is_set()
        assert outbox_loop_threads() == []
    finally:
        outbox_worker.reset_worker_state()


def test_concurrent_reconfigure_between_caller_and_loop_shares_replacement(
    sync_sqlite, monkeypatch, outbox_loop_threads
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
                loop_factories.append(outbox_worker.worker_session_factory())
            await real_dispose(self, *args, **kwargs)
            disposed_engines.append(self)

        monkeypatch.setattr(AsyncEngine, "dispose", spy_dispose)
        options["pool_timeout"] = 60

        caller_factory = outbox_worker.worker_session_factory()
        assert caller_factory is not first_factory
        assert loop_factories == [caller_factory]
        assert old_engine in disposed_engines
        assert len(outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []


def test_stale_config_build_does_not_overwrite_newer_factory(
    sync_sqlite, monkeypatch, outbox_loop_threads
):
    outbox_worker.reset_worker_state()
    options = {"pool_timeout": 30}
    monkeypatch.setattr(sync_db, "database_options", lambda: dict(options))
    real_init_db = outbox_worker.init_db
    real_dispose = AsyncEngine.dispose
    disposed_engines: list[AsyncEngine] = []
    newer_factory_holder: list[object] = []
    injected = False

    def spy_init_db(url, **kw):
        nonlocal injected
        state = real_init_db(url, **kw)
        if not injected and kw.get("pool_timeout") == 45:
            injected = True
            # While caller builds config A (45), config advances to B (60) and is published on loop.
            options["pool_timeout"] = 60

            async def publish_newer():
                return outbox_worker.worker_session_factory()

            newer_factory_holder.append(run_on_worker_loop(publish_newer))
        return state

    async def spy_dispose(self, *args, **kwargs):
        await real_dispose(self, *args, **kwargs)
        disposed_engines.append(self)

    monkeypatch.setattr(outbox_worker, "init_db", spy_init_db)
    monkeypatch.setattr(AsyncEngine, "dispose", spy_dispose)

    try:
        outbox_worker.worker_session_factory()
        options["pool_timeout"] = 45
        caller_factory = outbox_worker.worker_session_factory()
        assert len(newer_factory_holder) == 1
        newer_factory = newer_factory_holder[0]
        assert caller_factory is newer_factory
        assert outbox_worker.worker_session_factory() is newer_factory
        # Both the original engine (30) and the stale build (45) were disposed.
        assert len(disposed_engines) == 2
        assert len(outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []


def test_same_key_concurrent_build_disposes_losing_engine(
    sync_sqlite, monkeypatch, outbox_loop_threads
):
    outbox_worker.reset_worker_state()
    real_init_db = outbox_worker.init_db
    real_dispose = AsyncEngine.dispose
    disposed_engines: list[AsyncEngine] = []
    winner_holder: list[object] = []
    injected = False

    def spy_init_db(url, **kw):
        nonlocal injected
        state = real_init_db(url, **kw)
        if not injected:
            injected = True

            async def publish_same_key():
                return outbox_worker.worker_session_factory()

            winner_holder.append(run_on_worker_loop(publish_same_key))
        return state

    async def spy_dispose(self, *args, **kwargs):
        await real_dispose(self, *args, **kwargs)
        disposed_engines.append(self)

    monkeypatch.setattr(outbox_worker, "init_db", spy_init_db)
    monkeypatch.setattr(AsyncEngine, "dispose", spy_dispose)

    try:
        caller_factory = outbox_worker.worker_session_factory()
        assert len(winner_holder) == 1
        assert caller_factory is winner_holder[0]
        assert len(disposed_engines) == 1
        assert len(outbox_loop_threads()) == 1
    finally:
        outbox_worker.reset_worker_state()
    assert outbox_loop_threads() == []
