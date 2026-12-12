"""Short-lived durable transactions, independent of the request unit of work."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import StaticPool

from simple_module_db.engine.callbacks import discard_on_commit_callbacks, run_on_commit_callbacks
from simple_module_db.engine.session import SESSION_FACTORY_KEY, RequestSession


@asynccontextmanager
async def independent_session(source: Any) -> AsyncGenerator[RequestSession]:
    """Commit an independent session on success; roll back and re-raise on error.

    Accept an app or session factory. An existing session can also supply its
    framework session factory; its pending work is never transferred.
    Request code may use this for a deliberate durable checkpoint, whose writes
    must survive a later request failure. The new session cannot see pending
    request writes. Keep checkpoints short and avoid holding a write transaction
    on the same database while opening one (especially on SQLite).

    Post-commit callbacks run in registration order after the commit succeeds.
    The session closes on every exit, including cancellation.
    """
    if isinstance(source, async_sessionmaker):
        factory = source
    elif isinstance(source, AsyncSession):
        try:
            factory = source.info[SESSION_FACTORY_KEY]
        except KeyError:
            raise TypeError(
                "independent_session(session) needs a session opened by the framework's "
                "session factory; pass the app or the async_sessionmaker instead"
            ) from None
    else:
        factory = source.state.sm.db.session_factory
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except BaseException as exc:
            discard_on_commit_callbacks(session)
            # Closing the session handles cancellation without masking it with
            # another cancellable await; ordinary failures roll back explicitly.
            if isinstance(exc, Exception):
                await session.rollback()
            raise
        await run_on_commit_callbacks(session)


@asynccontextmanager
async def committed_read_session(source: Any) -> AsyncGenerator[RequestSession]:
    """Open a side session for reads without acquiring SQLite's writer lock up front.

    Callers must issue reads only: on pooled engines (file SQLite, Postgres),
    this sets ``isolation_level="AUTOCOMMIT"`` so SQLite's ``BEGIN IMMEDIATE``
    hook is bypassed at transaction start, which also means any flushed write
    would become durable immediately. Accepts a FastAPI app or
    :class:`DatabaseState`. On ``StaticPool`` (in-memory SQLite), leaves
    ``isolation_level`` untouched because changing pysqlite's
    ``isolation_level`` to ``None`` on a shared physical connection implicitly
    commits any active transaction held by the caller. Callers that already hold
    an active request session should read through that session on ``StaticPool``
    instead of opening a nested side session on the shared connection.
    """
    db_state = source if hasattr(source, "session_factory") else source.state.sm.db
    engine = getattr(db_state, "engine", None)
    factory = db_state.session_factory
    if isinstance(factory, async_sessionmaker):
        # Use the factory's actual bind (tests and hosts may replace the factory).
        bind = factory.kw.get("bind")
        if isinstance(bind, AsyncEngine) and bind.dialect.name == "postgresql":
            # Share the pool, but defer checkout until the first statement.
            async with factory(
                bind=bind.execution_options(isolation_level="AUTOCOMMIT")
            ) as session:
                yield session
            return
    async with factory() as session:
        if engine is not None and not isinstance(engine.pool, StaticPool):
            await session.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        yield session
