"""Celery target resolution and bounded broker publish helpers for after-commit.

Split out of :mod:`background_tasks.executions.after_commit` so that module
stays focused on transaction/savepoint callbacks.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any


class LazyCurrentApp:
    """``celery.current_app``, imported on first use so importing after_commit stays light."""

    def __getattr__(self, name: str) -> Any:
        from celery import current_app as _current_app

        return getattr(_current_app, name)


def _unwrap_proxy(obj: Any) -> Any:
    """Resolve a Celery ``Proxy`` (e.g. ``@shared_task`` or ``current_app``) on this thread."""
    from celery.local import Proxy

    if isinstance(obj, Proxy):
        return obj._get_current_object()
    return obj


def _resolve_current_app(current_app_ref: Any) -> Any:
    """Capture the concrete Celery app for the calling thread."""
    if isinstance(current_app_ref, LazyCurrentApp):
        from celery import current_app as _celery_current_app

        return _unwrap_proxy(_celery_current_app)
    return _unwrap_proxy(current_app_ref)


def resolve_publish_target(task: Any, *, current_app_ref: Any) -> tuple[Any, Any]:
    """Resolve *task* and its effective Celery app on the calling thread (#1401, #1419).

    Non-eager publishes run on ``_publish_executor``, where Celery's thread-local
    ``current_app`` would otherwise evaluate to the process default app.
    Unwrapping ``@shared_task`` proxies and capturing the effective Celery app
    here — without rebuilding ``Signature``/canvas objects or mutating child
    bindings/options — lets the publisher bind that app via
    :func:`use_current_app` during dispatch.
    """
    if isinstance(task, str):
        return task, _resolve_current_app(current_app_ref)

    resolved_task = _unwrap_proxy(task)

    from celery.canvas import Signature

    if isinstance(resolved_task, Signature):
        task_type = getattr(resolved_task, "_type", None)
        if task_type is not None:
            concrete_type = _unwrap_proxy(task_type)
            type_app = _unwrap_proxy(getattr(concrete_type, "app", None))
            if type_app is not None:
                return resolved_task, type_app
        celery_app = _unwrap_proxy(resolved_task.app)
        # Celery caches ``_apply_async`` on a Signature after first dispatch,
        # pinning it to that prior app's ``send_task`` even when reused under a
        # different current app. Cloning an unbound signature clears that cache.
        if (
            getattr(resolved_task, "_app", None) is None
            and "_apply_async" in resolved_task.__dict__
        ):
            resolved_task = resolved_task.clone()
        return resolved_task, celery_app

    return resolved_task, _unwrap_proxy(getattr(resolved_task, "app", None))


@contextmanager
def use_current_app(celery_app: Any) -> Generator[None]:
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


def is_non_eager_celery(celery_app: Any) -> bool:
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


def publish_bounded(
    celery_app: Any,
    task: Any,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    task_id: str,
    timeout: float,
) -> None:
    """Publish *task* on a bounded broker connection with *celery_app* bound as current."""
    opts = _bounded_transport_options(celery_app, timeout)
    with (
        use_current_app(celery_app),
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
