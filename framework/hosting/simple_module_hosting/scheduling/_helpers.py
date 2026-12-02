"""Internal helpers for scheduled job execution."""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime
from typing import Any

from fastapi import FastAPI
from simple_module_core.access.tenancy import TenancyMode, active_tenants
from simple_module_core.runtime.correlation import correlation_id
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.schedule import (
    ScheduleHandler,
    ScheduleRunResult,
    ScheduleRunStatus,
)
from simple_module_db.scoping.tenancy import no_tenant

from simple_module_hosting.observability.sentry import is_enabled as sentry_is_enabled
from simple_module_hosting.pipeline.tenancy import single_tenant_id, tenancy_mode
from simple_module_hosting.scheduling.state import ScheduleState

logger = logging.getLogger(__name__)


def report_schedule_exception(exc: BaseException, *, job_name: str, tenant_id: str | None) -> None:
    """Log a scheduled job failure and forward to Sentry when enabled."""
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


def accepts_context(handler: ScheduleHandler) -> bool:
    """Return True if *handler* accepts a positional ``ScheduleContext`` argument."""
    sig = inspect.signature(handler)
    return any(
        param.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.VAR_POSITIONAL,
        )
        for param in sig.parameters.values()
    )


async def resolve_tenant_ids(app: FastAPI) -> list[str]:
    """Resolve target tenant IDs for a ``per_tenant`` job (single-tenant first, fail closed)."""
    if tenancy_mode(app) is TenancyMode.SINGLE:
        return [single_tenant_id(app)]
    with no_tenant():
        ids = await active_tenants(app)
    if ids is not None:
        return ids
    logger.warning(
        "per_tenant scheduled job has no active_tenants provider installed under multi_tenant; "
        "skipping all tenants (fail closed)"
    )
    return []


async def release_lease_safely(handle: Any) -> None:
    """Release *handle*, logging a warning rather than propagating backend release errors."""
    try:
        await handle.release()
    except Exception as exc:
        logger.warning(
            "Could not release schedule lease %r (%s)",
            getattr(handle, "name", "?"),
            type(exc).__name__,
        )


def deadline_reached(deadline: asyncio.Timeout) -> bool:
    """True when *deadline* has fired or the loop clock has passed its target time."""
    if deadline.expired():
        return True
    when = deadline.when()
    return when is not None and asyncio.get_running_loop().time() >= when


def cancelled_since(task: asyncio.Task[object] | None, base_cancelling: int) -> bool:
    """True if *task* received a new cancellation request since *base_cancelling*."""
    return task is not None and task.cancelling() > base_cancelling


def record_skip(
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
