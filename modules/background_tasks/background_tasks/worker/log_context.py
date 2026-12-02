"""ExecutionContext-backed log context for Celery tasks.

Workers run outside the HTTP request lifecycle. This module binds ``task_id``,
``task_name``, propagated ``correlation_id``, and scrubbed public context from
Celery signals onto :data:`simple_module_core.runtime.context.sm_context`, and
lets task code layer domain identifiers via :func:`bind_task_context`.
"""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any

from simple_module_core.runtime.context import (
    ContextSnapshot,
    Primitive,
    enter_execution_context,
    execution_context,
    exit_execution_context,
    reset_execution_context,
    sm_context,
)
from simple_module_core.runtime.correlation import correlation_id
from simple_module_core.runtime.memo import (
    enter_suspend_request_memo,
    exit_suspend_request_memo,
    reset_request_memo,
)
from simple_module_hosting.observability.logging import (
    RESERVED_LOG_RECORD_KEYS,
    scrub_public_context,
)

from background_tasks.executions.context_propagation import (
    extract_task_context,
    scrub_propagated_public,
)

_MAX_TASK_FIELD_CHARS = 512

# Immutable stacks keep overlapping UUIDs and nested eager executions isolated.
_signal_tokens: ContextVar[
    tuple[tuple[str, Token[ContextSnapshot], Token[str], Token[Any]], ...]
] = ContextVar("sm_log_signal_tokens", default=())


def get_log_context() -> dict[str, Any]:
    """Return a snapshot of every currently-bound public execution context key."""
    return dict(sm_context.public)


@contextmanager
def bind_task_context(**identifiers: Primitive) -> Generator[None]:
    """Layer primitive ``identifiers`` onto the active task's public execution context.

    Nests cleanly. Raises ``ValueError`` if any key collides with a stdlib
    :class:`LogRecord` attribute or a reserved authority key, or exceeds the
    public-bag key/byte caps; raises ``TypeError`` for non-primitive values.
    """
    collisions = identifiers.keys() & RESERVED_LOG_RECORD_KEYS
    if collisions:
        raise ValueError(
            f"Cannot bind log-context keys that collide with LogRecord "
            f"attributes: {sorted(collisions)}"
        )
    with execution_context(public=identifiers, inherit=True):
        yield


class LogContextFilter(logging.Filter):
    """Copy scrubbed public execution-context keys onto each :class:`LogRecord`.

    Attached via :func:`install_log_filter`; downstream formatters read
    ``record.task_id`` etc. when emitting the line. Never reads ``hidden``.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = sm_context.public
        if not ctx:
            return True
        record_dict = record.__dict__
        for key, value in scrub_public_context(ctx).items():
            # An explicit ``extra={key: ...}`` on the logger call wins.
            record_dict.setdefault(key, value)
        return True


def install_log_filter(logger: logging.Logger | None = None) -> LogContextFilter:
    """Attach a :class:`LogContextFilter` to ``logger`` (root if omitted). Idempotent."""
    target = logger if logger is not None else logging.getLogger()
    for existing in target.filters:
        if isinstance(existing, LogContextFilter):
            return existing
    log_filter = LogContextFilter()
    target.addFilter(log_filter)
    return log_filter


def signal_task_started(*, task_id: str | None, task_name: str | None, task: Any = None) -> None:
    """Bind ``task_id``, ``task_name``, and propagated context for a Celery task.

    Paired with :func:`signal_task_finished` via the postrun signal.
    """
    if not task_id:
        return
    eager = bool(getattr(getattr(task, "request", None), "is_eager", False))
    incoming_cid, incoming_public = extract_task_context(task) if task is not None else (None, {})
    task_fields: dict[str, Primitive] = {"task_id": str(task_id)[:_MAX_TASK_FIELD_CHARS]}
    if task_name is not None:
        task_fields["task_name"] = str(task_name)[:_MAX_TASK_FIELD_CHARS]
    source_public = incoming_public if incoming_public else (sm_context.public if eager else None)
    public = scrub_propagated_public(source_public, base=task_fields)
    cid = incoming_cid if incoming_cid is not None else (correlation_id.get("") if eager else "")
    cid_token = correlation_id.set(cid)
    memo_token = enter_suspend_request_memo()
    try:
        ctx_token = enter_execution_context(public=public, inherit=False)
    except BaseException:
        exit_suspend_request_memo(memo_token)
        correlation_id.reset(cid_token)
        raise
    _signal_tokens.set((*_signal_tokens.get(), (task_id, ctx_token, cid_token, memo_token)))


def signal_task_finished(*, task_id: str | None) -> None:
    """Reset the binding from :func:`signal_task_started`."""
    stack = _signal_tokens.get()
    ids = [entry[0] for entry in stack]
    if task_id not in ids:
        return
    depth = len(ids) - 1 - ids[::-1].index(task_id)
    _, ctx_token, cid_token, memo_token = stack[depth]
    _signal_tokens.set(stack[:depth])
    try:
        exit_execution_context(ctx_token)
    except ValueError:
        reset_execution_context()
    try:
        exit_suspend_request_memo(memo_token)
    except ValueError:
        reset_request_memo()
    try:
        correlation_id.reset(cid_token)
    except ValueError:
        correlation_id.set("")
