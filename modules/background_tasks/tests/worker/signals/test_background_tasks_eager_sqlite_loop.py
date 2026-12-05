"""Eager bookkeeping must let the async SQLite lock holder commit (#1378)."""

import asyncio
from time import monotonic

import pytest
from background_tasks import enqueue_after_commit, heartbeat
from background_tasks.contracts.events import TaskFailed
from background_tasks.core.constants import TaskStatus
from background_tasks.models import TaskExecution
from background_tasks.worker._signal_support import drain_signal_writes
from background_tasks.worker.signals import bind_event_bus, unbind_event_bus
from celery import Celery
from simple_module_test import FakeEventBus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.parametrize("fails", [False, True])
async def test_eager_signals_release_loop_for_sqlite_writer(sync_sqlite, caplog, fails):
    engine = create_async_engine(f"sqlite+aiosqlite:///{sync_sqlite}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    bus = FakeEventBus()
    failed = asyncio.Event()

    async def record_failure(event):
        # An event must reference a row that readers can already see.
        async with sessions() as session:
            row = await session.get(TaskExecution, event.task_execution_id)
            assert row.status == TaskStatus.FAILED
        failed.set()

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
                await asyncio.wait_for(failed.wait(), timeout=1)
                assert len(bus.assert_published(TaskFailed)) == 2
            assert "database is locked" not in caplog.text
            assert "on_task_" not in " ".join(
                record.message for record in caplog.records if record.levelname == "ERROR"
            )
    finally:
        await asyncio.wait_for(drain_signal_writes(), timeout=2)
        unbind_event_bus()
        await engine.dispose()
