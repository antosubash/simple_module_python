"""Commit the request's unit of work before the response leaves the server.

``get_db`` is a FastAPI ``yield`` dependency, and FastAPI runs a yield
dependency's exit code *after* the response has been delivered. Committing
there means a client that creates a row and immediately references it by id in
a second request loses the race: the create's ``201`` reaches the client before
the create's commit runs, so the follow-up request opens a fresh session, finds
nothing, and 404s. It is deterministic rather than flaky — the follow-up
request reliably beats the post-response commit — which is why a seed script
publishes 0 pages on its first pass and all of them on a second, identical one.
See GH #257.

This module moves the commit to the last point that is still *inside* the
request: the ASGI ``http.response.start`` message. Nothing has reached the
client yet, so a failure there can still become a 500, and every caller —
seeds, provisioning scripts, integration tests, single-run k8s jobs — gets the
guarantee without changing a line of endpoint code.

A session's pending work is finalized once. Whichever runs first wins and the
other becomes a no-op (``finalize_session`` re-arms for later writes), so the
framework stays correct when the middleware is absent (a bare ``get_db``, a
WebSocket, a test calling the dependency directly) and on the error path, where
FastAPI unwinds the dependency — rolling it back — *before* the error response
is sent.
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
from collections.abc import AsyncGenerator, MutableMapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import Session

from simple_module_db.engine.callbacks import (
    discard_on_commit_callbacks,
    run_on_commit_callbacks,
)
from simple_module_db.engine.writes import (
    SESSION_HAS_WRITES_KEY,
    clear_written,
    has_transaction_writes,
)

logger = logging.getLogger("simple_module.db")

REQUEST_SESSIONS_KEY = "sm_db_sessions"
"""Key under ASGI ``scope["state"]`` holding the sessions opened this request."""

SESSION_START_KEY = "sm_db_started_at"
"""``session.info`` key carrying the perf-counter reading taken at open."""

_FINALIZED_KEY = "sm_db_finalized"

_INTERNAL_ERROR_BODY = json.dumps({"detail": "Internal Server Error"}).encode()


class _ResponseAbortedError(Exception):
    """Unwind the original response before replacing it after commit failure."""


def _close_read_only_transaction(session: Session) -> None:
    # Transaction.close rolls back and releases connections without expiring ORM state.
    while transaction := session.get_nested_transaction() or session.get_transaction():
        transaction.close()


@contextlib.asynccontextmanager
async def postgres_read(session: AsyncSession) -> AsyncGenerator[bool]:
    """Release a fresh PostgreSQL read before CPU work, keeping loaded attributes.

    Only wrap buffered SELECTs. Yield whether this scope owns the transaction.
    Never finalize writes or take over caller-owned transactions or connections.
    """
    owns_read = (
        not session.in_transaction()
        and isinstance(session.bind, AsyncEngine)
        and session.bind.dialect.name == "postgresql"
    )
    try:
        yield owns_read
    finally:
        if owns_read and not has_transaction_writes(session):
            await session.run_sync(_close_read_only_transaction)


def _elapsed_ms(session: AsyncSession) -> float:
    start = session.info.get(SESSION_START_KEY)
    return round((time.perf_counter() - start) * 1000, 2) if start else 0.0


def _has_pending(session: AsyncSession) -> bool:
    """Whether ``session`` holds work that still needs committing.

    ``has_writes`` is stamped by flushes and session DML (see ``writes``) and survives the flush
    emptying ``session.new``/``.dirty``/``.deleted`` — the raw collections alone
    would report a flushed-but-uncommitted write as read-only.
    """
    return bool(
        session.info.get(SESSION_HAS_WRITES_KEY) or session.new or session.dirty or session.deleted
    )


def _settle(session: AsyncSession) -> None:
    """Mark the session finalized and clear the pending-write marker.

    Clearing matters: the marker is sticky, so without this a later finalize
    would try to re-commit a session whose work has already landed.
    """
    session.info[_FINALIZED_KEY] = True
    clear_written(session)


async def finalize_session(session: AsyncSession) -> None:
    """Commit ``session`` if it has pending writes, else roll it back.

    Safe to call more than once, and deliberately **re-armable** rather than
    one-shot. Work can still be done after the response has started — Starlette
    runs ``BackgroundTasks`` once the body is sent, and a ``StreamingResponse``
    writes its body after ``http.response.start`` — and both share this request's
    session. A one-shot claim would let the middleware's commit consume the
    session and then silently drop those later writes: they would flush and
    never commit. So each call commits whatever is pending *at that moment*, and
    ``get_db``'s exit code still runs afterwards to catch the rest.

    Read-only handlers close their transaction, rolling back and releasing the
    connection without expiring loaded objects needed by streams or tasks.
    A later read starts another transaction, even if no writes are pending.

    On commit failure the session is rolled back before the error propagates,
    so the caller never has to reason about a half-finalized session.
    """
    if not _has_pending(session):
        if session.info.get(_FINALIZED_KEY) and not session.in_transaction():
            return
        _settle(session)
        discard_on_commit_callbacks(session)
        await session.run_sync(_close_read_only_transaction)
        logger.debug(
            "db.session.read_only",
            extra={"operation": "read_only_rollback", "db_duration_ms": _elapsed_ms(session)},
        )
        return
    try:
        await session.commit()
    except Exception:
        discard_on_commit_callbacks(session)
        await session.rollback()
        raise
    finally:
        # Settled either way: a failed commit must not be retried by the
        # fallback finalize in get_db's exit code.
        _settle(session)
    logger.info(
        "db.session.commit",
        extra={"operation": "commit", "db_duration_ms": _elapsed_ms(session)},
    )
    await run_on_commit_callbacks(session)


async def rollback_session(session: AsyncSession) -> None:
    """Roll ``session`` back and drop its pending work. Idempotent."""
    discard_on_commit_callbacks(session)
    has_pending = _has_pending(session)
    if session.info.get(_FINALIZED_KEY) and not has_pending and not session.in_transaction():
        return
    _settle(session)
    await session.rollback()
    logger.log(
        logging.WARNING if has_pending else logging.DEBUG,
        "db.session.rollback",
        extra={"operation": "rollback", "db_duration_ms": _elapsed_ms(session)},
    )


def register_request_session(scope: MutableMapping[str, Any], session: AsyncSession) -> None:
    """Enlist ``session`` for commit-before-response, if the middleware is installed.

    A no-op when it isn't: ``get_db`` still commits in its own exit code, just
    later. That keeps the dependency usable on its own — in a WebSocket handler,
    a background task, or a test that never builds the middleware stack.
    """
    sessions = scope.get("state", {}).get(REQUEST_SESSIONS_KEY)
    if sessions is None:
        return
    sessions.append(session)


class CommitBeforeResponseMiddleware:
    """Finalize this request's DB sessions before the response is transmitted.

    Pure ASGI rather than ``BaseHTTPMiddleware`` because the hook point is the
    ``send`` channel, not the response object: intercepting
    ``http.response.start`` is what lets the commit land before any byte is
    written, and lets a commit failure still be turned into a 500.

    Install this **innermost** (add it first — Starlette's ``add_middleware`` is
    LIFO) so its wrapper is the first to see the response and the commit happens
    as early as possible.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        sessions: list[AsyncSession] = []
        scope.setdefault("state", {})[REQUEST_SESSIONS_KEY] = sessions

        aborted = False

        async def send_wrapper(message) -> None:
            nonlocal aborted
            if aborted:
                # Inner code swallowed the abort and kept sending (an error
                # handler's own response, more body): refuse it again.
                raise _ResponseAbortedError
            if message["type"] == "http.response.start" and sessions:
                try:
                    # A request normally has exactly one session (FastAPI caches
                    # the dependency). With several — Depends(get_db,
                    # use_cache=False) — a failure part-way leaves the earlier
                    # commits durable while the client sees a 500. There is no
                    # cross-session atomicity to recover here short of two-phase
                    # commit; the log line below is what makes it diagnosable.
                    for session in sessions:
                        await finalize_session(session)
                except Exception:
                    logger.exception(
                        "db.session.commit_failed", extra={"operation": "commit_failed"}
                    )
                    aborted = True
                    raise _ResponseAbortedError from None
            await send(message)

        # ``suppress`` also strips the signal out of the ExceptionGroup a
        # StreamingResponse may wrap it in (Python 3.12+).
        with contextlib.suppress(_ResponseAbortedError):
            await self.app(scope, receive, send_wrapper)
        # Checked after a normal return too: an inner ``except Exception`` or a
        # yield-dependency teardown can swallow the signal, leaving no response.
        if aborted:
            await _send_internal_error(send)


async def _send_internal_error(send) -> None:
    """Replace the not-yet-sent response with a 500.

    Reachable only from ``http.response.start``, so nothing has been written
    and this cannot collide with a partially-sent response.
    """
    await send(
        {
            "type": "http.response.start",
            "status": 500,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(_INTERNAL_ERROR_BODY)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": _INTERNAL_ERROR_BODY})
