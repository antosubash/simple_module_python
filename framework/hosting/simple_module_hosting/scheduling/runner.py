"""Scheduled job execution: fail-closed leases, timeouts, tenant isolation, and health."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime

from fastapi import FastAPI
from simple_module_core.runtime.context import execution_context
from simple_module_core.runtime.correlation import correlation_id
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import lease
from simple_module_core.runtime.memo import suspend_request_memo_scope
from simple_module_core.runtime.schedule import (
    SCHEDULE_LEASE_PREFIX,
    ScheduleContext,
    ScheduledJob,
    ScheduleRunResult,
    ScheduleRunStatus,
)
from simple_module_db.engine.independent import independent_session
from simple_module_db.models.listeners import current_user_id
from simple_module_db.scoping.tenancy import no_tenant, tenant_context

from simple_module_hosting.observability.sentry import (
    _request_scope as _sentry_request_scope,
)
from simple_module_hosting.scheduling._helpers import (
    accepts_context,
    release_lease_safely,
    report_schedule_exception,
    resolve_tenant_ids,
)
from simple_module_hosting.scheduling.state import (
    CHECK_SCHEDULER,
    JobRunRecord,
    ScheduleState,
    get_schedule_state,
    register_scheduler_health_check,
)

logger = logging.getLogger(__name__)


async def _invoke_in_session(
    app: FastAPI,
    job: ScheduledJob,
    *,
    tenant_id: str | None,
    cid: str,
    now: datetime,
    deadline: asyncio.Timeout,
) -> None:
    task = asyncio.current_task()
    base_cancelling = task.cancelling() if task is not None else 0
    async with independent_session(app) as db:
        ctx = ScheduleContext(
            app=app, db=db, job=job, tenant_id=tenant_id, correlation_id=cid, now=now
        )
        if accepts_context(job.handler):
            await job.handler(ctx)
        else:
            await job.handler()
        if deadline.expired() or (task is not None and task.cancelling() > base_cancelling):
            # Prevent a handler that swallowed CancelledError from committing.
            raise asyncio.CancelledError


async def _execute_job_body(
    app: FastAPI,
    job: ScheduledJob,
    *,
    cid: str,
    started_at: datetime,
    tenant_results: dict[str, str],
    deadline: asyncio.Timeout,
) -> None:
    if job.scope == "platform":
        with no_tenant():
            await _invoke_in_session(
                app, job, tenant_id=None, cid=cid, now=started_at, deadline=deadline
            )
        return

    tenant_ids = await resolve_tenant_ids(app)
    for tid in tenant_ids:
        with execution_context(public={"schedule": job.name}), tenant_context(tid):
            try:
                await _invoke_in_session(
                    app, job, tenant_id=tid, cid=cid, now=started_at, deadline=deadline
                )
            except Exception as exc:
                if deadline.expired():
                    raise
                tenant_results[tid] = type(exc).__name__
                report_schedule_exception(exc, job_name=job.name, tenant_id=tid)
            else:
                tenant_results[tid] = "ok"


def _record_skip(
    state: ScheduleState,
    name: str,
    status: ScheduleRunStatus,
    *,
    started_at: datetime,
    cid: str,
    error: str | None = None,
) -> ScheduleRunResult:
    result = ScheduleRunResult(
        name=name,
        status=status,
        started_at=started_at,
        finished_at=utcnow(),
        correlation_id=cid,
        error=error,
    )
    state.record_run(result)
    return result


async def run_scheduled_job(
    app: FastAPI,
    job: ScheduledJob | str,
    *,
    timeout_override: float | None = None,
) -> ScheduleRunResult:
    """Execute one scheduled job with fail-closed lease, timeout, and tenant isolation."""
    resolved = app.state.sm.schedules.get(job) if isinstance(job, str) else job
    if resolved is None:
        raise KeyError(f"Unknown scheduled job: {job!r}")

    state = get_schedule_state(app)
    cid = uuid.uuid4().hex
    started_at = utcnow()
    handle = lease(f"{SCHEDULE_LEASE_PREFIX}{resolved.name}", ttl=resolved.ttl, blocking=False)

    acquire_start = time.monotonic()
    try:
        acquired = await handle.acquire(raise_on_error=True)
    except Exception as exc:
        logger.warning(
            "Skipping scheduled job %r: lease backend error (%s)",
            resolved.name,
            type(exc).__name__,
        )
        return _record_skip(
            state,
            resolved.name,
            "skipped_lease_error",
            started_at=started_at,
            cid=cid,
            error=type(exc).__name__,
        )

    if not acquired:
        logger.warning(
            "Skipping scheduled job %r: lease %r not acquired", resolved.name, handle.name
        )
        return _record_skip(state, resolved.name, "skipped_locked", started_at=started_at, cid=cid)

    run_seq = state.next_seq()
    base_timeout = (
        min(resolved.timeout, timeout_override)
        if timeout_override is not None
        else resolved.timeout
    )
    effective_timeout = min(base_timeout, resolved.ttl - (time.monotonic() - acquire_start))
    if effective_timeout <= 0:
        await release_lease_safely(handle)
        logger.warning(
            "Skipping scheduled job %r: lease acquisition exceeded TTL (%.2fs)",
            resolved.name,
            resolved.ttl,
        )
        return _record_skip(
            state,
            resolved.name,
            "skipped_lease_error",
            started_at=started_at,
            cid=cid,
            error="lease acquisition exceeded TTL",
        )

    cid_token = correlation_id.set(cid)
    user_token = current_user_id.set(None)
    sentry_token = _sentry_request_scope.set(None)
    tenant_results: dict[str, str] = {}
    status: ScheduleRunStatus = "succeeded"
    error: str | None = None
    try:
        with (
            no_tenant(),
            suspend_request_memo_scope(),
            execution_context(public={"schedule": resolved.name}),
        ):
            deadline = asyncio.timeout(effective_timeout)
            try:
                async with deadline:
                    await _execute_job_body(
                        app,
                        resolved,
                        cid=cid,
                        started_at=started_at,
                        tenant_results=tenant_results,
                        deadline=deadline,
                    )
            except TimeoutError as exc:
                if deadline.expired():
                    status = "timed_out"
                    error = f"timed out after {effective_timeout:.2f}s"
                else:
                    status = "failed"
                    error = type(exc).__name__
                report_schedule_exception(exc, job_name=resolved.name, tenant_id=None)
            except Exception as exc:
                if deadline.expired():
                    status = "timed_out"
                    error = f"timed out after {effective_timeout:.2f}s"
                else:
                    status = "failed"
                    error = type(exc).__name__
                report_schedule_exception(exc, job_name=resolved.name, tenant_id=None)
            else:
                if deadline.expired():
                    status = "timed_out"
                    error = f"timed out after {effective_timeout:.2f}s"
                else:
                    failed_tenants = {k: v for k, v in tenant_results.items() if v != "ok"}
                    if failed_tenants:
                        status = "failed"
                        error = f"{len(failed_tenants)} tenant(s) failed"
    finally:
        _sentry_request_scope.reset(sentry_token)
        current_user_id.reset(user_token)
        correlation_id.reset(cid_token)
        await release_lease_safely(handle)

    result = ScheduleRunResult(
        name=resolved.name,
        status=status,
        started_at=started_at,
        finished_at=utcnow(),
        correlation_id=cid,
        tenant_results=tenant_results,
        error=error,
    )
    state.record_run(result, seq=run_seq)
    return result


def is_job_due(job: ScheduledJob, state: ScheduleState, now: datetime) -> bool:
    """Return True when ``job`` has never run or its interval has elapsed."""
    last = state.last_started_at(job.name)
    if last is None:
        return True
    return (now - last).total_seconds() >= job.interval_seconds


async def run_due_schedules(
    app: FastAPI, *, job_name: str | None = None
) -> list[ScheduleRunResult]:
    """Run one named job or every registered job that is currently due."""
    registry = app.state.sm.schedules
    if job_name is not None:
        job = registry.get(job_name)
        if job is None:
            raise KeyError(f"Unknown scheduled job: {job_name!r}")
        return [await run_scheduled_job(app, job)]

    state = get_schedule_state(app)
    now = utcnow()
    results: list[ScheduleRunResult] = []
    for job in registry.all():
        if is_job_due(job, state, now):
            results.append(await run_scheduled_job(app, job))
    return results


__all__ = [
    "CHECK_SCHEDULER",
    "JobRunRecord",
    "ScheduleState",
    "get_schedule_state",
    "is_job_due",
    "register_scheduler_health_check",
    "run_due_schedules",
    "run_scheduled_job",
]
