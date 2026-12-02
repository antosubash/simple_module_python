"""Per-app schedule run state and non-probe health check registration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from fastapi import FastAPI
from simple_module_core.runtime.schedule import ScheduleRunResult, ScheduleRunStatus
from simple_module_core.web.health import (
    HealthCheck,
    HealthCheckResult,
    HealthRegistry,
    HealthStatus,
)

CHECK_SCHEDULER = "hosting.scheduler"
_SCHEDULE_STATE_ATTR = "_schedule_state"


@dataclass(slots=True)
class JobRunRecord:
    """Last observed executed run metadata for one scheduled job."""

    last_started_at: datetime | None = None
    last_status: ScheduleRunStatus | None = None
    last_error: str | None = None
    last_seq: int = 0


@dataclass(slots=True)
class ScheduleState:
    """In-memory per-app tracking of last-run timestamps and failures."""

    records: dict[str, JobRunRecord] = field(default_factory=dict)
    _seq: int = 0

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def record_run(self, result: ScheduleRunResult, *, seq: int | None = None) -> None:
        rec = self.records.setdefault(result.name, JobRunRecord())
        if result.status not in ("succeeded", "failed", "timed_out"):
            # Skips (lock contention or lease outage) must not overwrite the
            # last executed outcome or clear a degraded health status.
            return
        if seq is not None and seq < rec.last_seq:
            return
        if seq is not None:
            rec.last_seq = seq
        rec.last_started_at = result.started_at
        rec.last_status = result.status
        rec.last_error = None if result.status == "succeeded" else result.error

    def last_started_at(self, job_name: str) -> datetime | None:
        rec = self.records.get(job_name)
        return None if rec is None else rec.last_started_at

    def failing_jobs(self) -> dict[str, str]:
        return {
            name: rec.last_error or str(rec.last_status)
            for name, rec in self.records.items()
            if rec.last_status in ("failed", "timed_out")
        }


def get_schedule_state(app: FastAPI) -> ScheduleState:
    """Return the app's :class:`ScheduleState`, creating it lazily if absent."""
    state: ScheduleState | None = getattr(app.state, _SCHEDULE_STATE_ATTR, None)
    if state is None:
        state = ScheduleState()
        setattr(app.state, _SCHEDULE_STATE_ATTR, state)
    return state


def register_scheduler_health_check(health_registry: HealthRegistry, app: FastAPI) -> None:
    """Register an on-demand (``probe=False``) health check for scheduled jobs."""

    async def _check_scheduler() -> HealthCheckResult:
        failing = get_schedule_state(app).failing_jobs()
        if not failing:
            return HealthCheckResult(status=HealthStatus.HEALTHY)
        summary = ", ".join(f"{name}: {err}" for name, err in sorted(failing.items()))
        return HealthCheckResult(status=HealthStatus.DEGRADED, detail=summary)

    health_registry.add(
        HealthCheck(name=CHECK_SCHEDULER, check=_check_scheduler, module="Hosting", probe=False)
    )


__all__ = [
    "CHECK_SCHEDULER",
    "JobRunRecord",
    "ScheduleState",
    "get_schedule_state",
    "register_scheduler_health_check",
]
