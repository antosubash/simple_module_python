"""After-commit publish captures the configured Celery app on the caller thread (#1401, #1419)."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from queue import Empty
from typing import Any
from uuid import uuid4

import pytest
from background_tasks import enqueue_after_commit
from background_tasks.core.settings import BackgroundTasksSettings
from background_tasks.executions import after_commit as after_commit_mod
from background_tasks.models import TaskExecution
from background_tasks.worker import celery_app as celery_app_mod
from background_tasks.worker.tenant_celery import TenantCelery
from celery import Celery, _state, current_app, shared_task, signature
from simple_module_db import RequestSession, finalize_session
from simple_module_db.engine.transaction import SESSION_START_KEY


def _make_non_eager_app(name: str, *, queue: str, broker: str = "memory://") -> TenantCelery:
    app = TenantCelery(name, broker=broker, backend="cache+memory://")
    app.conf.update(
        task_always_eager=False,
        task_default_queue=queue,
        sm_execution_tracking="off",
    )
    return app


@pytest.fixture
def isolated_celery_apps(monkeypatch: pytest.MonkeyPatch):
    """Install a broken/unconfigured default_app and a separate configured current_app.

    Mimics a process where ``set_default()`` was not called for the caller's
    app, so any thread-local ``celery.current_app`` lookup on ``_publish_executor``
    would fall back to ``default_app`` instead of the caller thread's app.
    """
    monkeypatch.setattr(_state, "_on_app_finalizers", set(_state._on_app_finalizers))
    prev_current = current_app._get_current_object()
    prev_default = _state.default_app

    created: list[Celery] = []

    def setup(*, fallback_broker: str = "amqp://127.0.0.1:1//") -> tuple[TenantCelery, str]:
        fallback = Celery("fallback-default", broker=fallback_broker, set_as_current=False)
        fallback.conf.update(task_always_eager=False, task_default_queue="celery")
        fallback.set_default()
        created.append(fallback)

        custom_queue = f"custom-{uuid4()}"
        configured = _make_non_eager_app("configured-app", queue=custom_queue)
        configured.set_current()
        created.append(configured)
        return configured, custom_queue

    try:
        yield setup
    finally:
        if prev_default is not None:
            prev_default.set_default()
        prev_current.set_current()
        for app in created:
            app.close()


async def _commit_and_drain(db_session: RequestSession, *, managed: bool) -> None:
    if managed:
        db_session.info[SESSION_START_KEY] = time.perf_counter()
    db_session.add(TaskExecution(task_name="orders.ship"))
    await db_session.flush()
    await finalize_session(db_session)
    if after_commit_mod._bg_publish_tasks:
        await asyncio.gather(*list(after_commit_mod._bg_publish_tasks))


@pytest.mark.parametrize("managed", [True, False])
async def test_shared_task_proxy_publishes_to_configured_queue_not_default(
    db_session: RequestSession,
    isolated_celery_apps: Any,
    caplog: pytest.LogCaptureFixture,
    managed: bool,
) -> None:
    # Fallback uses memory:// with queue="celery" so an unresolved @shared_task
    # proxy silently publishes to the wrong queue instead of raising (#1419).
    configured, custom_queue = isolated_celery_apps(fallback_broker="memory://")

    @shared_task(name=f"demo.shared.{uuid4()}")
    def shared_job(value: int) -> int:
        return value

    caplog.set_level(logging.WARNING, logger="background_tasks.executions.after_commit")
    with configured.connection_for_read() as conn:
        custom_q = conn.SimpleQueue(custom_queue)
        default_q = conn.SimpleQueue("celery")
        try:
            task_id = enqueue_after_commit(db_session, shared_job, 42)
            await _commit_and_drain(db_session, managed=managed)

            msg = custom_q.get(block=False)
            assert msg.headers["id"] == task_id
            assert msg.payload[0] == [42]
            msg.ack()
            with pytest.raises(Empty):
                default_q.get(block=False)
        finally:
            custom_q.clear()
            custom_q.close()
            default_q.clear()
            default_q.close()

    assert not any("publish_failed" in r.message for r in caplog.records)


@pytest.mark.parametrize("managed", [True, False])
async def test_task_name_publishes_via_configured_app_in_executor_thread(
    db_session: RequestSession,
    isolated_celery_apps: Any,
    caplog: pytest.LogCaptureFixture,
    managed: bool,
) -> None:
    configured, custom_queue = isolated_celery_apps(fallback_broker="amqp://127.0.0.1:1//")

    caplog.set_level(logging.WARNING, logger="background_tasks.executions.after_commit")
    with configured.connection_for_read() as conn:
        custom_q = conn.SimpleQueue(custom_queue)
        try:
            task_id = enqueue_after_commit(db_session, "orders.ship", 9, flag=True)
            await _commit_and_drain(db_session, managed=managed)

            msg = custom_q.get(block=False)
            assert msg.headers["id"] == task_id
            assert msg.headers["task"] == "orders.ship"
            assert msg.payload[0] == [9]
            assert msg.payload[1] == {"flag": True}
            msg.ack()
        finally:
            custom_q.clear()
            custom_q.close()

    assert not any("publish_failed" in r.message for r in caplog.records)


@pytest.mark.parametrize("managed", [True, False])
async def test_unbound_signature_publishes_via_configured_app_in_executor_thread(
    db_session: RequestSession,
    isolated_celery_apps: Any,
    caplog: pytest.LogCaptureFixture,
    managed: bool,
) -> None:
    configured, custom_queue = isolated_celery_apps(fallback_broker="amqp://127.0.0.1:1//")
    sig = signature("orders.ship", args=(7,)).set(headers={"x-source": "after-commit"})
    assert sig._app is None

    caplog.set_level(logging.WARNING, logger="background_tasks.executions.after_commit")
    with configured.connection_for_read() as conn:
        custom_q = conn.SimpleQueue(custom_queue)
        try:
            task_id = enqueue_after_commit(db_session, sig)
            await _commit_and_drain(db_session, managed=managed)

            msg = custom_q.get(block=False)
            assert msg.headers["id"] == task_id
            assert msg.headers["task"] == "orders.ship"
            assert msg.headers["x-source"] == "after-commit"
            assert msg.payload[0] == [7]
            msg.ack()
        finally:
            custom_q.clear()
            custom_q.close()

    assert not any("publish_failed" in r.message for r in caplog.records)


async def test_unbound_signature_with_explicit_queue_preserves_queue(
    db_session: RequestSession,
    isolated_celery_apps: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    configured, _ = isolated_celery_apps(fallback_broker="amqp://127.0.0.1:1//")
    explicit_queue = f"mail-{uuid4()}"
    sig = signature("mail.send", args=(3,)).set(queue=explicit_queue)
    assert sig._app is None

    caplog.set_level(logging.WARNING, logger="background_tasks.executions.after_commit")
    with configured.connection_for_read() as conn:
        mail_q = conn.SimpleQueue(explicit_queue)
        try:
            task_id = enqueue_after_commit(db_session, sig)
            await _commit_and_drain(db_session, managed=True)

            msg = mail_q.get(block=False)
            assert msg.headers["id"] == task_id
            assert msg.payload[0] == [3]
            msg.ack()
        finally:
            mail_q.clear()
            mail_q.close()

    assert not any("publish_failed" in r.message for r in caplog.records)


def test_build_celery_sets_default_app_for_other_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(celery_app_mod, "_discover_task_packages", list)
    prev_current = current_app._get_current_object()
    prev_default = _state.default_app

    custom_queue = f"default-q-{uuid4()}"
    app = celery_app_mod.build_celery(
        BackgroundTasksSettings(
            broker_url="memory://",
            result_backend="cache+memory://",
            task_default_queue=custom_queue,
        )
    )
    seen: list[Celery] = []
    try:
        t = threading.Thread(target=lambda: seen.append(current_app._get_current_object()))
        t.start()
        t.join(timeout=5.0)
        assert seen == [app]
        assert seen[0].conf.task_default_queue == custom_queue
    finally:
        if prev_default is not None:
            prev_default.set_default()
        prev_current.set_current()
        app.close()
