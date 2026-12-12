"""Sync SQLAlchemy session factory for Celery signal handlers.

Celery signals are called synchronously from inside the worker / web-process
hot path. Building an event-loop just to await a query is both ugly and
deadlock-prone (web-process signals can fire from inside an already-running
loop). We instead maintain a second, sync engine pointed at the same DB URL
and borrow a short-lived session from it whenever a signal fires.

The engine is lazily built on first use and process-global. It's cheap —
SQLAlchemy's connection pool is per-process so the signal path reuses
connections after the first signal.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Generator
from contextlib import contextmanager

from celery.signals import worker_process_init
from simple_module_db import DEFAULT_TENANT_ID
from simple_module_db.auditing.audit_sinks import discover_audit_callback
from simple_module_db.engine.engine_options import connect_args
from simple_module_db.engine.provider import DatabaseProvider, detect_provider
from simple_module_db.models.listeners import attach_session_listeners
from simple_module_db.scoping.query_filter import EngineTenancy, bind_engine_policy
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlmodel import SQLModel

logger = logging.getLogger(__name__)

_engine: Engine | None = None
# PID that built ``_engine``. A prefork Celery child inherits the parent's
# engine (and its sockets) across fork(); using them would interleave two
# processes on one Postgres connection.
_engine_pid: int | None = None
_session_factory: sessionmaker[Session] | None = None
_url_override: str | None = None
_database_options: dict[str, int] = {}
_tenant_strict: bool = False
_default_tenant: str | None = None


class WorkerTenancy(SQLModel, frozen=True):
    """Snapshot of the host tenancy configured for this worker (#685)."""

    multi_tenant: bool
    default_tenant: str | None


def worker_tenancy() -> WorkerTenancy | None:
    """Return configured tenancy, or ``None`` when no database URL is pinned."""
    if _url_override is None:
        return None
    return WorkerTenancy(multi_tenant=_tenant_strict, default_tenant=_default_tenant)


class WorkerSession(Session):
    """This engine's own session class, so the entity listeners attached to it
    never double up with a ``DatabaseState``'s (each state has its own
    ``Session`` subclass; listeners on the base class would fire for both)."""


def _sync_url(async_url: str) -> str:
    """Convert an async SQLAlchemy URL to its sync driver equivalent.

    Mirrors ``host/migrations/env.py`` so signals use the same URL shape
    Alembic does.
    """
    return async_url.replace("+aiosqlite", "").replace("+asyncpg", "+psycopg2")


def set_database_url(
    url: str | None, *, tenant_strict: bool = False, default_tenant: str | None = None
) -> None:
    """Pin the URL used to build the sync engine.

    The web process loads ``.env`` via pydantic-settings, but those values
    never land in ``os.environ`` — so reading ``SM_DATABASE_URL`` directly
    from the env can silently drop us back to the SQLite default while the
    rest of the app uses Postgres. ``BackgroundTasksModule.on_startup``
    calls this with the resolved ``settings.database_url`` so signals use
    the same DB the app is on. Pass ``None`` to clear the override (used in
    tests + on shutdown).

    ``tenant_strict`` mirrors the host's ``multi_tenant``: task bodies get the
    same fail-closed tenant rules as request code.

    ``default_tenant`` mirrors the host's ``default_tenant`` (ignored when
    strict): an insert with no tenant bound — an ``all_tenants()`` block in a
    task body — is stamped with it, as ``DatabaseState.default_tenant_id`` does
    in the web process, instead of landing in ``DEFAULT_TENANT_ID`` where the
    install's own scoped reads never see it.
    """
    global _url_override, _tenant_strict, _default_tenant
    default_tenant = None if tenant_strict else (default_tenant or None)
    if (_url_override, _tenant_strict, _default_tenant) == (url, tenant_strict, default_tenant):
        return
    _url_override = url
    _tenant_strict = tenant_strict
    _default_tenant = default_tenant
    _drop_engine()


def _drop_engine() -> None:
    """Dispose the cached engine, never touching sockets inherited via fork."""
    global _engine, _session_factory, _engine_pid
    if _engine is not None:
        # In a forked child the pooled sockets belong to the parent: close=False
        # forgets them without sending a protocol-level close down the shared fd.
        _engine.dispose(close=_engine_pid == os.getpid())
    _engine = None
    _session_factory = None
    _engine_pid = None


def _resolve_url() -> str:
    if _url_override is not None:
        return _url_override
    return os.environ.get("SM_DATABASE_URL", "sqlite:///./app.db")


def async_database_url() -> str:
    """The same database as :func:`sync_session`, spelled for an async driver.

    For the outbox dispatcher, whose durable handlers take an ``AsyncSession``.
    """
    url = _resolve_url()
    detect_provider(url)
    if "+aiosqlite" in url or "+asyncpg" in url:
        return url
    if url.startswith("sqlite://"):
        return url.replace("sqlite://", "sqlite+aiosqlite://", 1)
    for prefix in ("postgresql+psycopg2://", "postgresql+psycopg://", "postgresql://"):
        if url.startswith(prefix):
            return url.replace(prefix, "postgresql+asyncpg://", 1)
    return url


def engine_tenancy() -> EngineTenancy:
    """The policy worker engines run with (mirrors the host's).

    Includes the installed audit sink, so a task's writes are audited exactly
    as a request's are when ``audit_log`` is installed (#498). It comes from
    the ``simple_module.audit_sinks`` entry point, not an import: this module
    does not depend on ``audit_log``.
    """
    return EngineTenancy(
        tenant_strict=_tenant_strict,
        default_tenant_id=_default_tenant or DEFAULT_TENANT_ID,
        audit_callback=discover_audit_callback(),
    )


def configure_database(options: dict[str, int]) -> None:
    """Pin resolved settings before building either worker engine."""
    global _database_options
    if options != _database_options:
        _database_options = dict(options)
        _drop_engine()


def database_options() -> dict[str, int]:
    """A copy for the outbox engine and its cache key."""
    return dict(_database_options)


def _build_engine() -> Engine:
    sync_url = _sync_url(_resolve_url())
    # Small pool — signals fire sequentially per worker process.
    options = database_options()
    idle_ms = options.pop("idle_session_timeout_ms", 30_000)
    args = connect_args(
        sync_url,
        connect_timeout=options.pop("connect_timeout", 10),
        statement_timeout_ms=options.pop("statement_timeout_ms", 0),
        idle_session_timeout_ms=idle_ms,
        idle_in_tx_timeout_ms=options.pop("idle_in_tx_timeout_ms", 0),
    )
    if detect_provider(sync_url) == DatabaseProvider.SQLITE:
        options = {}
    else:
        options = {"pool_size": 2, "max_overflow": 3, "pool_recycle": 1800} | options
        options["pool_use_lifo"] = bool(idle_ms)
    engine = create_engine(sync_url, pool_pre_ping=True, connect_args=args, **options)
    # A worker never runs create_app, so without this its sessions would have
    # no tenant filter at all: the tenant restored around a task body would
    # scope nothing (#371).
    attach_session_listeners(WorkerSession)
    bind_engine_policy(engine, engine_tenancy())
    return engine


def get_sync_session_factory() -> sessionmaker[Session]:
    """Return the process-global sync session factory, building it once."""
    global _engine, _session_factory, _engine_pid
    if _session_factory is not None and _engine_pid != os.getpid():
        _drop_engine()
    if _session_factory is None:
        _engine = _build_engine()
        _engine_pid = os.getpid()
        _session_factory = sessionmaker(bind=_engine, class_=WorkerSession, expire_on_commit=False)
    return _session_factory


def dispose_sync_engine() -> None:
    """Release pooled connections and drop the cached engine.

    Called from :meth:`BackgroundTasksModule.on_shutdown` so lifespan
    restarts within one process (test runners, uvicorn dev reload) don't
    accumulate engines against the old DB URL.
    """
    global _url_override, _tenant_strict, _default_tenant
    _drop_engine()
    _url_override = None
    configure_database({})
    _tenant_strict = False
    _default_tenant = None


@worker_process_init.connect
def _dispose_inherited_engine(**_: object) -> None:
    """Forget the parent's engine in a fresh prefork child (rebuilt lazily)."""
    _drop_engine()


@worker_process_init.connect
def _init_sentry(**_: object) -> None:
    """Start Sentry in each prefork child (no-op without ``SM_SENTRY_DSN``)."""
    from simple_module_hosting.observability.sentry import PROCESS_WORKER, init_sentry

    init_sentry(PROCESS_WORKER)


@contextmanager
def sync_session() -> Generator[Session]:
    """Open a short-lived sync session; commit on success, rollback on error."""
    factory = get_sync_session_factory()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
