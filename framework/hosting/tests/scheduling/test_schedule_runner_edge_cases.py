"""Edge-case regression tests for schedule boot wiring, tenancy, timeouts, leases, and isolation."""

from __future__ import annotations

import asyncio

from simple_module_core.modules.module import ModuleBase
from simple_module_core.modules.module_meta import ModuleMeta
from simple_module_core.runtime.leases import InProcessLeaseBackend, configure_leases, lease
from simple_module_core.runtime.memo import request_memo_scope, request_once
from simple_module_core.runtime.schedule import ScheduleContext, ScheduledJob, ScheduleRegistry
from simple_module_core.web.health import HealthStatus
from simple_module_db.scoping.tenancy import current_tenant_id, tenant_context
from simple_module_hosting.boot.app_builder import create_app
from simple_module_hosting.observability import sentry as sentry_mod
from simple_module_hosting.scheduling.runner import CHECK_SCHEDULER, run_scheduled_job


class _ConnectionErrorLeaseBackend(InProcessLeaseBackend):
    async def acquire(self, name: str, token: str, ttl: float) -> int | None:
        raise ConnectionError("redis unreachable")


async def test_boot_preserves_module_registered_schedules(settings, db_state, monkeypatch) -> None:
    async def _tick() -> None:
        return None

    class _ScheduleModule(ModuleBase):
        meta = ModuleMeta(name="ScheduleBootTest")

        def register_schedules(self, registry: ScheduleRegistry) -> None:
            registry.register(
                ScheduledJob(
                    name="boot.registered_job",
                    handler=_tick,
                    interval_seconds=60.0,
                    scope="platform",
                    ttl=30.0,
                    timeout=10.0,
                )
            )

    monkeypatch.setattr(
        "simple_module_hosting.boot.app_builder.discover_modules",
        lambda **_kw: [_ScheduleModule()],
    )
    application = create_app(settings, database=db_state)
    job = application.state.sm.schedules.get("boot.registered_job")
    assert job is not None
    assert job.module == "ScheduleBootTest"


async def test_single_tenant_mode_uses_default_tenant_even_with_provider(
    settings, db_state, monkeypatch
) -> None:
    from simple_module_test.db._schema import _create_all_tables

    await _create_all_tables(db_state.engine)
    single_settings = settings.model_copy(update={"multi_tenant": False})
    application = create_app(single_settings, database=db_state)
    expected_tid = db_state.default_tenant_id

    seen: list[str | None] = []

    async def handler(ctx: ScheduleContext) -> None:
        seen.append(ctx.tenant_id)

    application.state.sm.schedules.register(
        ScheduledJob(
            name="test.single_tenant",
            handler=handler,
            interval_seconds=60.0,
            scope="per_tenant",
            ttl=30.0,
            timeout=10.0,
        )
    )

    # Empty provider must NOT skip single-tenant execution.
    async def _empty() -> list[str]:
        return []

    application.state.active_tenants = _empty
    res1 = await run_scheduled_job(application, "test.single_tenant")
    assert res1.status == "succeeded"
    assert seen == [expected_tid]

    # Populated historical provider must NOT override single-tenant mode.
    async def _historical() -> list[str]:
        return ["old-tenant-1", "old-tenant-2"]

    seen.clear()
    application.state.active_tenants = _historical
    res2 = await run_scheduled_job(application, "test.single_tenant")
    assert res2.status == "succeeded"
    assert seen == [expected_tid]


async def test_handler_swallowing_cancelled_error_rolls_back_and_times_out(app) -> None:
    committed: list[bool] = []

    async def swallowing_handler(ctx: ScheduleContext) -> None:
        ctx.db.info.setdefault("on_commit", []).append(lambda: committed.append(True))
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.swallow_cancel",
            handler=swallowing_handler,
            interval_seconds=60.0,
            scope="platform",
            ttl=1.0,
            timeout=0.05,
        )
    )

    res = await run_scheduled_job(app, "test.swallow_cancel")
    assert res.status == "timed_out"
    assert committed == []


async def test_handler_own_timeout_error_reported_as_failed(app) -> None:
    async def raising_timeout() -> None:
        raise TimeoutError("upstream HTTP timed out")

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.handler_timeout",
            handler=raising_timeout,
            interval_seconds=60.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
    )

    res = await run_scheduled_job(app, "test.handler_timeout")
    assert res.status == "failed"
    assert res.error == "TimeoutError"


async def test_lease_connection_error_reports_skipped_lease_error(app) -> None:
    async def _noop() -> None:
        return None

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.conn_err",
            handler=_noop,
            interval_seconds=60.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
    )

    configure_leases(_ConnectionErrorLeaseBackend())
    try:
        res = await run_scheduled_job(app, "test.conn_err")
    finally:
        configure_leases(InProcessLeaseBackend())

    assert res.status == "skipped_lease_error"
    assert res.error == "ConnectionError"


async def test_skipped_run_does_not_clear_degraded_health(app) -> None:
    should_fail = True

    async def flaky() -> None:
        if should_fail:
            raise RuntimeError("boom")

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.health_sticky",
            handler=flaky,
            interval_seconds=60.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
    )

    health_check = next(
        c for c in app.state.sm.health_registry.all_checks if c.name == CHECK_SCHEDULER
    )

    res_fail = await run_scheduled_job(app, "test.health_sticky")
    assert res_fail.status == "failed"
    assert (await health_check.check()).status == HealthStatus.DEGRADED

    # A lock-contention skip must NOT flip health back to HEALTHY.
    async with lease("schedule:test.health_sticky", ttl=30.0, blocking=False):
        res_skip = await run_scheduled_job(app, "test.health_sticky")
    assert res_skip.status == "skipped_locked"
    assert (await health_check.check()).status == HealthStatus.DEGRADED

    # Only a subsequent successful execution restores HEALTHY.
    should_fail = False
    res_ok = await run_scheduled_job(app, "test.health_sticky")
    assert res_ok.status == "succeeded"
    assert (await health_check.check()).status == HealthStatus.HEALTHY


async def test_request_memo_suspended_and_sentry_captures_tenant_tag(app, monkeypatch) -> None:
    calls = 0

    @request_once
    async def cached_value() -> int:
        nonlocal calls
        calls += 1
        return calls

    captured_tags: list[dict[str, str]] = []
    monkeypatch.setattr(sentry_mod, "_enabled", True)

    class _FakeSentry:
        @staticmethod
        def capture_exception(_exc: BaseException) -> None:
            captured_tags.append(sentry_mod._tags({}, sentry_mod.PROCESS_WEB))

    monkeypatch.setitem(__import__("sys").modules, "sentry_sdk", _FakeSentry)

    async def _active() -> list[str]:
        return ["tenant-x"]

    monkeypatch.setattr(app.state, "active_tenants", _active, raising=False)
    observed: dict[str, object] = {}

    async def handler(ctx: ScheduleContext) -> None:
        observed["memo_val"] = await cached_value()
        observed["tenant"] = current_tenant_id.get()
        raise ValueError("tenant-x failure")

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.request_isolation",
            handler=handler,
            interval_seconds=60.0,
            scope="per_tenant",
            ttl=30.0,
            timeout=10.0,
        )
    )

    tok = sentry_mod._request_scope.set({"state": {"tenant_id": "req-tenant"}})
    try:
        with request_memo_scope(), tenant_context("req-tenant"):
            assert await cached_value() == 1
            res = await run_scheduled_job(app, "test.request_isolation")
    finally:
        sentry_mod._request_scope.reset(tok)

    assert res.status == "failed"
    assert observed["memo_val"] == 2
    assert observed["tenant"] == "tenant-x"
    assert captured_tags
    assert captured_tags[0].get("tenant") == "tenant-x"
