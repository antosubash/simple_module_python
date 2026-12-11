"""Startup/shutdown wiring for the BackgroundTasks module.

``BackgroundTasksModule`` keeps the ``on_startup`` / ``on_shutdown`` hooks and
delegates here, so the module file stays a declaration of what the module
contributes and this file owns the order things are installed and torn down.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = logging.getLogger(__name__)

_default_app_lock = threading.Lock()
# Each live host entry is [celery_app, owner_tid, displaced_default_app].
_default_app_owners: list[list[Any]] = []
_thread_base_current: dict[int, Any] = {}


def _push_default_app(celery_app: Any, *, previous_current: Any) -> None:
    """Install *celery_app* as Celery's process-wide default while tracking live owners."""
    from celery import _state

    tid = threading.get_ident()
    with _default_app_lock:
        if tid not in _thread_base_current:
            _thread_base_current[tid] = previous_current
        _default_app_owners.append([celery_app, tid, _state.default_app])
        celery_app.set_default()


def _pop_default_app(celery_app: Any) -> None:
    """Remove *celery_app* from live owners and restore default + per-thread current app."""
    from celery import _state

    current_tid = threading.get_ident()
    with _default_app_lock:
        owner_tid: int | None = None
        displaced_default: Any = None
        for idx, entry in enumerate(_default_app_owners):
            if entry[0] is celery_app:
                owner_tid = entry[1]
                displaced_default = entry[2]
                _default_app_owners.pop(idx)
                break
        if owner_tid is not None:
            for entry in _default_app_owners:
                if entry[2] is celery_app:
                    entry[2] = displaced_default
            if _state.default_app is celery_app:
                _state.set_default_app(displaced_default)
        if _state._tls.current_app is celery_app:
            same_thread_live = [e[0] for e in _default_app_owners if e[1] == current_tid]
            fallback_current = (
                same_thread_live[-1] if same_thread_live else _thread_base_current.get(current_tid)
            )
            _state._set_current_app(fallback_current)
        if owner_tid is not None and not any(e[1] == owner_tid for e in _default_app_owners):
            _thread_base_current.pop(owner_tid, None)


async def startup(app: FastAPI, module_name: str) -> None:
    """Build the Celery app, install signal handlers, hand-off to worker."""
    import asyncio

    from simple_module_hosting.observability.log_sinks import redact

    from background_tasks.core.db_settings import worker_database_options
    from background_tasks.core.sync_db import configure_database, set_database_url
    from background_tasks.executions.tenant_context import set_default_tenant
    from background_tasks.logs.sink import install_log_sink
    from background_tasks.worker.celery_app import build_celery
    from background_tasks.worker.signals import bind_event_bus

    services = app.state.background_tasks
    # Pin the sync engine to the same URL the host's async settings
    # resolved — pydantic-settings reads ``.env`` but never propagates
    # to ``os.environ``, so signals would otherwise fall back to the
    # SQLite default and silently drop ``TaskExecution`` rows.
    host = app.state.sm.settings
    multi = bool(getattr(host, "multi_tenant", False))
    default_tenant = None if multi else getattr(host, "default_tenant", "") or None
    set_database_url(host.database_url, tenant_strict=multi, default_tenant=default_tenant)
    configure_database(worker_database_options(host, services.settings))
    set_default_tenant(default_tenant)
    # build_celery imports `signals` for side effects and runs
    # `autodiscover_tasks` across every installed module.
    from celery import _state

    previous_current = _state._tls.current_app
    try:
        celery = build_celery(services.settings)
    except BaseException:
        _state._set_current_app(previous_current)
        raise
    services.celery = celery
    # Make the host's Celery app the process-wide default while the host is
    # running so worker/executor threads (sync routes, after-commit publishers)
    # don't fall back to Celery's unconfigured amqp:// default app (#1401).
    _push_default_app(celery, previous_current=previous_current)
    try:
        # Let signal handlers hop onto the API loop to publish events.
        # In a standalone worker process this bind never runs, so signals
        # stay a silent no-op — that's the documented cross-process limit.
        bind_event_bus(app.state.sm.event_bus, asyncio.get_running_loop())
        install_durable_transport(app)
        install_log_sink(services.settings)
        logger.info(
            "BackgroundTasks: Celery app ready (broker=%s, queue=%s)",
            redact(services.settings.broker_url),
            services.settings.task_default_queue,
        )

        await start_invalidation_transport(app)

        # Registered here, not in register_health_checks: the Celery app does
        # not exist until this hook builds it, and the check must follow later
        # settings changes rather than pinning the boot-time instance.
        from simple_module_core.web.health import HealthCheck

        from background_tasks.core.health import CHECK_REDIS, build_redis_check

        app.state.sm.health_registry.add(
            HealthCheck(
                name=CHECK_REDIS,
                check=build_redis_check(app),
                module=module_name,
                # On demand only, like the mailer and storage checks. An
                # earlier version had this on the readiness probe, reasoning
                # that Redis is infrastructure this app owns rather than a
                # third party. That conflates two different questions: whether
                # this process can serve requests, and whether the system is
                # fully functional. Failing readiness pulls the web tier out of
                # the load balancer, turning "background jobs are backed up"
                # into "the site is down" — and it made /health/ready report
                # unhealthy on every deployment without Redis, which CI caught.
                # The wizard's connection step and the settings screen's "Test
                # connection" both run it explicitly, which is what it is for.
                probe=False,
            )
        )
    except BaseException:
        _pop_default_app(celery)
        services.celery = None
        celery.close()
        raise


def install_durable_transport(app: FastAPI) -> None:
    """Make ``bus.publish_durable`` write to this module's outbox (GH #459)."""
    from simple_module_core.access.principals import PRINCIPALS_KEY

    from background_tasks.core.constants import OutboxMode
    from background_tasks.outbox.sweep import start_sweep
    from background_tasks.outbox.transport import OutboxTransport
    from background_tasks.outbox.worker import use_bus
    from background_tasks.worker.principals import configure_principals, use_principal_registry

    bus = app.state.sm.event_bus
    services = app.state.background_tasks
    mode = (
        OutboxMode.INPROCESS
        if services.celery.conf.task_always_eager
        else OutboxMode(services.settings.outbox_mode)
    )
    transport = OutboxTransport(services=services, bus=bus, db_state=app.state.sm.db, mode=mode)
    bus.durable_transport = transport
    if mode == OutboxMode.INPROCESS:
        start_sweep(services, app.state.sm.db.session_factory, bus, transport.policy)
    # An eager in-process dispatch delivers with the app's bus, which already
    # carries every module's durable subscriptions.
    use_bus(bus)
    configure_principals(app.state.sm.settings)
    factory = app.state.sm.db.session_factory
    use_principal_registry(getattr(factory, "kw", {}).get("info", {}).get(PRINCIPALS_KEY))


async def start_invalidation_transport(app: FastAPI) -> None:
    """Hand the framework bus the Redis connection this module configures.

    The transport is installed here rather than in a registration hook
    because it needs a running event loop for its listener task, and it is
    installed by *this* module because it owns the Redis URL — a cache-owning
    module opening its own connection is the duplication GH #318 exists to
    avoid.

    A worker process that runs Celery without the FastAPI app never reaches
    this, so it publishes nothing and hears nothing. That is the same
    documented cross-process limit as ``bind_event_bus`` above: a task that
    invalidates a cache should do it through an API call or accept the TTL.
    """
    from simple_module_hosting.config.installation import ensure_installation_id

    from background_tasks.core.constants import DEFAULT_INVALIDATION_CHANNEL
    from background_tasks.core.invalidation import RedisInvalidationTransport
    from background_tasks.core.invalidation_channel import (
        LEGACY_CHANNEL_BRIDGE,
        installation_channel,
    )

    services = app.state.background_tasks
    s = services.settings
    if not s.broadcast_invalidations:
        logger.info(
            "BackgroundTasks: cross-worker cache invalidation disabled "
            "(broadcast_invalidations=false) — per-process caches expire on their own TTL"
        )
        return

    bus = app.state.sm.invalidation
    channel = s.invalidation_channel
    legacy_channel = None
    if channel is None:
        identity = await ensure_installation_id(app.state.sm.settings.database_url)
        channel = installation_channel(identity)
        if channel is None:
            # The host defers failed startup hooks on a fresh database and replays
            # them after setup migrations. Returning here would never retry.
            raise RuntimeError("Invalidation broadcasting awaits settings table migrations")
        legacy_channel = DEFAULT_INVALIDATION_CHANNEL
        LEGACY_CHANNEL_BRIDGE.warn()
    transport = RedisInvalidationTransport(
        bus, s.broker_url, channel, legacy_channel=legacy_channel
    )
    await transport.start()
    bus.set_transport(transport)
    services.invalidation_transport = transport
    logger.info(
        "BackgroundTasks: invalidation transport on %r for channel(s) %s",
        channel,
        ", ".join(bus.channels) or "(none subscribed)",
    )


async def shutdown(app: FastAPI) -> None:
    from background_tasks.core.sync_db import dispose_sync_engine
    from background_tasks.logs.sink import uninstall_log_sink
    from background_tasks.outbox.sweep import stop_sweep
    from background_tasks.outbox.worker import reset_worker_state
    from background_tasks.worker._signal_support import drain_signal_writes
    from background_tasks.worker.signals import unbind_event_bus

    services = app.state.background_tasks
    try:
        # First: queued eager writes publish TaskFailed, whose subscribers may
        # still need the durable transport and the sweep.
        await drain_signal_writes()
        await stop_sweep(services)
        bus = getattr(app.state.sm, "event_bus", None)
        if bus is not None:
            drain = getattr(bus.durable_transport, "drain", None)
            if drain is not None:
                # Eager deliveries still running on this loop.
                await drain()
                # Those deliveries may have run eager tasks that queued more writes.
                await drain_signal_writes()
            bus.durable_transport = None
        reset_worker_state()
        if services.invalidation_transport is not None:
            app.state.sm.invalidation.clear_transport()
            await services.invalidation_transport.stop()
            services.invalidation_transport = None
    finally:
        if services.celery is not None:
            _pop_default_app(services.celery)
            services.celery.close()
        unbind_event_bus()
        # Before the engine goes: the final flush still needs it.
        uninstall_log_sink()
        dispose_sync_engine()
