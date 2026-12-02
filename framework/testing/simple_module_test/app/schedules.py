"""Deterministic test helper for executing registered scheduled jobs (GH #1349)."""

from __future__ import annotations

from typing import Any

from simple_module_core.runtime.schedule import ScheduleRunResult
from simple_module_hosting.scheduling.runner import run_scheduled_job


async def run_schedule(app: Any, name: str) -> ScheduleRunResult:
    """Execute the registered scheduled job *name* immediately, with zero sleeps.

    Combines cleanly with the ``clock`` fixture: ``run_scheduled_job`` reads
    ``utcnow()`` for timestamps, so freezing or advancing ``clock`` controls
    the ``ScheduleContext.now`` and run timestamps deterministically.
    """
    return await run_scheduled_job(app, name)


__all__ = ["run_schedule"]
