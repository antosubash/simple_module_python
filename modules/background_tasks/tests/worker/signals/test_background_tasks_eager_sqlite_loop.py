"""Eager bookkeeping must let the async SQLite lock holder commit (#1378)."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest
from background_tasks import enqueue_after_commit, heartbeat
from background_tasks.contracts.events import TaskFailed
from background_tasks.core.constants import TaskStatus
from background_tasks.models import TaskExecution
from background_tasks.worker import _signal_support
from background_tasks.worker._signal_bus import drain_signal_publishes, publish_from_signal
from background_tasks.worker._signal_support import drain_signal_writes
from background_tasks.worker.signals import bind_event_bus, unbind_event_bus
from celery import Celery
from simple_module_test import FakeEventBus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def test_a_closed_writer_falls_back_to_a_synchronous_write(sync_sqlite, monkeypatch):
    with ThreadPoolExecutor(max_workers=1) as writer:
        pass
    monkeypatch.setattr(_signal_support, "_signal_writer", writer)
    request = SimpleNamespace(is_eager=True)
    # Rejected by the closed executor: the caller writes inline instead of losing history.
    assert _signal_support.defer_eager_sqlite_write(lambda: None, request=request) is False


async def test_drain_waits_for_events_published_from_signals():
    bus = FakeEventBus()
    release = asyncio.Event()
    seen = []

    async def slow_subscriber(event):
        await release.wait()
        seen.append(event.task_execution_id)

    bus.subscribe(TaskFailed, slow_subscriber)
    bind_event_bus(bus, asyncio.get_running_loop())
    event = TaskFailed(task_execution_id=7, task_name="demo", exception_type="ValueError")
    await asyncio.to_thread(publish_from_signal, event)
    drain = asyncio.create_task(drain_signal_writes())
    try:
        # The subscriber is still blocked, so shutdown must keep waiting for it.
        done, _ = await asyncio.wait({drain}, timeout=0.5)
        assert not done
        release.set()
        await asyncio.wait_for(drain, timeout=2)
        assert seen == [7]
    finally:
        release.set()
        await asyncio.wait_for(drain, timeout=2)
        unbind_event_bus()


async def test_drain_waits_for_followup_signal_events():
    bus = FakeEventBus()
    followup_started = asyncio.Event()
    release = asyncio.Event()
    seen = []

    async def subscriber(event):
        if event.task_execution_id == 7:
            publish_from_signal(
                TaskFailed(task_execution_id=8, task_name="followup", exception_type="ValueError")
            )
        else:
            followup_started.set()
            await release.wait()
            seen.append(event.task_execution_id)

    bus.subscribe(TaskFailed, subscriber)
    bind_event_bus(bus, asyncio.get_running_loop())
    publish_from_signal(
        TaskFailed(task_execution_id=7, task_name="demo", exception_type="ValueError")
    )
    drain = asyncio.create_task(drain_signal_publishes())
    try:
        await asyncio.wait_for(followup_started.wait(), timeout=2)
        done, _ = await asyncio.wait({drain}, timeout=0.1)
        assert not done, "shutdown returned while a followup event was still running"
        release.set()
        await asyncio.wait_for(drain, timeout=2)
        assert seen == [8]
    finally:
        release.set()
        await asyncio.wait_for(drain, timeout=2)
        await asyncio.wait_for(drain_signal_publishes(), timeout=2)
        unbind_event_bus()


async def test_drain_finishes_writes_queued_by_failure_subscribers(sync_sqlite, monkeypatch):
    bus = FakeEventBus()
    loop = asyncio.get_running_loop()
    draining_events = asyncio.Event()
    write_started = asyncio.Event()
    release = Event()
    seen = []

    async def drain_events():
        # Ensure the subscriber queues its write after the first writer shuts down.
        draining_events.set()
        await drain_signal_publishes()

    monkeypatch.setattr(_signal_support, "drain_signal_publishes", drain_events)

    def write():
        loop.call_soon_threadsafe(write_started.set)
        assert release.wait(timeout=2)
        seen.append("saved")

    async def subscriber(event):
        await draining_events.wait()
        assert _signal_support.defer_eager_sqlite_write(
            write, request=SimpleNamespace(is_eager=True)
        )

    bus.subscribe(TaskFailed, subscriber)
    bind_event_bus(bus, loop)
    publish_from_signal(
        TaskFailed(task_execution_id=7, task_name="demo", exception_type="ValueError")
    )
    drain = asyncio.create_task(drain_signal_writes())
    try:
        await asyncio.wait_for(write_started.wait(), timeout=2)
        done, _ = await asyncio.wait({drain}, timeout=0.1)
        assert not done, "shutdown returned while a subscriber's history write was still running"
        release.set()
        await asyncio.wait_for(drain, timeout=2)
        assert seen == ["saved"]
    finally:
        release.set()
        await asyncio.wait_for(drain, timeout=2)
        await asyncio.wait_for(drain_signal_writes(), timeout=2)
        unbind_event_bus()


@pytest.mark.parametrize("fails", [False, True])
async def test_eager_signals_release_loop_for_sqlite_writer(sync_sqlite, caplog, fails):
    engine = create_async_engine(f"sqlite+aiosqlite:///{sync_sqlite}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    bus = FakeEventBus()
    failed = asyncio.Queue()

    async def record_failure(event):
        # An event must reference a row that readers can already see.
        async with sessions() as session:
            row = await session.get(TaskExecution, event.task_execution_id)
            assert row.status == TaskStatus.FAILED
        failed.put_nowait(event.task_execution_id)

    bus.subscribe(TaskFailed, record_failure)
    bind_event_bus(bus, asyncio.get_running_loop())
    try:
        with Celery(
            "sqlite-loop", broker="memory://", backend="cache+memory://", set_as_current=False
        ) as celery:
            celery.conf.update(task_always_eager=True, sm_execution_tracking="full")

            @celery.task(name="sqlite_loop.job")
            def job(value):
                assert heartbeat(progress=(value, 2), force=True)
                if fails:
                    raise ValueError("expected failure")
                return {"value": value}

            async with sessions() as holder, sessions() as publisher:
                holder.add(TaskExecution(task_name="lock-holder"))
                await holder.flush()
                # Another request owns the write lock until this loop can resume.
                started = monotonic()
                ids = [
                    enqueue_after_commit(
                        publisher,
                        job.s(value).set(
                            headers={
                                "sm_tenant_id": f"org-{value}",
                                "sm_owner_id": f"owner-{value}",
                                "sm_resource_type": "demo.job",
                                "sm_resource_id": str(value),
                            }
                        ),
                    )
                    for value in (1, 2)
                ]
                await publisher.commit()
                elapsed = monotonic() - started
                await holder.commit()
                assert elapsed < 1, f"eager signals blocked the loop for {elapsed:.2f}s"

            await asyncio.wait_for(drain_signal_writes(), timeout=2)
            async with sessions() as session:
                rows = list(
                    await session.scalars(
                        select(TaskExecution)
                        .where(TaskExecution.celery_task_id.in_(ids))
                        .order_by(TaskExecution.args)
                    )
                )
                assert len(rows) == 2
                assert [row.args for row in rows] == [[1], [2]]
                for row in rows:
                    value = row.args[0]
                    assert row.tenant_id == f"org-{value}"
                    assert row.owner_user_id == f"owner-{value}"
                    assert (row.resource_type, row.resource_id) == ("demo.job", str(value))
                    assert (row.progress_current, row.progress_total) == (value, 2)
                    assert row.status == (TaskStatus.FAILED if fails else TaskStatus.SUCCESS)
                    assert row.started_at is not None
                    assert row.finished_at is not None
                    assert row.heartbeat_at >= row.finished_at
                    assert row.result == (None if fails else {"value": row.args[0]})
            if fails:
                completed = await asyncio.wait_for(
                    asyncio.gather(*(failed.get() for _ in ids)), timeout=1
                )
                assert set(completed) == {row.id for row in rows}
                assert len(bus.assert_published(TaskFailed)) == 2
            assert "database is locked" not in caplog.text
            assert "on_task_" not in " ".join(
                record.message for record in caplog.records if record.levelname == "ERROR"
            )
    finally:
        await asyncio.wait_for(drain_signal_writes(), timeout=2)
        unbind_event_bus()
        await engine.dispose()
