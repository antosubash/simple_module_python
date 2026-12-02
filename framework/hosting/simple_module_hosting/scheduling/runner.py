"""Scheduled job execution: fail-closed leases, timeouts, tenant isolation, and health."""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from datetime import datetime

from fastapi import FastAPI
from simple_module_core.access.tenancy import TenancyMode, active_tenants
from simple_module_core.runtime.context import execution_context
from simple_module_core.runtime.correlation import correlation_id
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import lease
from simple_module_core.runtime.schedule import (
    ScheduleContext,
    ScheduledJob,
    ScheduleHandler,
    ScheduleRunResult,
    ScheduleRunStatus,
)
from simple_module_db.engine.callbacks import (
    discard_on_commit_callbacks,
    run_on_commit_callbacks,
)
from simple_module_db.models.listeners import current_user_id
from simple_module_db.scoping.tenancy import no_tenant, tenant_context

from simple_module_hosting.observability.sentry import is_enabled as sentry_is_enabled
from simple_module_hosting.scheduling.state import (
    CHECK_SCHEDULER,
    JobRunRecord,
    ScheduleState,
    get_schedule_state,
    register_scheduler_health_check,
)

logger = logging.getLogger(__name__)

_LEASE_PREFIX = "schedule:"


def _report_exception(exc: BaseException, *, job_name: str, tenant_id: str | None) -> None:
    logger.exception(
        "Scheduled job %r failed (tenant=%s, correlation_id=%s)",
        job_name,
        tenant_id,
        correlation_id.get(),
        exc_info=exc,
    )
    if not sentry_is_enabled():
        return
    try:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
    except Exception:
        logger.debug("Could not report scheduled job error to Sentry", exc_info=True)


def _accepts_context(handler: ScheduleHandler) -> bool:
    sig = inspect.signature(handler)
    for param in sig.parameters.values():
        if param.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.VAR_POSITIONAL,
        ):
            return True
    return False


async def _invoke_in_session(app: FastAPI, job: ScheduledJob, ctx: ScheduleContext) -> None:
    async with app.state.sm.db.session_factory() as db:
        bound_ctx = ScheduleContext(
            app=ctx.app,
            db=db,
            job=ctx.job,
            tenant_id=ctx.tenant_id,
            correlation_id=ctx.correlation_id,
            now=ctx.now,
        )
        try:
            if _accepts_context(job.handler):
                await job.handler(bound_ctx)
            else:
                await job.handler()
        except BaseException:
            discard_on_commit_callbacks(db)
            await db.rollback()
            raise
        else:
            await db.commit()
            await run_on_commit_callbacks(db)


async def _resolve_tenant_ids(app: FastAPI) -> list[str]:
    ids = await active_tenants(app)
    if ids is not None:
        return ids
    sm = app.state.sm
    if getattr(sm, "tenancy", TenancyMode.SINGLE) is TenancyMode.SINGLE:
        default_tid = getattr(getattr(sm, "db", None), "default_tenant_id", None)
        return [default_tid] if default_tid else []
    logger.warning(
        "per_tenant scheduled job has no active_tenants provider installed under multi_tenant; "
        "skipping all tenants (fail closed)"
    )
    return []


async def _execute_job_body(
    app: FastAPI,
    job: ScheduledJob,
    *,
    cid: str,
    started_at: datetime,
    tenant_results: dict[str, str],
) -> None:
    if job.scope == "platform":
        base_ctx = ScheduleContext(
            app=app, db=None, job=job, tenant_id=None, correlation_id=cid, now=started_at
        )
        with no_tenant():
            await _invoke_in_session(app, job, base_ctx)
        return

    tenant_ids = await _resolve_tenant_ids(app)
    for tid in tenant_ids:
        base_ctx = ScheduleContext(
            app=app, db=None, job=job, tenant_id=tid, correlation_id=cid, now=started_at
        )
        try:
            with execution_context(public={"schedule": job.name}), tenant_context(tid):
                await _invoke_in_session(app, job, base_ctx)
        except Exception as exc:
            tenant_results[tid] = type(exc).__name__
            _report_exception(exc, job_name=job.name, tenant_id=tid)
        else:
            tenant_results[tid] = "ok"


async def run_scheduled_job(app: FastAPI, job: ScheduledJob | str) -> ScheduleRunResult:
    """Execute one scheduled job with fail-closed lease, timeout, and tenant isolation."""
    resolved = app.state.sm.schedules.get(job) if isinstance(job, str) else job
    if resolved is None:
        raise KeyError(f"Unknown scheduled job: {job!r}")

    state = get_schedule_state(app)
    cid = uuid.uuid4().hex
    started_at = utcnow()
    handle = lease(f"{_LEASE_PREFIX}{resolved.name}", ttl=resolved.ttl, blocking=False)

    try:
        acquired = await handle.acquire()
    except Exception as exc:
        logger.warning(
            "Skipping scheduled job %r: lease backend error (%s)",
            resolved.name,
            type(exc).__name__,
        )
        result = ScheduleRunResult(
            name=resolved.name,
            status="skipped_lease_error",
            started_at=started_at,
            finished_at=utcnow(),
            correlation_id=cid,
            error=type(exc).__name__,
        )
        state.record_run(result)
        return result

    if not acquired:
        logger.warning(
            "Skipping scheduled job %r: lease %r not acquired", resolved.name, handle.name
        )
        result = ScheduleRunResult(
            name=resolved.name,
            status="skipped_locked",
            started_at=started_at,
            finished_at=utcnow(),
            correlation_id=cid,
        )
        state.record_run(result)
        return result

    cid_token = correlation_id.set(cid)
    user_token = current_user_id.set(None)
    tenant_results: dict[str, str] = {}
    status: ScheduleRunStatus = "succeeded"
    error: str | None = None
    try:
        with execution_context(public={"schedule": resolved.name}):
            try:
                await asyncio.wait_for(
                    _execute_job_body(
                        app,
                        resolved,
                        cid=cid,
                        started_at=started_at,
                        tenant_results=tenant_results,
                    ),
                    timeout=resolved.timeout,
                )
                failed_tenants = {k: v for k, v in tenant_results.items() if v != "ok"}
                if failed_tenants:
                    status = "failed"
                    error = f"{len(failed_tenants)} tenant(s) failed"
            except TimeoutError as exc:
                status = "timed_out"
                error = f"timed out after {resolved.timeout}s"
                _report_exception(exc, job_name=resolved.name, tenant_id=None)
            except Exception as exc:
                status = "failed"
                error = type(exc).__name__
                _report_exception(exc, job_name=resolved.name, tenant_id=None)
    finally:
        current_user_id.reset(user_token)
        correlation_id.reset(cid_token)
        try:
            await handle.release()
        except Exception as exc:
            logger.warning(
                "Could not release schedule lease %r (%s)", handle.name, type(exc).__name__
            )

    result = ScheduleRunResult(
        name=resolved.name,
        status=status,
        started_at=started_at,
        finished_at=utcnow(),
        correlation_id=cid,
        tenant_results=tenant_results,
        error=error,
    )
    state.record_run(result)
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
