"""Tests for opt-in InProcessScheduler: prod lease guard, jitter, SQLite clamp, shutdown cap."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from simple_module_core.runtime.leases import InProcessLeaseBackend, configure_leases
from simple_module_core.runtime.schedule import ScheduledJob
from simple_module_db.engine.leases import DbLeaseBackend
from simple_module_hosting.scheduling.in_process import (
    SQLITE_MIN_INTERVAL_SECONDS,
    InProcessScheduler,
    effective_interval,
    jittered_delay,
    validate_in_process_scheduler,
)


async def _noop() -> None:
    return None


def test_production_refuses_in_process_lease_backend(engine) -> None:
    prod_settings = SimpleNamespace(environment="production")
    dev_settings = SimpleNamespace(environment="development")
    test_settings = SimpleNamespace(environment="testing")

    with pytest.raises(RuntimeError, match="InProcessLeaseBackend"):
        validate_in_process_scheduler(prod_settings, InProcessLeaseBackend())

    # Allowed in dev/testing with InProcessLeaseBackend, and in prod with DbLeaseBackend.
    validate_in_process_scheduler(dev_settings, InProcessLeaseBackend())
    validate_in_process_scheduler(test_settings, InProcessLeaseBackend())
    validate_in_process_scheduler(prod_settings, DbLeaseBackend(engine))


def test_sqlite_clamps_short_intervals_and_jitter_applies(caplog) -> None:
    short_job = ScheduledJob(
        name="fast.tick",
        handler=_noop,
        interval_seconds=5.0,
        scope="platform",
        ttl=10.0,
        timeout=2.0,
    )
    assert effective_interval(short_job, is_sqlite=False) == 5.0
    assert effective_interval(short_job, is_sqlite=True) == SQLITE_MIN_INTERVAL_SECONDS
    assert "SQLite minimum" in caplog.text

    assert jittered_delay(100.0, 0.1, rng=lambda: 0.0) == pytest.approx(90.0)
    assert jittered_delay(100.0, 0.1, rng=lambda: 0.5) == pytest.approx(100.0)
    assert jittered_delay(100.0, 0.1, rng=lambda: 1.0) == pytest.approx(110.0)
    assert jittered_delay(100.0, 0.0, rng=lambda: 1.0) == pytest.approx(100.0)


async def test_shutdown_cancels_idle_sleep_and_respects_run_on_shutdown_default(app) -> None:
    ran: list[str] = []

    async def default_job() -> None:
        ran.append("default")

    async def shutdown_job() -> None:
        ran.append("shutdown")

    app.state.sm.schedules.register(
        ScheduledJob(
            name="idle.default",
            handler=default_job,
            interval_seconds=3600.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
    )
    app.state.sm.schedules.register(
        ScheduledJob(
            name="idle.on_shutdown",
            handler=shutdown_job,
            interval_seconds=3600.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
            run_on_shutdown=True,
        )
    )

    scheduler = InProcessScheduler(app, shutdown_timeout=2.0)
    scheduler.start()
    assert scheduler.running is True

    # Stop immediately: idle 3600s sleeps must cancel right away, only
    # run_on_shutdown=True executes.
    await scheduler.stop()
    assert scheduler.running is False
    assert ran == ["shutdown"]


async def test_shutdown_enforces_hard_aggregate_timeout(app, caplog) -> None:
    blocker = asyncio.Event()

    async def hung_shutdown_job() -> None:
        await blocker.wait()

    app.state.sm.schedules.register(
        ScheduledJob(
            name="hung.shutdown",
            handler=hung_shutdown_job,
            interval_seconds=3600.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
            run_on_shutdown=True,
        )
    )

    scheduler = InProcessScheduler(app, shutdown_timeout=0.05)
    scheduler.start()
    await scheduler.stop()

    assert "aggregate timeout" in caplog.text


async def test_disabled_by_default_in_test_app_fixture(app) -> None:
    assert app.state.sm.settings.in_process_scheduler is False
    assert getattr(app.state, "_in_process_scheduler", None) is None


async def test_start_raises_in_production_when_lease_is_in_process(app, monkeypatch) -> None:
    monkeypatch.setattr(app.state.sm.settings, "environment", "production")
    configure_leases(InProcessLeaseBackend())

    scheduler = InProcessScheduler(app)
    with pytest.raises(RuntimeError, match="InProcessLeaseBackend"):
        scheduler.start()


async def test_lifespan_stops_scheduler_before_module_on_shutdown(settings, db_state) -> None:
    from simple_module_core.modules.module import ModuleBase
    from simple_module_core.modules.module_meta import ModuleMeta
    from simple_module_hosting.boot._lifespan import build_lifespan
    from simple_module_hosting.boot.app_builder import create_app
    from simple_module_test.db._schema import _create_all_tables

    await _create_all_tables(db_state.engine)
    order: list[str] = []

    class _ShutdownOrderModule(ModuleBase):
        meta = ModuleMeta(name="ShutdownOrder")

        async def on_shutdown(self, app) -> None:
            order.append("module_on_shutdown")

    async def on_shutdown_job() -> None:
        order.append("schedule_run_on_shutdown")

    enabled_settings = settings.model_copy(update={"in_process_scheduler": True})
    application = create_app(enabled_settings, database=db_state)
    application.state.sm.schedules.register(
        ScheduledJob(
            name="order.shutdown_job",
            handler=on_shutdown_job,
            interval_seconds=3600.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
            run_on_shutdown=True,
        )
    )
    lifespan = build_lifespan([_ShutdownOrderModule()], dispose_database=False)
    async with lifespan(application):
        assert application.state._in_process_scheduler.running is True

    assert order == ["schedule_run_on_shutdown", "module_on_shutdown"]


def test_sqlite_floor_applies_after_negative_jitter() -> None:
    delay = jittered_delay(
        SQLITE_MIN_INTERVAL_SECONDS,
        1.0,
        rng=lambda: 0.0,
        min_delay=SQLITE_MIN_INTERVAL_SECONDS,
    )
    assert delay == SQLITE_MIN_INTERVAL_SECONDS


async def test_shutdown_deadline_prevents_starting_second_job_after_cap(app) -> None:
    ran: list[str] = []
    committed: list[bool] = []

    async def slow_swallow(ctx) -> None:
        ran.append("first")
        ctx.db.on_commit(lambda: committed.append(True))
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return

    async def second_job() -> None:
        ran.append("second")

    for name, fn in (("shutdown.first", slow_swallow), ("shutdown.second", second_job)):
        app.state.sm.schedules.register(
            ScheduledJob(
                name=name,
                handler=fn,
                interval_seconds=3600.0,
                scope="platform",
                ttl=30.0,
                timeout=10.0,
                run_on_shutdown=True,
            )
        )

    scheduler = InProcessScheduler(app, shutdown_timeout=0.05)
    scheduler.start()
    await scheduler.stop()
    assert ran == ["first"]
    assert committed == []


async def test_stop_skips_shutdown_jobs_when_never_started(app) -> None:
    called: list[str] = []

    async def on_shutdown_job() -> None:
        called.append("ran")

    app.state.sm.schedules.register(
        ScheduledJob(
            name="never_started.shutdown",
            handler=on_shutdown_job,
            interval_seconds=3600.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
            run_on_shutdown=True,
        )
    )

    scheduler = InProcessScheduler(app, shutdown_timeout=1.0)
    await scheduler.stop()
    assert called == []


async def test_deferred_startup_gates_scheduler_start(settings, db_state, monkeypatch) -> None:
    from simple_module_core.modules.module import ModuleBase
    from simple_module_core.modules.module_meta import ModuleMeta
    from simple_module_hosting.boot._deferred_startup import run_deferred_startup
    from simple_module_hosting.boot._lifespan import build_lifespan
    from simple_module_hosting.boot.app_builder import create_app

    async def _tick() -> None:
        return None

    class _DeferringModule(ModuleBase):
        meta = ModuleMeta(name="DeferringMod")
        attempts = 0

        def register_schedules(self, registry) -> None:
            registry.register(
                ScheduledJob(
                    name="defer.tick",
                    handler=_tick,
                    interval_seconds=3600.0,
                    scope="platform",
                    ttl=30.0,
                    timeout=10.0,
                )
            )

        async def on_startup(self, app) -> None:
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("tables not migrated yet")

    enabled_settings = settings.model_copy(update={"in_process_scheduler": True})
    mod = _DeferringModule()
    monkeypatch.setattr(
        "simple_module_hosting.boot.app_builder.discover_modules",
        lambda **_kw: [mod],
    )

    async def _unmigrated(_engine):
        return {"is_current": False, "current_revision": None, "head_revisions": ["head"]}

    async def _first_run(_app, _migration):
        return True

    monkeypatch.setattr("simple_module_hosting.boot._lifespan.migration_status", _unmigrated)
    monkeypatch.setattr("simple_module_hosting.boot._lifespan.is_first_run", _first_run)
    application = create_app(enabled_settings, database=db_state)
    lifespan = build_lifespan([mod], dispose_database=False)
    async with lifespan(application):
        # Unmigrated DB defers startup, so scheduler must NOT be running yet.
        assert application.state._in_process_scheduler.running is False
        application.state.deferred_data_compatibility = []
        await run_deferred_startup(application)
        assert application.state._in_process_scheduler.running is True
