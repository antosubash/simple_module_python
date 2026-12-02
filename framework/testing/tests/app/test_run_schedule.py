"""Tests for the deterministic ``run_schedule(app, name)`` test helper."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from simple_module_core.runtime.schedule import ScheduleContext, ScheduledJob
from simple_module_test import run_schedule


async def test_run_schedule_executes_deterministically_with_clock(app, clock) -> None:
    timestamps: list[datetime] = []

    async def handler(ctx: ScheduleContext) -> None:
        timestamps.append(ctx.now)

    app.state.sm.schedules.register(
        ScheduledJob(
            name="testing.heartbeat",
            handler=handler,
            interval_seconds=60.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
    )

    t0 = datetime(2026, 7, 1, 8, 30, tzinfo=UTC)
    clock.freeze(t0)
    res1 = await run_schedule(app, "testing.heartbeat")
    assert res1.status == "succeeded"
    assert res1.started_at == t0

    t1 = clock.advance(minutes=5)
    res2 = await run_schedule(app, "testing.heartbeat")
    assert res2.status == "succeeded"
    assert res2.started_at == t1
    assert timestamps == [t0, t1]

    with pytest.raises(KeyError):
        await run_schedule(app, "testing.missing")
