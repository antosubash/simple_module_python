"""Signal-handler helpers shared across :mod:`background_tasks.worker.signals`.

Kept in a separate module so :mod:`.signals` stays under the 300-line cap.
SQLite eager bookkeeping is queued when signals run on an event-loop thread.
"""

from __future__ import annotations

import asyncio
import json
import logging
import traceback as tb_mod
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, datetime
from typing import Any

from celery import current_app
from celery.signals import worker_process_init
from kombu.utils.json import dumps
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlmodel import col

from background_tasks.core.sync_db import async_database_url, sync_session
from background_tasks.core.tracking import records_signal, tracking_mode
from background_tasks.executions.tenant_context import message_owner
from background_tasks.models import TaskExecution
from background_tasks.worker._signal_bus import drain_signal_publishes
from background_tasks.worker.task_resource import message_resource

logger = logging.getLogger(__name__)
_signal_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="task-execution")
_writes_submitted = 0


@worker_process_init.connect
def _reset_signal_writer(**_: Any) -> None:
    # A prefork child cannot use the parent's executor threads.
    global _signal_writer
    _signal_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="task-execution")


async def drain_signal_writes() -> None:
    """Finish queued writes and the events they publish before shutdown tears down."""
    while True:
        await asyncio.to_thread(_signal_writer.shutdown, wait=True)
        _reset_signal_writer()
        submitted = _writes_submitted
        await drain_signal_publishes()
        # A failure subscriber may have queued another eager task's writes.
        if _writes_submitted == submitted:
            return


def defer_eager_sqlite_write(write: Callable[[], Any], *, request: Any) -> bool:
    """Queue eager SQLite bookkeeping only when this thread runs an event loop."""
    global _writes_submitted
    if not getattr(request, "is_eager", False) or not async_database_url().startswith("sqlite"):
        return False
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    # Preserve history and inline tasks; queue lock waits so the loop can release them.
    try:
        _signal_writer.submit(copy_context().run, write)
    except RuntimeError:
        # The writer is shutting down: write synchronously rather than lose history.
        return False
    _writes_submitted += 1
    return True


def now_utc() -> datetime:
    return datetime.now(UTC)


def coerce_args_kwargs(args: Any, kwargs: Any) -> tuple[list[Any], dict[str, Any]]:
    """Normalise Celery args/kwargs payloads to JSON-ready shapes.

    Keep Kombu type envelopes in SQL JSON columns; retry decodes them.
    Tolerate ``None`` so a partial payload does not wedge the row.
    """
    safe_args: list[Any] = list(args) if args else []
    safe_kwargs: dict[str, Any] = dict(kwargs) if kwargs else {}
    return json.loads(dumps(safe_args)), json.loads(dumps(safe_kwargs))


def upsert_by_celery_id(
    session: Session,
    *,
    celery_task_id: str | None,
    defaults: dict[str, Any],
) -> TaskExecution:
    """Fetch the row for ``celery_task_id``, or create it from ``defaults``.

    ``defaults`` must include ``task_name`` (it's NOT NULL on the table).
    Handlers never race on the same row within a worker process — Celery
    serialises per-task signals — so this is upsert-by-read, no advisory
    locks needed.
    """
    row: TaskExecution | None = None
    if celery_task_id:
        stmt = select(TaskExecution).where(col(TaskExecution.celery_task_id) == celery_task_id)
        row = session.execute(stmt).scalar_one_or_none()
    if row is None:
        row = TaskExecution(celery_task_id=celery_task_id, **defaults)
        session.add(row)
    else:
        for key, value in defaults.items():
            setattr(row, key, value)
    return row


def task_name_of(sender: Any, task: Any = None) -> str:
    """Best-effort resolution of a task's registered name from signal args."""
    return (
        (isinstance(sender, str) and sender)
        or getattr(task, "name", None)
        or getattr(sender, "name", None)
        or "unknown"
    )


def task_id_from(sender: Any = None, request: Any = None) -> str | None:
    """Pull the Celery task UUID out of whichever signal-arg carries it.

    Celery's signals pass the task id via three different shapes depending
    on the signal: ``task_id=`` kwarg, ``request.id``, or ``sender.request.id``.
    Centralising the probe keeps the per-handler code boring.
    """
    if request is not None:
        tid = getattr(request, "id", None)
        if tid:
            return tid
    sender_request = getattr(sender, "request", None)
    return getattr(sender_request, "id", None) if sender_request is not None else None


def jsonable_result(result: Any) -> dict[str, Any] | None:
    """Wrap arbitrary task results in a JSON-storable shape."""
    if result is None:
        return None
    try:
        # Plain json.loads keeps Kombu's type envelopes JSON-safe for the DB.
        # NaN/Infinity encode fine but Postgres' json type rejects them, which
        # would roll the success write back like the datetime case did.
        text = dumps(result if isinstance(result, dict) else {"value": result})
        if "\\u0000" in text:
            # PostgreSQL's json/jsonb types reject NUL escapes in strings.
            raise ValueError("NUL character in result")
        return json.loads(text, parse_constant=_reject_constant)
    except Exception:
        # Result tracking must never undo a task's success (RecursionError,
        # a failing ``__json__`` hook, ... included).
        try:
            return {"value": repr(result)}
        except Exception:
            return {"value": f"<unrepresentable {type(result).__name__}>"}


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite JSON constant {name}")


def render_traceback(einfo: Any, exception: BaseException | None) -> str | None:
    """Prefer Celery's pre-formatted traceback; fall back to the live exception."""
    tb = getattr(einfo, "traceback", None)
    if tb:
        return str(tb)
    if exception is not None:
        return "".join(tb_mod.format_exception(type(exception), exception, exception.__traceback__))
    return None


def apply_signal(
    handler: str,
    *,
    celery_task_id: str | None,
    defaults: dict[str, Any],
    after: Callable[[TaskExecution], None] | None = None,
    on_saved: Callable[[TaskExecution], None] | None = None,
    tenant_id: str | None = None,
    owner_user_id: str | None = None,
    task: Any = None,
    request: Any = None,
    headers: dict | None = None,
) -> TaskExecution | None:
    """Open a sync session, upsert by celery_task_id, log on failure.

    Returns the upserted row, or ``None`` on failure or when deferred.
    ``on_saved`` runs after commit, including for deferred writes.

    ``tenant_id`` and ``owner_user_id`` (the message's) are written only when
    known, so a signal whose message carries neither never blanks a row already
    stamped.

    The task's tracking mode (:mod:`.tracking`) decides first whether this
    signal is recorded at all. When it is, the row also takes args, kwargs,
    queue, owner and resource from the message when ``defaults`` lack them, so
    a worker can create the row itself when the publisher never did.
    """
    name = defaults.get("task_name", "")
    mode = tracking_mode(task=task, request=request, headers=headers, name=name)
    app = getattr(task, "app", None) or current_app
    if not records_signal(mode, handler, defaults.get("status"), app=app):
        return None
    request = request if request is not None else getattr(task, "request", None)
    if request is not None:
        metadata = {}
        if getattr(request, "args", None) is not None:
            metadata["args"] = coerce_args_kwargs(request.args, None)[0]
        if getattr(request, "kwargs", None) is not None:
            metadata["kwargs"] = coerce_args_kwargs(None, request.kwargs)[1]
        delivery = getattr(request, "delivery_info", None) or {}
        if delivery.get("routing_key"):
            metadata["queue"] = delivery["routing_key"]
        defaults = {**metadata, **defaults}
        owner_user_id = owner_user_id or message_owner(request=request)
    defaults = {**message_resource(headers=headers, request=request), **defaults}
    if tenant_id:
        defaults = {**defaults, "tenant_id": tenant_id}
    if owner_user_id:
        defaults = {**defaults, "owner_user_id": owner_user_id}

    def write() -> TaskExecution | None:
        try:
            with sync_session() as session:
                row = upsert_by_celery_id(session, celery_task_id=celery_task_id, defaults=defaults)
                if after is not None:
                    after(row)
            if on_saved is not None:
                on_saved(row)
            return row
        except Exception:
            logger.exception("%s failed for task_id=%s", handler, celery_task_id)
            return None

    if defer_eager_sqlite_write(write, request=request):
        return None
    return write()
