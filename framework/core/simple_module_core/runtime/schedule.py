"""Unified periodic schedule registry (GH #1349).

Modules declare periodic work in :meth:`ModuleBase.register_schedules` using
:class:`ScheduledJob`. The registry only stores and validates definitions —
execution (leases, timeouts, tenant iteration, CLI one-shot runner, and the
opt-in in-process runner) lives in ``simple_module_hosting.scheduling``.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

ScheduleScope = Literal["platform", "per_tenant"]
ScheduleHandler = Callable[..., Awaitable[Any]]
ScheduleRunStatus = Literal[
    "succeeded",
    "skipped_locked",
    "skipped_lease_error",
    "failed",
    "timed_out",
]

_VALID_SCOPES: frozenset[str] = frozenset({"platform", "per_tenant"})
SCHEDULE_LEASE_PREFIX = "schedule:"
# Lease keys are prefixed with ``SCHEDULE_LEASE_PREFIX`` and stored in varchar(255).
MAX_SCHEDULE_NAME_LENGTH = 255 - len(SCHEDULE_LEASE_PREFIX)


def _check_positive_finite(value: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number, got {type(value).__name__}")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be a positive finite number, got {value!r}")


@dataclass(frozen=True, slots=True)
class ScheduledJob:
    """Declarative specification of one periodic job.

    Every job must declare its ``scope`` explicitly (``"platform"`` or
    ``"per_tenant"``) so tenancy is never implicit, and ``0 < timeout < ttl``
    so a lease never expires while a run is still within its own timeout.
    """

    name: str
    handler: ScheduleHandler
    interval_seconds: float
    scope: ScheduleScope
    ttl: float
    timeout: float
    run_on_shutdown: bool = False
    jitter_fraction: float = 0.1
    module: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("ScheduledJob.name must be a non-blank string")
        if self.name != self.name.strip():
            raise ValueError(
                f"ScheduledJob.name must not have leading or trailing whitespace: {self.name!r}"
            )
        if len(self.name) > MAX_SCHEDULE_NAME_LENGTH:
            raise ValueError(
                f"ScheduledJob.name exceeds maximum length of {MAX_SCHEDULE_NAME_LENGTH} "
                f"characters (got {len(self.name)})"
            )
        if not callable(self.handler):
            raise ValueError("ScheduledJob.handler must be callable")
        _check_positive_finite(self.interval_seconds, "interval_seconds")
        if self.scope not in _VALID_SCOPES:
            raise ValueError(
                f"ScheduledJob.scope must be 'platform' or 'per_tenant', got {self.scope!r}"
            )
        _check_positive_finite(self.ttl, "ttl")
        _check_positive_finite(self.timeout, "timeout")
        if self.timeout >= self.ttl:
            raise ValueError(
                f"ScheduledJob.timeout ({self.timeout}) must be strictly less than ttl ({self.ttl})"
            )
        if not isinstance(self.run_on_shutdown, bool):
            raise ValueError("ScheduledJob.run_on_shutdown must be a bool")
        if (
            isinstance(self.jitter_fraction, bool)
            or not isinstance(self.jitter_fraction, (int, float))
            or not math.isfinite(self.jitter_fraction)
            or not (0.0 <= self.jitter_fraction <= 1.0)
        ):
            raise ValueError(
                "ScheduledJob.jitter_fraction must be between 0.0 and 1.0, "
                f"got {self.jitter_fraction!r}"
            )


@dataclass(frozen=True, slots=True)
class ScheduleContext:
    """Execution context passed to a scheduled job handler.

    ``db`` is a fresh ``AsyncSession`` owned by the runner (committed on clean
    return, rolled back on error). ``tenant_id`` is populated for
    ``scope="per_tenant"`` runs and ``None`` for ``scope="platform"`` runs.
    """

    app: Any
    db: Any
    job: ScheduledJob
    tenant_id: str | None
    correlation_id: str
    now: datetime


@dataclass(frozen=True, slots=True)
class ScheduleRunResult:
    """Outcome of a single scheduled job invocation."""

    name: str
    status: ScheduleRunStatus
    started_at: datetime
    finished_at: datetime
    correlation_id: str
    tenant_results: dict[str, str] = field(default_factory=dict)
    error: str | None = None


class ScheduleRegistry:
    """Collects scheduled jobs registered by modules at boot."""

    def __init__(self) -> None:
        self._jobs: dict[str, ScheduledJob] = {}
        self._current_owner: str = ""

    def set_owner(self, module_name: str) -> None:
        """Attribute subsequently registered jobs to ``module_name``."""
        self._current_owner = module_name

    def register(self, job: ScheduledJob) -> ScheduledJob:
        """Register ``job``; raises ``ValueError`` if ``job.name`` is already taken."""
        if job.name in self._jobs:
            raise ValueError(f"Duplicate scheduled job name: {job.name!r}")
        if not job.module and self._current_owner:
            job = replace(job, module=self._current_owner)
        self._jobs[job.name] = job
        return job

    add = register

    def get(self, name: str) -> ScheduledJob | None:
        return self._jobs.get(name)

    def all(self) -> tuple[ScheduledJob, ...]:
        return tuple(self._jobs.values())

    def __len__(self) -> int:
        return len(self._jobs)

    def __iter__(self) -> Iterator[ScheduledJob]:
        return iter(self._jobs.values())

    def __contains__(self, name: object) -> bool:
        return name in self._jobs


__all__ = [
    "MAX_SCHEDULE_NAME_LENGTH",
    "SCHEDULE_LEASE_PREFIX",
    "ScheduleContext",
    "ScheduleHandler",
    "ScheduleRegistry",
    "ScheduleRunResult",
    "ScheduleRunStatus",
    "ScheduleScope",
    "ScheduledJob",
]
