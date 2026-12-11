"""After-commit publish captures the effective Celery app on the caller thread (#1401, #1419)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from queue import Empty
from typing import Any
from uuid import uuid4

import pytest
from background_tasks import enqueue_after_commit
from background_tasks.executions import after_commit as after_commit_mod
from background_tasks.models import TaskExecution
from background_tasks.worker.tenant_celery import TenantCelery
from celery import Celery, _state, chain, chord, group, shared_task, signature
from simple_module_db import RequestSession, finalize_session
from simple_module_db.engine.transaction import SESSION_START_KEY


def _make_app(
    name: str, *, queue: str, broker: str = "memory://", eager: bool = False
) -> TenantCelery:
    app = TenantCelery(name, broker=broker, backend="cache+memory://", set_as_current=False)
    app.conf.update(
        task_always_eager=eager,
        task_eager_propagates=eager,
        task_default_queue=queue,
        sm_execution_tracking="off",
    )
    return app


@contextmanager
def _broker_queues(app: Celery, *names: str) -> Generator[tuple[Any, ...]]:
    """Open Kombu SimpleQueues on *app*'s broker, purging and closing them on exit."""
    with app.connection_for_read() as conn, ExitStack() as stack:
        queues = tuple(stack.enter_context(conn.SimpleQueue(name)) for name in names)
        try:
            yield queues
        finally:
            for q in queues:
                q.clear()


@pytest.fixture
def isolated_celery_apps(monkeypatch: pytest.MonkeyPatch):
    """Install a fallback default_app and a separate configured current_app."""
    monkeypatch.setattr(_state, "_on_app_finalizers", set(_state._on_app_finalizers))
    prev_current, prev_default = _state._tls.current_app, _state.default_app
    created: list[Celery] = []

    def setup(*, fallback_broker: str = "amqp://127.0.0.1:1//") -> tuple[TenantCelery, str]:
        fallback = Celery("fallback-default", broker=fallback_broker, set_as_current=False)
        fallback.conf.update(task_always_eager=False, task_default_queue="celery")
        fallback.set_default()
        custom_queue = f"custom-{uuid4()}"
        configured = _make_app("configured-app", queue=custom_queue)
        configured.set_current()
        created.extend([fallback, configured])
        return configured, custom_queue

    try:
        yield setup
    finally:
        _state.set_default_app(prev_default)
        _state._set_current_app(prev_current)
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
    configured, custom_queue = isolated_celery_apps(fallback_broker="memory://")

    @shared_task(name=f"demo.shared.{uuid4()}")
    def shared_job(value: int) -> int:
        return value

    caplog.set_level(logging.WARNING, logger="background_tasks.executions.after_commit")
    with _broker_queues(configured, custom_queue, "celery") as (custom_q, default_q):
        task_id = enqueue_after_commit(db_session, shared_job, 42)
        await _commit_and_drain(db_session, managed=managed)

        msg = custom_q.get(block=False)
        assert msg.headers["id"] == task_id
        assert msg.payload[0] == [42]
        msg.ack()
        with pytest.raises(Empty):
            default_q.get(block=False)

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
    with _broker_queues(configured, custom_queue) as (custom_q,):
        task_id = enqueue_after_commit(db_session, "orders.ship", 9, flag=True)
        await _commit_and_drain(db_session, managed=managed)

        msg = custom_q.get(block=False)
        assert msg.headers["id"] == task_id
        assert msg.headers["task"] == "orders.ship"
        assert msg.payload[0] == [9]
        assert msg.payload[1] == {"flag": True}
        msg.ack()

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
    with _broker_queues(configured, custom_queue) as (custom_q,):
        task_id = enqueue_after_commit(db_session, sig)
        await _commit_and_drain(db_session, managed=managed)

        msg = custom_q.get(block=False)
        assert msg.headers["id"] == task_id
        assert msg.headers["task"] == "orders.ship"
        assert msg.headers["x-source"] == "after-commit"
        assert msg.payload[0] == [7]
        msg.ack()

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
    with _broker_queues(configured, explicit_queue) as (mail_q,):
        task_id = enqueue_after_commit(db_session, sig)
        await _commit_and_drain(db_session, managed=True)

        msg = mail_q.get(block=False)
        assert msg.headers["id"] == task_id
        assert msg.payload[0] == [3]
        msg.ack()

    assert not any("publish_failed" in r.message for r in caplog.records)


@pytest.mark.parametrize("kind", ["chain", "group", "chord"])
async def test_canvas_uses_bound_child_app_not_ambient_current_app(
    db_session: RequestSession,
    isolated_celery_apps: Any,
    kind: str,
) -> None:
    # Ambient current_app is non-eager; child tasks belong to a separate eager app.
    isolated_celery_apps(fallback_broker="amqp://127.0.0.1:1//")
    executed: list[tuple[str, Any]] = []
    app_a = _make_app("child-app", queue=f"child-{uuid4()}", eager=True)
    try:

        @app_a.task(shared=False, name=f"child.step1.{uuid4()}")
        def step1(x: int) -> int:
            executed.append(("step1", x))
            return x + 1

        @app_a.task(shared=False, name=f"child.step2.{uuid4()}")
        def step2(val: Any) -> Any:
            executed.append(("step2", val))
            return val

        c1, c2 = step1.s(10), step2.s()
        if kind == "chain":
            canvas = chain(c1, c2)
        elif kind == "group":
            canvas = group(c1, step1.s(20))
        else:
            canvas = chord([c1], c2)

        assert canvas._app is None
        enqueue_after_commit(db_session, canvas)
        await _commit_and_drain(db_session, managed=True)

        assert ("step1", 10) in executed
        assert c1._app is app_a
        assert c2._app is app_a
    finally:
        app_a.close()


async def test_signature_wrapping_private_eager_task_executes_locally(
    db_session: RequestSession,
    isolated_celery_apps: Any,
) -> None:
    isolated_celery_apps(fallback_broker="amqp://127.0.0.1:1//")
    ran: list[int] = []
    app_a = _make_app("private-eager", queue=f"priv-{uuid4()}", eager=True)
    try:

        @app_a.task(shared=False, name=f"private.job.{uuid4()}")
        def private_job(val: int) -> int:
            ran.append(val)
            return val

        sig = signature(private_job, args=(99,))
        assert sig._app is None
        enqueue_after_commit(db_session, sig)
        await _commit_and_drain(db_session, managed=True)
        assert ran == [99]
    finally:
        app_a.close()


async def test_immutable_chain_preserves_immutability_and_does_not_mutate_children(
    db_session: RequestSession,
    isolated_celery_apps: Any,
) -> None:
    configured, custom_queue = isolated_celery_apps(fallback_broker="amqp://127.0.0.1:1//")
    child1 = signature("orders.step1", args=(1,))
    child2 = signature("orders.step2", args=(2,))
    imm_chain = chain(child1, child2).set(immutable=True)

    with _broker_queues(configured, custom_queue) as (custom_q,):
        enqueue_after_commit(db_session, imm_chain, "extra-arg")
        assert child1._app is None
        assert child2._app is None
        assert imm_chain.immutable is True
        await _commit_and_drain(db_session, managed=True)

        msg = custom_q.get(block=False)
        assert msg.headers["task"] == "orders.step1"
        assert msg.payload[0] == [1]
        msg.ack()
        assert child1._app is None
        assert child2._app is None


async def test_reused_unbound_signature_uses_each_enqueues_current_app(
    db_session: RequestSession, isolated_celery_apps: Any
) -> None:
    app_a, queue_a = isolated_celery_apps(fallback_broker="amqp://127.0.0.1:1//")
    queue_b = f"reused-b-{uuid4()}"
    app_b = _make_app("reused-b", queue=queue_b)
    sig = signature("orders.reused", args=(5,))
    try:
        # Enqueue the same fresh signature under both apps before committing,
        # plus an explicitly app_a-bound @shared_task signature while app_b is current.
        @shared_task(name=f"demo.bound.{uuid4()}")
        def bound_job(val: int) -> int:
            return val

        tid_a = enqueue_after_commit(db_session, sig)
        app_b.set_current()
        tid_b = enqueue_after_commit(db_session, sig)
        tid_bound = enqueue_after_commit(db_session, signature(bound_job, args=(8,), app=app_a))
        with _broker_queues(app_a, queue_a) as (qa,), _broker_queues(app_b, queue_b) as (qb,):
            await _commit_and_drain(db_session, managed=True)
            assert {qa.get(block=False).headers["id"], qa.get(block=False).headers["id"]} == {
                tid_a,
                tid_bound,
            }
            assert qb.get(block=False).headers["id"] == tid_b
    finally:
        app_b.close()
