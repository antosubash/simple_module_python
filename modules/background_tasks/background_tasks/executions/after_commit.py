"""Publish to the broker only once the transaction that justifies it commits.

A task enqueued inside a transaction races that transaction: the worker can
pick the message up before the row it refers to is visible (eager mode runs
it *inside* ``send_task``), and if the commit then fails the task is already
queued against nothing. Both are fixed the same way — hold the publish until
the commit has landed, and drop it if the transaction rolls back (GH #452).

Two delivery paths, picked per session:

- **A request's session** (``get_db``) — the publish goes through
  :meth:`~simple_module_db.RequestSession.on_commit`, which the framework runs
  after the request's commit and before the response is sent, and discards on
  rollback or commit failure.
- **Any other session** — a worker's sync session, a CLI script's own
  ``async with session.begin()`` — has nobody to run ``on_commit`` callbacks,
  so the publish hangs off SQLAlchemy's ``after_commit`` event instead and is
  dropped when its savepoint or the outermost transaction rolls back.

The broker id is reserved up front and returned, so the caller can write it
onto its own row in the same transaction: the row names the task before the
task exists, never the other way round.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any

from simple_module_db import RequestSession, bind_current_tenant, mark_written
from simple_module_db.engine.callbacks import open_savepoints
from simple_module_db.engine.transaction import SESSION_START_KEY
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from background_tasks.executions.context_propagation import bind_current_context


class _LazyCurrentApp:
    """``celery.current_app``, imported on first use so importing this module stays light."""

    def __getattr__(self, name: str) -> Any:
        from celery import current_app as _current_app

        return getattr(_current_app, name)


current_app: Any = _LazyCurrentApp()

logger = logging.getLogger(__name__)

type Publish = Callable[[], object]

_PENDING_KEY = "background_tasks_after_commit"
_HOOKED_KEY = "background_tasks_after_commit_hooked"
# Upper bound for best-effort broker publish after commit (#1288).
PUBLISH_TIMEOUT_SECONDS = 2.0
_PUBLISH_WORKERS = 4
_PUBLISH_MAX_INFLIGHT = 8
_publish_executor = ThreadPoolExecutor(
    max_workers=_PUBLISH_WORKERS, thread_name_prefix="celery-publish"
)
_publish_slots = threading.Semaphore(_PUBLISH_MAX_INFLIGHT)
_bg_publish_tasks: set[asyncio.Task[None]] = set()


def _unwrap_proxy(obj: Any) -> Any:
    """Resolve a Celery ``Proxy`` (e.g. ``@shared_task`` or ``current_app``) on this thread."""
    from celery.local import Proxy

    if isinstance(obj, Proxy):
        return obj._get_current_object()
    return obj


def _resolve_current_app() -> Any:
    """Capture the concrete Celery app for the calling thread."""
    if isinstance(current_app, _LazyCurrentApp):
        from celery import current_app as _celery_current_app

        return _unwrap_proxy(_celery_current_app)
    return _unwrap_proxy(current_app)


def _resolve_publish_target(task: Any) -> tuple[Any, Any]:
    """Resolve *task* and its Celery app on the calling thread (#1401, #1419).

    Non-eager publishes run on ``_publish_executor``, where Celery's thread-local
    ``current_app`` would otherwise evaluate to the unconfigured default app.
    Unwrapping ``@shared_task`` proxies and binding unbound ``Signature``s here
    pins the publish to the caller's configured app.
    """
    if isinstance(task, str):
        return task, _resolve_current_app()

    resolved_task = _unwrap_proxy(task)

    from celery.canvas import Signature
    from celery.local import Proxy

    if isinstance(resolved_task, Signature):
        bound_app = getattr(resolved_task, "_app", None)
        if bound_app is None or isinstance(bound_app, Proxy):
            celery_app = _resolve_current_app() if bound_app is None else _unwrap_proxy(bound_app)
            if celery_app is not None:
                resolved_task = Signature.from_dict(dict(resolved_task), app=celery_app)
            return resolved_task, celery_app
        return resolved_task, bound_app

    return resolved_task, _unwrap_proxy(getattr(resolved_task, "app", None))


@contextmanager
def _use_current_app(celery_app: Any) -> Generator[None]:
    """Temporarily bind *celery_app* as this thread's current app during publish."""
    from celery import Celery, _state

    if not isinstance(celery_app, Celery):
        yield
        return
    previous = _state._tls.current_app
    celery_app.set_current()
    try:
        yield
    finally:
        _state._set_current_app(previous)


def _is_non_eager_celery(celery_app: Any) -> bool:
    """True for a real Celery app publishing to a broker (not eager / mock)."""
    conf = getattr(celery_app, "conf", None)
    eager = getattr(conf, "task_always_eager", None)
    return (
        isinstance(eager, bool)
        and not eager
        and callable(getattr(celery_app, "connection_for_write", None))
    )


def _bounded_transport_options(celery_app: Any, timeout: float) -> dict[str, Any]:
    conf = getattr(celery_app, "conf", None)
    existing = getattr(conf, "broker_transport_options", None)
    opts: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    opts["max_retries"] = 0
    broker_url = getattr(conf, "broker_url", None) or ""
    if isinstance(broker_url, str) and broker_url.startswith(("redis://", "rediss://")):
        opts["socket_connect_timeout"] = min(
            float(opts.get("socket_connect_timeout", timeout)), timeout
        )
        opts["socket_timeout"] = min(float(opts.get("socket_timeout", timeout)), timeout)
    return opts


def _publish_bounded(
    celery_app: Any,
    task: Any,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    task_id: str,
    timeout: float,
) -> None:
    opts = _bounded_transport_options(celery_app, timeout)
    with (
        _use_current_app(celery_app),
        celery_app.connection_for_write(connect_timeout=timeout, transport_options=opts) as conn,
    ):
        if isinstance(task, str):
            celery_app.send_task(
                task,
                args=list(args),
                kwargs=kwargs,
                task_id=task_id,
                connection=conn,
                retry=False,
                ignore_result=True,
            )
        else:
            task.apply_async(
                args=args,
                kwargs=kwargs,
                task_id=task_id,
                connection=conn,
                retry=False,
                ignore_result=True,
            )


def _run_batch_guarded(batch: Sequence[Publish]) -> None:
    try:
        _run_all(batch)
    finally:
        _publish_slots.release()


async def _offload_batch(batch: Sequence[Publish], timeout: float | None) -> None:
    """Run ``batch`` on the dedicated publisher pool with bounded admission."""
    if not _publish_slots.acquire(blocking=False):
        logger.warning("background_tasks.after_commit.publish_saturated count=%d", len(batch))
        return
    loop = asyncio.get_running_loop()
    try:
        fut = loop.run_in_executor(_publish_executor, _run_batch_guarded, batch)
    except Exception:
        _publish_slots.release()
        raise
    if timeout is None:
        await fut
        return
    try:
        await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
    except TimeoutError:
        logger.warning(
            "background_tasks.after_commit.publish_timed_out timeout=%s count=%d",
            timeout,
            len(batch),
        )


def enqueue_after_commit(db: AsyncSession | Session, task: Any, *args: Any, **kwargs: Any) -> str:
    """Send *task* once *db*'s transaction commits; never if it rolls back.

    Delivery is at-most-once: publish intent exists only in memory. Broker
    failure after commit is logged without retry; a process exit between commit
    and publish also loses the job. For must-run work use the event bus's
    ``publish_durable(event, db)`` transactional outbox with a durable handler.

    *task* is a Celery task (``send_receipt``), a signature
    (``send_receipt.s().set(queue="mail")``, for routing options), or a
    registered task name. ``*args`` / ``**kwargs`` are the task's own
    arguments. Returns the Celery task id the message will carry.

    Publishes as the tenant bound *now*, so a task enqueued in a request runs
    for that request's tenant even when the commit happens elsewhere.
    """
    task_id = str(uuid.uuid4())
    resolved_task, celery_app = _resolve_publish_target(task)
    non_eager = _is_non_eager_celery(celery_app)

    def publish() -> None:
        if non_eager:
            _publish_bounded(
                celery_app, resolved_task, args, kwargs, task_id, PUBLISH_TIMEOUT_SECONDS
            )
        elif isinstance(resolved_task, str):
            celery_app.send_task(resolved_task, args=list(args), kwargs=kwargs, task_id=task_id)
        else:
            resolved_task.apply_async(args=args, kwargs=kwargs, task_id=task_id)

    after_commit(
        db,
        [bind_current_tenant(bind_current_context(publish))],
        offload=non_eager,
        timeout=PUBLISH_TIMEOUT_SECONDS if non_eager else None,
    )
    return task_id


def after_commit(
    db: AsyncSession | Session,
    publishes: Sequence[Publish],
    *,
    offload: bool = False,
    timeout: float | None = None,
) -> None:
    """Run each of *publishes* after *db* commits, in order. Internal.

    *offload* sends the batch to a dedicated publisher thread pool: kombu
    publishes block, and running them on the event loop stalls every other
    request. Left off for eager publishes so Celery's eager mode — which runs
    the task body inside the publish — stays on the loop's thread. When
    *timeout* is set alongside *offload*, the caller waits at most *timeout*
    seconds before logging a warning and returning. One failed publish is
    logged and does not stop the rest: the rows are already committed.
    """
    batch = list(publishes)
    if isinstance(db, RequestSession) and SESSION_START_KEY in db.info:
        # A request that wrote nothing else is rolled back and its ``on_commit``
        # callbacks discarded, which would drop this publish silently. Queueing a
        # task is itself work that must survive to the commit.
        mark_written(db)
        if offload:
            db.on_commit(lambda: _offload_batch(batch, timeout))
        else:
            db.on_commit(lambda: _run_all(batch))
        return
    sync = db.sync_session if isinstance(db, AsyncSession) else db
    savepoints = open_savepoints(sync)
    sync.info.setdefault(_PENDING_KEY, []).extend(
        (savepoints, publish, offload, timeout) for publish in batch
    )
    _hook(sync)


def _run_all(batch: Sequence[Publish]) -> None:
    for publish in batch:
        try:
            publish()
        except Exception:
            logger.warning("background_tasks.after_commit.publish_failed", exc_info=True)


def _dispatch_unmanaged(entries: Sequence[tuple[Any, Publish, bool, float | None]]) -> None:
    inline = [pub for _, pub, offload, _ in entries if not offload]
    offloaded = [(pub, timeout) for _, pub, offload, timeout in entries if offload]
    if inline:
        _run_all(inline)
    if not offloaded:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _run_all([pub for pub, _ in offloaded])
        return
    timeouts = [t for _, t in offloaded if t is not None]
    bound = min(timeouts) if timeouts else None
    task = loop.create_task(  # noqa: RUF006 — tracked in _bg_publish_tasks
        _offload_batch([pub for pub, _ in offloaded], bound)
    )
    _bg_publish_tasks.add(task)
    task.add_done_callback(_bg_publish_tasks.discard)


def _hook(session: Session) -> None:
    """Attach the commit/rollback listeners to *session* once."""
    if session.info.get(_HOOKED_KEY):
        return
    session.info[_HOOKED_KEY] = True

    def on_commit(sess: Session) -> None:
        if not sess.in_nested_transaction():
            _dispatch_unmanaged(sess.info.pop(_PENDING_KEY, []))

    def on_rollback(sess: Session, transaction: SessionTransaction) -> None:
        if transaction.nested and _PENDING_KEY in sess.info:
            sess.info[_PENDING_KEY] = [
                entry for entry in sess.info[_PENDING_KEY] if transaction not in entry[0]
            ]

    def on_end(sess: Session, transaction: SessionTransaction) -> None:
        # ``after_commit`` already took the batch on the commit path; anything
        # still queued when the outermost transaction ends was rolled back.
        if transaction.parent is None:
            sess.info.pop(_PENDING_KEY, None)

    event.listen(session, "after_commit", on_commit)
    event.listen(session, "after_soft_rollback", on_rollback)
    event.listen(session, "after_transaction_end", on_end)


__all__ = ["enqueue_after_commit"]
