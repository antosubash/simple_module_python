"""Bounded non-retrying broker publishes from enqueue_after_commit (#1288)."""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from background_tasks import enqueue_after_commit
from background_tasks.executions import after_commit as after_commit_mod
from background_tasks.executions.tenant_context import (
    publish_as_owner,
    published_owner,
    stamp_owner,
)
from background_tasks.models import TaskExecution
from simple_module_db import RequestSession, finalize_session
from simple_module_db.engine.transaction import SESSION_START_KEY
from simple_module_db.models.listeners import current_user_id


@pytest.mark.parametrize("managed", [True, False])
async def test_non_eager_celery_uses_bounded_non_retrying_publish(
    db_session: RequestSession, monkeypatch: pytest.MonkeyPatch, managed: bool
) -> None:
    if managed:
        db_session.info[SESSION_START_KEY] = time.perf_counter()

    seen_conn_kwargs: list[dict[str, Any]] = []
    seen_send: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    fake_conn = object()

    class _FakeNonEagerCelery:
        def __init__(self) -> None:
            self.conf = SimpleNamespace(
                task_always_eager=False,
                broker_url="redis://127.0.0.1:6379/0",
                broker_transport_options={"visibility_timeout": 3600},
            )

        @contextmanager
        def connection_for_write(self, **kw: Any):
            seen_conn_kwargs.append(kw)
            yield fake_conn

        def send_task(self, *args: Any, **kw: Any) -> Any:
            seen_send.append((args, kw))
            return MagicMock(id=kw.get("task_id"))

    monkeypatch.setattr(
        "background_tasks.executions.after_commit.current_app", _FakeNonEagerCelery()
    )
    task_id = enqueue_after_commit(db_session, "orders.ship", 9)
    db_session.add(TaskExecution(task_name="orders.ship"))
    await db_session.flush()
    await finalize_session(db_session)
    if after_commit_mod._bg_publish_tasks:
        await asyncio.gather(*list(after_commit_mod._bg_publish_tasks))

    assert len(seen_conn_kwargs) == 1
    opts = seen_conn_kwargs[0]["transport_options"]
    assert opts["max_retries"] == 0
    assert opts["visibility_timeout"] == 3600
    assert opts["socket_connect_timeout"] > 0
    assert opts["socket_timeout"] > 0
    assert len(seen_send) == 1
    args, kw = seen_send[0]
    assert args == ("orders.ship",)
    assert kw["args"] == [9]
    assert kw["task_id"] == task_id
    assert kw["connection"] is fake_conn
    assert kw["retry"] is False
    assert kw["ignore_result"] is True


async def test_unmanaged_async_session_offloads_stalled_publish(
    db_session: RequestSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = threading.Event()
    release = threading.Event()

    class _StalledCelery:
        def __init__(self) -> None:
            self.conf = SimpleNamespace(
                task_always_eager=False,
                broker_url="redis://127.0.0.1:6379/0",
                broker_transport_options={},
            )

        @contextmanager
        def connection_for_write(self, **kw: Any):
            yield object()

        def send_task(self, *args: Any, **kw: Any) -> Any:
            entered.set()
            release.wait(timeout=15.0)

    monkeypatch.setattr(after_commit_mod, "current_app", _StalledCelery())
    monkeypatch.setattr(after_commit_mod, "PUBLISH_TIMEOUT_SECONDS", 5.0)

    try:
        enqueue_after_commit(db_session, "orders.ship", 1)
        db_session.add(TaskExecution(task_name="orders.ship"))
        t0 = time.monotonic()
        await db_session.commit()
        # Waiting for the stalled publisher would take the full 5 s (#1478).
        assert time.monotonic() - t0 < 2.5

        deadline = time.monotonic() + 5.0
        while not entered.is_set():
            if time.monotonic() > deadline:
                raise AssertionError("unmanaged offloaded publisher never started")
            await asyncio.sleep(0)
    finally:
        release.set()
        if after_commit_mod._bg_publish_tasks:
            await asyncio.gather(*list(after_commit_mod._bg_publish_tasks))


@pytest.mark.parametrize("managed", [True, False])
async def test_offloaded_publish_keeps_the_enqueuing_user_as_owner(
    db_session: RequestSession, monkeypatch: pytest.MonkeyPatch, managed: bool
) -> None:
    """The publisher thread has no request context, so the owner is captured on enqueue."""
    if managed:
        db_session.info[SESSION_START_KEY] = time.perf_counter()
    owners: list[str | None] = []

    class _Celery:
        conf = SimpleNamespace(
            task_always_eager=False, broker_url="redis://127.0.0.1/0", broker_transport_options={}
        )

        @contextmanager
        def connection_for_write(self, **kw: Any):
            yield object()

        def send_task(self, *args: Any, **kw: Any) -> None:
            headers: dict[str, Any] = {}
            stamp_owner(headers)  # what the before_task_publish signal does
            owners.append(published_owner(headers))

    monkeypatch.setattr(after_commit_mod, "current_app", _Celery())
    token = current_user_id.set("analyst")
    try:
        enqueue_after_commit(db_session, "orders.ship", 1)
        # Inside a task body the message's owner wins over the bound user.
        with publish_as_owner("original"):
            enqueue_after_commit(db_session, "orders.ship", 2)
    finally:
        current_user_id.reset(token)
    enqueue_after_commit(db_session, "orders.ship", 3)
    db_session.add(TaskExecution(task_name="orders.ship"))
    await db_session.flush()
    await finalize_session(db_session)
    if after_commit_mod._bg_publish_tasks:
        await asyncio.gather(*list(after_commit_mod._bg_publish_tasks))
    assert owners == ["analyst", "original", None]
