"""Tests for schedule execution: leases, timeouts, tenant isolation, and probe=False health."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from simple_module_core.runtime.context import execution_context, sm_context
from simple_module_core.runtime.correlation import correlation_id
from simple_module_core.runtime.leases import InProcessLeaseBackend, configure_leases, lease
from simple_module_core.runtime.schedule import ScheduleContext, ScheduledJob
from simple_module_core.web.health import HealthStatus
from simple_module_db.models.listeners import current_user_id
from simple_module_db.scoping.tenancy import current_tenant_id, is_all_tenants, tenant_context
from simple_module_hosting.scheduling.runner import (
    CHECK_SCHEDULER,
    run_due_schedules,
    run_scheduled_job,
)


class _BrokenLeaseBackend(InProcessLeaseBackend):
    async def acquire(self, name: str, token: str, ttl: float) -> int | None:
        raise RuntimeError("lease store exploded")


async def test_platform_job_runs_with_no_tenant_fresh_correlation_and_cleared_user(app) -> None:
    observed: dict[str, object] = {}

    async def handler(ctx: ScheduleContext) -> None:
        observed["tenant_id"] = current_tenant_id.get()
        observed["all_tenants"] = is_all_tenants()
        observed["user_id"] = current_user_id.get()
        observed["cid"] = correlation_id.get()
        observed["ctx_cid"] = ctx.correlation_id
        observed["ctx_tenant"] = ctx.tenant_id
        observed["schedule_ctx"] = sm_context.get("schedule")
        observed["leaked_ctx"] = sm_context.get("ambient")

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.platform",
            handler=handler,
            interval_seconds=60.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
    )

    user_tok = current_user_id.set("leaked-user")
    try:
        with execution_context(public={"ambient": "leaked"}), tenant_context("leaked-tenant"):
            result = await run_scheduled_job(app, "test.platform")
    finally:
        current_user_id.reset(user_tok)

    assert result.status == "succeeded"
    assert observed["tenant_id"] is None
    assert observed["all_tenants"] is False
    assert observed["user_id"] is None
    assert observed["cid"] == observed["ctx_cid"]
    assert observed["cid"] != ""
    assert observed["ctx_tenant"] is None
    assert observed["schedule_ctx"] == "test.platform"
    assert observed["leaked_ctx"] is None


async def test_per_tenant_job_isolates_tenants_and_failures(app, monkeypatch) -> None:
    seen: list[tuple[str | None, str | None]] = []

    async def active() -> list[str]:
        return ["tenant-a", "tenant-b", "tenant-c"]

    monkeypatch.setattr(app.state, "active_tenants", active, raising=False)

    async def handler(ctx: ScheduleContext) -> None:
        assert sm_context.get("tenant_marker") is None
        assert sm_context.get("schedule") == "test.per_tenant"
        sm_context.put("tenant_marker", ctx.tenant_id or "")
        seen.append((ctx.tenant_id, current_tenant_id.get()))
        if ctx.tenant_id == "tenant-b":
            raise ValueError("tenant-b boom")

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.per_tenant",
            handler=handler,
            interval_seconds=60.0,
            scope="per_tenant",
            ttl=30.0,
            timeout=10.0,
        )
    )

    result = await run_scheduled_job(app, "test.per_tenant")

    assert seen == [
        ("tenant-a", "tenant-a"),
        ("tenant-b", "tenant-b"),
        ("tenant-c", "tenant-c"),
    ]
    assert result.status == "failed"
    assert result.tenant_results == {
        "tenant-a": "ok",
        "tenant-b": "ValueError",
        "tenant-c": "ok",
    }


async def test_fail_closed_when_lease_held_or_backend_errors(app) -> None:
    calls = 0

    async def handler() -> None:
        nonlocal calls
        calls += 1

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.locked",
            handler=handler,
            interval_seconds=60.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
    )

    # 1. Lease already held elsewhere -> skipped_locked, handler never runs.
    async with lease("schedule:test.locked", ttl=30.0, blocking=False):
        held_result = await run_scheduled_job(app, "test.locked")

    assert held_result.status == "skipped_locked"
    assert calls == 0

    # 2. Lease backend raises unexpected error -> skipped_lease_error, fail closed.
    configure_leases(_BrokenLeaseBackend())
    err_result = await run_scheduled_job(app, "test.locked")

    assert err_result.status == "skipped_lease_error"
    assert err_result.error == "RuntimeError"
    assert calls == 0


async def test_timeout_enforced_and_health_check_is_probe_false(app, client) -> None:
    blocker = asyncio.Event()

    async def slow_handler() -> None:
        await blocker.wait()

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.slow",
            handler=slow_handler,
            interval_seconds=60.0,
            scope="platform",
            ttl=5.0,
            timeout=0.05,
        )
    )

    result = await run_scheduled_job(app, "test.slow")
    assert result.status == "timed_out"

    # Health check must exist with probe=False and report DEGRADED on demand,
    # while /health/ready stays HEALTHY and omits it.
    registry = app.state.sm.health_registry
    sched_checks = [c for c in registry.all_checks if c.name == CHECK_SCHEDULER]
    assert len(sched_checks) == 1
    assert sched_checks[0].probe is False
    assert CHECK_SCHEDULER not in {c.name for c in registry.probe_checks}

    check_res = await sched_checks[0].check()
    assert check_res.status is HealthStatus.DEGRADED
    assert "test.slow" in (check_res.detail or "")

    ready_resp = await client.get("/health/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["status"] == "healthy"
    assert CHECK_SCHEDULER not in ready_resp.json()["checks"]


async def test_run_due_schedules_respects_clock_interval(app, clock) -> None:
    runs: list[datetime] = []

    async def handler(ctx: ScheduleContext) -> None:
        runs.append(ctx.now)

    app.state.sm.schedules.register(
        ScheduledJob(
            name="test.interval",
            handler=handler,
            interval_seconds=300.0,
            scope="platform",
            ttl=60.0,
            timeout=10.0,
        )
    )

    clock.freeze(datetime(2026, 6, 1, 12, 0, tzinfo=UTC))
    first = await run_due_schedules(app)
    assert [r.name for r in first] == ["test.interval"]
    assert len(runs) == 1

    clock.advance(seconds=120)
    second = await run_due_schedules(app)
    assert second == []
    assert len(runs) == 1

    clock.advance(seconds=180)
    third = await run_due_schedules(app)
    assert [r.name for r in third] == ["test.interval"]
    assert len(runs) == 2

    with pytest.raises(KeyError):
        await run_due_schedules(app, job_name="does.not.exist")
