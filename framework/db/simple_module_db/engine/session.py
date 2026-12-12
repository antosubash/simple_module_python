"""Async engine and session factory management."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import event
from sqlalchemy.engine.url import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session
from sqlalchemy.pool import AsyncAdaptedQueuePool, StaticPool
from sqlalchemy.util import asbool

from simple_module_db.engine import engine_options
from simple_module_db.engine.callbacks import OnCommitCallback, register_on_commit
from simple_module_db.engine.provider import DatabaseProvider, detect_provider
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID

SESSION_FACTORY_KEY = "sm_session_factory"


class RequestSession(AsyncSession):
    """Async session with hooks for the request-owned transaction."""

    def on_commit(self, callback: OnCommitCallback) -> None:
        """Run ``callback`` after this request's next successful commit.

        Callbacks may be synchronous or asynchronous. They are discarded when
        the request rolls back or has no writes.
        """
        register_on_commit(self, callback)


@dataclass
class DatabaseState:
    """Holds all database state for a single application instance."""

    engine: AsyncEngine
    session_factory: async_sessionmaker[RequestSession]
    sync_session_class: type[Session] = field(repr=False, default=Session)
    audit_callback: Callable | None = field(default=None, repr=False)
    # Strict bulk auditing (#557): a bool, or a zero-arg callable read per
    # statement so a settings save applies without a restart. When true an
    # ``execution_options(sm_audit=False)`` write to an audited model raises.
    refuse_unaudited_dml: bool | Callable[[], bool] = field(default=False, repr=False)
    # Fail closed: a query on a MultiTenantMixin model with no tenant context
    # raises instead of reading every tenant. The host turns this on whenever
    # it runs with ``multi_tenant``; see ``simple_module_db.scoping.tenancy``.
    tenant_strict: bool = False
    # Where a non-strict write with no tenant bound (or inside ``all_tenants()``)
    # lands: the host's ``default_tenant``, else ``DEFAULT_TENANT_ID``.
    default_tenant_id: str = DEFAULT_TENANT_ID
    _listeners_registered: bool = field(default=False, repr=False)


def init_db(
    database_url: str,
    *,
    echo: bool = False,
    pool_size: int = 4,
    max_overflow: int = 6,
    pool_pre_ping: bool = True,
    pool_recycle: int = 1800,
    pool_timeout: int = 30,
    connect_timeout: int = 10,
    statement_timeout_ms: int = 0,
    idle_in_tx_timeout_ms: int = 0,
    idle_session_timeout_ms: int = 30_000,
    poolclass: type | None = None,
    sqlite_wal: bool = True,
    sqlite_busy_timeout_ms: int = 5000,
    sqlite_foreign_keys: bool = True,
    sqlite_begin_immediate: bool = True,
) -> DatabaseState:
    """Create an async engine and session factory.

    PostgreSQL pool settings are ignored with a custom pool class. Use
    NullPool in tests where event loops change between asyncpg sessions.

    The ``sqlite_*`` arguments configure PRAGMAs that the driver otherwise
    leaves at defaults that do not match the framework's promises (GH #339):

    * ``sqlite_wal`` — WAL journalling, so a reader no longer blocks a writer.
      Applied to **file** databases only: ``:memory:`` has no journal file, and
      a shared-cache in-memory DB rejects the change. Persistent on the file and
      idempotent, so re-opening an existing database is a no-op.
    * ``sqlite_busy_timeout_ms`` — explicit rather than inheriting the driver's
      undocumented 5 s, so lock contention is a tuned wait instead of an
      unexplained multi-second stall.
    * ``sqlite_foreign_keys`` — SQLite ships with FK enforcement **off**, which
      silently makes ``ondelete="RESTRICT"``/``CASCADE`` a no-op and lets SQLite
      and Postgres disagree about a delete that should have been refused.
    * ``sqlite_begin_immediate`` — disable pysqlite's implicit deferred ``BEGIN``
      and emit ``BEGIN IMMEDIATE`` on every SQLAlchemy transaction start on
      **file** databases (GH #1407), so a read-then-write transaction waits on
      ``busy_timeout`` instead of failing immediately with
      ``SQLITE_BUSY_SNAPSHOT`` when another writer commits between its first
      read and its first write. Skipped on ``:memory:`` / ``StaticPool`` engines,
      which share a single connection and cannot hit cross-connection lock
      upgrades.

    Returns a ``DatabaseState`` that should be stored on ``app.state.db``.
    """
    provider = detect_provider(database_url)

    if not pool_pre_ping or poolclass is not None:
        idle_session_timeout_ms = 0  # Only pre-ping can replace a stale pooled connection.
    connect_args = engine_options.connect_args(
        database_url,
        connect_timeout=connect_timeout,
        statement_timeout_ms=statement_timeout_ms,
        idle_in_tx_timeout_ms=idle_in_tx_timeout_ms,
        idle_session_timeout_ms=idle_session_timeout_ms,
    )
    engine_kwargs: dict = {"echo": echo, "connect_args": connect_args}
    if poolclass is not None:
        engine_kwargs["poolclass"] = poolclass
    if provider == DatabaseProvider.SQLITE:
        connect_args["check_same_thread"] = False
        # SQLAlchemy infers StaticPool from ``mode=memory`` even when ``uri=true``
        # is absent and sqlite3 opens a real disk file. Keep a file pool unless
        # the caller explicitly supplied ``poolclass``.
        if poolclass is None and _sqlite_url_flags(database_url)[0]:
            parsed_url = make_url(database_url)
            if parsed_url.query.get("mode") == "memory":
                engine_kwargs["poolclass"] = AsyncAdaptedQueuePool
    elif poolclass is None:
        engine_kwargs.update(
            pool_timeout=pool_timeout,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=pool_pre_ping,
            pool_use_lifo=bool(idle_session_timeout_ms),
            pool_recycle=pool_recycle,
        )

    engine = create_async_engine(database_url, **engine_kwargs)
    if provider == DatabaseProvider.SQLITE:
        _configure_sqlite(
            engine,
            database_url,
            wal=sqlite_wal,
            busy_timeout_ms=sqlite_busy_timeout_ms,
            foreign_keys=sqlite_foreign_keys,
            begin_immediate=sqlite_begin_immediate,
        )
    elif idle_session_timeout_ms:
        event.listen(engine.sync_engine, "checkin", engine_options.release_periodic_connection)
    # Scoped Session subclass so event listeners only fire for this engine's sessions
    scoped_session_class = type("ScopedSession", (Session,), {})
    session_factory = async_sessionmaker(
        engine,
        class_=RequestSession,
        expire_on_commit=False,
        sync_session_class=scoped_session_class,
    )

    session_factory.configure(info={SESSION_FACTORY_KEY: session_factory})

    return DatabaseState(engine, session_factory, scoped_session_class)


def _sqlite_uri_bool(value: str | None) -> bool:
    if not value:
        return False
    low = value.lower()
    return low in ("true", "yes", "on") or (low.isdigit() and int(low) != 0)


def _sqlite_url_flags(database_url: str) -> tuple[bool, bool, bool]:
    """Return ``(is_file, is_read_only, is_shared_cache)`` using pysqlite URI rules."""
    parsed = make_url(database_url)
    db_path = parsed.database or ""
    if not db_path or db_path == ":memory:":
        return False, False, False
    raw_uri = parsed.query.get("uri", False)
    uri_mode = bool(asbool(raw_uri[-1] if isinstance(raw_uri, tuple) else raw_uri))
    if not (uri_mode and db_path.startswith("file:")):
        return True, False, False

    def _param(key: str) -> str | None:
        val = parsed.query.get(key)
        return val[0] if isinstance(val, tuple) and val else (val if isinstance(val, str) else None)

    mode = _param("mode")
    if db_path == "file::memory:" or mode == "memory":
        return False, False, False
    is_read_only = mode == "ro" or _sqlite_uri_bool(_param("immutable"))
    return True, is_read_only, _param("cache") == "shared"


def _ensure_wal(cursor, timeout_ms: int = 5000) -> None:
    """Switch the file to WAL unless it already is.

    Switching needs an exclusive lock, and SQLite fails it with "database is
    locked" at once, without waiting out ``busy_timeout``, when another
    connection holds a lock. That happens when two connections open a fresh
    file together. So read the mode first (WAL persists in the file, so later
    connections skip the switch), and retry a lost switch until the winner has
    finished or ``timeout_ms`` has passed. On aiosqlite the sleep blocks the
    event loop, but only while a fresh file is being switched.
    """
    deadline = time.monotonic() + timeout_ms / 1000
    while _journal_mode(cursor) != "wal":
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def _journal_mode(cursor) -> str:
    # The aiosqlite adapter's ``execute`` returns None, so fetch from the cursor.
    cursor.execute("PRAGMA journal_mode")
    return cursor.fetchone()[0].lower()


def _configure_sqlite(
    engine: AsyncEngine,
    database_url: str,
    *,
    wal: bool,
    busy_timeout_ms: int,
    foreign_keys: bool,
    begin_immediate: bool = True,
) -> None:
    """Apply per-connection PRAGMAs and transaction semantics to SQLite connections.

    Registered on the *sync* engine's ``connect`` event — the async engine is a
    facade, and ``connect`` fires on the DBAPI connection underneath it. All
    three PRAGMAs must be re-issued per connection except ``journal_mode``,
    which is a property of the file (see :func:`_ensure_wal`).

    When ``begin_immediate`` is enabled (the default, GH #1407), follows
    SQLAlchemy's explicit-transaction recipe for pysqlite/aiosqlite: sets
    ``dbapi_connection.isolation_level = None`` and emits ``BEGIN IMMEDIATE`` on
    every ``begin`` event. That acquires the write lock up front (honoring
    ``busy_timeout``) so a read-then-write transaction never has to upgrade a
    stale deferred snapshot (which fails immediately with ``SQLITE_BUSY_SNAPSHOT``)
    and also guarantees a real transaction is open before any outermost SAVEPOINT
    (GH #350). When disabled, falls back to the ``savepoint`` listener so
    outermost SAVEPOINTs still do not auto-commit on RELEASE.
    """
    is_file, is_read_only, is_shared_cache = _sqlite_url_flags(database_url)
    apply_wal = wal and is_file and not is_read_only
    apply_begin_immediate = (
        begin_immediate
        and is_file
        and not is_read_only
        and not is_shared_cache
        and not isinstance(engine.pool, StaticPool)
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        if apply_begin_immediate:
            dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        try:
            if foreign_keys:
                cursor.execute("PRAGMA foreign_keys=ON")
            if busy_timeout_ms is not None:
                cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
            if apply_wal:
                _ensure_wal(cursor, busy_timeout_ms or 0)
        finally:
            cursor.close()

    if apply_begin_immediate:

        @event.listens_for(engine.sync_engine, "begin")
        def _begin_immediate(conn) -> None:
            level = conn.get_execution_options().get("isolation_level")
            if isinstance(level, str) and level.strip().upper() == "AUTOCOMMIT":
                return
            conn.exec_driver_sql("BEGIN IMMEDIATE")

    else:

        @event.listens_for(engine.sync_engine, "savepoint")
        def _begin_before_outermost_savepoint(conn, _name) -> None:
            # pysqlite only emits BEGIN lazily before DML, so a SAVEPOINT that is
            # the first statement would *start* the transaction and its RELEASE
            # would COMMIT it, leaving the outer rollback nothing to undo (GH #350).
            # Open the transaction ourselves, only in that case.
            if not getattr(conn.connection.driver_connection, "in_transaction", False):
                conn.exec_driver_sql("BEGIN")
