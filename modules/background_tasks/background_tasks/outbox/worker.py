"""What the outbox Celery tasks need in a worker process: an async DB and a bus.

**Database.** Durable handlers take an ``AsyncSession`` (``ctx.db``), the same
kind request code uses, so module service code runs unchanged. Celery tasks are
synchronous, so each dispatch runs on the calling thread's long-lived outbox
event loop (:mod:`.outbox_loop`), and the engine — built once per loop from the
URL :mod:`.sync_db` was pinned to — keeps a small connection pool on that loop.
Under the ``threads`` pool every Celery thread therefore has its own loop and
engine (by default a pool of one, plus two overflow, capped by the configured
worker pool settings).
Its session class gets the framework's entity listeners and the host's tenancy
policy, like the sync engine's.

**Bus.** A worker never builds the app, so it builds its own ``EventBus`` once
per process by calling every installed module's
``register_event_handlers(bus, None)``. That is where durable subscriptions
come from. It carries a :class:`~.outbox_transport.WorkerOutboxTransport`, so
a durable handler can itself ``publish_durable`` through ``ctx.db``. In the web
process ``on_startup`` hands over the app's own bus instead, which already has
both.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from simple_module_core.eventing.events import EventBus
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from simple_module_db.queries.principals import bind_principal_registry
from simple_module_db.scoping.query_filter import bind_engine_policy
from simple_module_db.scoping.tenant_cleanup import register_tenant_cleanup
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from background_tasks.core import sync_db
from background_tasks.core.constants import MODULE_NAME
from background_tasks.core.settings import BackgroundTasksSettings
from background_tasks.outbox.claim import OutboxPolicy
from background_tasks.outbox.dispatch import dispatch
from background_tasks.outbox.loop import (
    is_on_worker_loop,
    run_on_worker_loop,
    stop_worker_loop,
    worker_loop_cache,
)
from background_tasks.outbox.transport import WorkerOutboxTransport
from background_tasks.worker.principals import configure_principals, principal_revision

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_cache_lock = threading.Lock()


def _reset_locks_after_fork() -> None:
    global _lock, _cache_lock
    _lock = threading.Lock()
    _cache_lock = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_locks_after_fork)
_ENGINE_KEY = "outbox_worker_engine"
_DISPOSAL_TASKS_KEY = "outbox_worker_disposal_tasks"
_bus: EventBus | None = None
_bus_override: EventBus | None = None
_OUTBOX_POOL_SIZE = 1
_OUTBOX_MAX_OVERFLOW = 2


def _worker_db_config() -> tuple[str, Any, dict[str, Any], tuple[Any, ...]]:
    url = sync_db.async_database_url()
    policy = sync_db.engine_tenancy()
    options = sync_db.database_options()
    key = (
        url,
        policy.tenant_strict,
        policy.default_tenant_id,
        tuple(sorted(options.items())),
        principal_revision(),
    )
    return url, policy, options, key


def worker_session_factory() -> async_sessionmaker[Any]:
    """The calling thread's async session factory on the worker's database.

    Cached on the thread's outbox loop: its pooled connections can only be
    used there, and :func:`run_dispatch` runs on that same loop.
    """
    cache: dict[str, Any] | None = None
    while True:
        url, policy, options, key = _worker_db_config()
        if cache is None:
            cache = worker_loop_cache()
        with _cache_lock:
            cached: tuple[Any, async_sessionmaker[Any], AsyncEngine] | None = cache.get(_ENGINE_KEY)
            if cached is not None and cached[0] == key:
                return cached[1]
        # One thread delivers one row at a time; keep its small pool capped by the
        # configured worker pool settings, sharing their timeouts and recycle.
        state = init_db(
            url,
            pool_size=min(_OUTBOX_POOL_SIZE, options.get("pool_size", _OUTBOX_POOL_SIZE)),
            max_overflow=min(
                _OUTBOX_MAX_OVERFLOW, options.get("max_overflow", _OUTBOX_MAX_OVERFLOW)
            ),
            pool_recycle=options.get("pool_recycle", 1800),
            pool_timeout=options.get("pool_timeout", 30),
            connect_timeout=options.get("connect_timeout", 10),
            statement_timeout_ms=options.get("statement_timeout_ms", 0),
            idle_session_timeout_ms=options.get("idle_session_timeout_ms", 30_000),
            idle_in_tx_timeout_ms=options.get("idle_in_tx_timeout_ms", 0),
        )
        attach_session_listeners(state.sync_session_class)
        bind_engine_policy(state.engine.sync_engine, policy)
        from background_tasks.worker.principals import worker_principal_registry

        bind_principal_registry(state.session_factory, worker_principal_registry())
        engine_to_dispose: AsyncEngine | None = None
        retry = False
        factory: async_sessionmaker[Any] | None = None
        with _cache_lock:
            _, _, _, latest_key = _worker_db_config()
            current: tuple[Any, async_sessionmaker[Any], AsyncEngine] | None = cache.get(
                _ENGINE_KEY
            )
            if latest_key != key:
                engine_to_dispose = state.engine
                retry = True
            elif current is not None and current[0] == key:
                engine_to_dispose = state.engine
                factory = current[1]
            else:
                if current is not None:
                    engine_to_dispose = current[2]
                cache[_ENGINE_KEY] = (key, state.session_factory, state.engine)
                factory = state.session_factory
        if engine_to_dispose is not None:
            _dispose_soon(engine_to_dispose, cache)
        if not retry:
            assert factory is not None
            return factory


def run_with_worker_session[T](
    make: Callable[[async_sessionmaker[AsyncSession]], Awaitable[T]],
) -> T:
    """Acquire the calling thread's session factory and run ``make(factory)`` on its loop."""
    factory = worker_session_factory()
    return run_on_worker_loop(lambda: make(factory))


def _finish_disposal(task: asyncio.Task[None], pending: set[asyncio.Task[None]]) -> None:
    with _cache_lock:
        pending.discard(task)
    if not task.cancelled() and (exc := task.exception()) is not None:
        logger.warning(
            "outbox: disposing a reconfigured worker engine failed",
            exc_info=(type(exc), exc, exc.__traceback__),
        )


def _dispose_soon(engine: AsyncEngine, cache: dict[str, Any]) -> None:
    try:
        if is_on_worker_loop():
            task = asyncio.get_running_loop().create_task(engine.dispose())
            with _cache_lock:
                pending: set[asyncio.Task[None]] = cache.setdefault(_DISPOSAL_TASKS_KEY, set())
                pending.add(task)
            task.add_done_callback(lambda done: _finish_disposal(done, pending))
        else:
            run_on_worker_loop(engine.dispose)
    except Exception:
        logger.warning("outbox: disposing a reconfigured worker engine failed", exc_info=True)


async def _dispose_cached(cache: dict[str, Any]) -> None:
    with _cache_lock:
        cached = cache.pop(_ENGINE_KEY, None)
        pending_set: set[asyncio.Task[None]] | None = cache.pop(_DISPOSAL_TASKS_KEY, None)
        pending = list(pending_set) if pending_set else []
    try:
        if cached is not None:
            await cached[2].dispose()
    finally:
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


def use_bus(bus: EventBus | None) -> None:
    """Dispatch with *bus* (the web app's own) instead of building one; ``None`` clears."""
    global _bus_override
    _bus_override = bus


def build_worker_bus() -> EventBus:
    """An ``EventBus`` carrying every installed module's subscriptions."""
    from simple_module_core.modules.discovery import discover_modules, topological_sort

    bus = EventBus()
    register_tenant_cleanup(bus)
    bus.durable_transport = WorkerOutboxTransport()
    # Lenient on purpose: the worker delivers whatever is installed, and a
    # module set the web process refuses is reported there, not here.
    for module in topological_sort(discover_modules()):
        try:
            module.register_event_handlers(bus, app=None)
        except Exception:
            # One module's handler wiring needing the app must not stop every
            # other module's durable events from being delivered. Logged once
            # per worker process (the bus is built once).
            logger.exception(
                "outbox.worker_bus: %s.register_event_handlers failed without an app; "
                "durable handlers it subscribes after that point are unknown to this "
                "worker, and their events will retry until they go dead. Subscribe "
                "durable handlers before anything that needs the app.",
                module.meta.name,
            )
    logger.info("outbox.worker_bus: %d durable subscription(s)", len(bus.durable))
    return bus


def worker_bus() -> EventBus:
    global _bus
    if _bus_override is not None:
        return _bus_override
    with _lock:
        if _bus is None:
            _bus = build_worker_bus()
        return _bus


def reset_worker_state() -> None:
    """Forget the cached engines, bus and loops (tests, or after reconfiguring sync_db)."""
    global _bus, _bus_override
    with _lock:
        _bus = None
        _bus_override = None
    configure_principals(None)
    stop_worker_loop(_dispose_cached)


def load_policy() -> OutboxPolicy:
    """Outbox limits from DB-hydrated settings, env/defaults if the DB can't say."""
    from background_tasks.worker.settings import settings_for

    try:
        settings = settings_for(BackgroundTasksSettings, MODULE_NAME)
    except Exception:
        logger.warning("outbox: settings unreadable from the DB; using env/defaults")
        settings = BackgroundTasksSettings()
    return OutboxPolicy(
        max_attempts=settings.outbox_max_attempts,
        lease_seconds=settings.outbox_lease_seconds,
        handler_timeout_seconds=settings.outbox_handler_timeout_seconds,
    )


def run_dispatch(ids: list[str] | None) -> dict[str, int]:
    """Body of the ``dispatch_outbox`` (``ids``) and ``sweep_outbox`` (``None``) tasks."""
    policy = load_policy()
    bus = worker_bus()
    result = run_with_worker_session(lambda factory: dispatch(factory, bus, policy, ids=ids))
    summary = result.as_dict()
    if any(summary.values()):
        logger.info("outbox.dispatch %s", summary)
    return summary
