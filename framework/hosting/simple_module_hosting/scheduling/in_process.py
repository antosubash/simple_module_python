"""Opt-in in-process periodic scheduler wired into the app lifespan (GH #1349).

Disabled by default (``SM_IN_PROCESS_SCHEDULER=false``). In production, refuses
to start with :class:`InProcessLeaseBackend` so multi-replica deployments never
run the same job concurrently (leases enforce mutual exclusion, not shared
cross-replica cadence).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from simple_module_core.runtime.leases import InProcessLeaseBackend, LeaseBackend, get_leases
from simple_module_core.runtime.schedule import ScheduledJob
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS
from simple_module_db.engine.provider import DatabaseProvider, detect_provider

from simple_module_hosting.scheduling.runner import run_scheduled_job

logger = logging.getLogger(__name__)

SQLITE_MIN_INTERVAL_SECONDS = 30.0
DEFAULT_SHUTDOWN_TIMEOUT_SECONDS = 5.0


def validate_in_process_scheduler(settings: Any, lease_backend: LeaseBackend) -> None:
    """Refuse ``SM_IN_PROCESS_SCHEDULER=true`` in production with an in-process lease backend."""
    env = (getattr(settings, "environment", "development") or "development").strip().lower()
    if env not in NON_PROD_ENVIRONMENTS and isinstance(lease_backend, InProcessLeaseBackend):
        raise RuntimeError(
            "SM_IN_PROCESS_SCHEDULER=true is not permitted in production with "
            "InProcessLeaseBackend; configure a database or Redis lease backend."
        )


def effective_interval(job: ScheduledJob, *, is_sqlite: bool) -> float:
    """Clamp sub-30s intervals on SQLite to avoid write-lock contention."""
    if is_sqlite and job.interval_seconds < SQLITE_MIN_INTERVAL_SECONDS:
        logger.warning(
            "Scheduled job %r interval %.2fs is below SQLite minimum %.1fs; clamping to %.1fs",
            job.name,
            job.interval_seconds,
            SQLITE_MIN_INTERVAL_SECONDS,
            SQLITE_MIN_INTERVAL_SECONDS,
        )
        return SQLITE_MIN_INTERVAL_SECONDS
    return job.interval_seconds


def jittered_delay(
    interval: float,
    jitter_fraction: float,
    *,
    rng: Callable[[], float] = random.random,
    min_delay: float = 0.01,
) -> float:
    """Return *interval* perturbed by up to ``±jitter_fraction`` (at least *min_delay*)."""
    if jitter_fraction <= 0.0:
        return max(min_delay, interval)
    factor = 1.0 + (rng() * 2.0 - 1.0) * jitter_fraction
    return max(min_delay, interval * factor)


def _is_sqlite_app(app: FastAPI, settings: Any) -> bool:
    engine = getattr(getattr(getattr(app.state, "sm", None), "db", None), "engine", None)
    dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
    if isinstance(dialect_name, str) and dialect_name:
        return dialect_name == "sqlite"
    db_url = getattr(settings, "database_url", "") or ""
    return bool(db_url) and detect_provider(db_url) == DatabaseProvider.SQLITE


class InProcessScheduler:
    """Background asyncio task supervisor for registered :class:`ScheduledJob` items."""

    def __init__(
        self,
        app: FastAPI,
        *,
        shutdown_timeout: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self._app = app
        self._shutdown_timeout = shutdown_timeout
        self._rng = rng
        self._stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self._started = False

    @property
    def running(self) -> bool:
        return bool(self._tasks) and any(not t.done() for t in self._tasks)

    def start(self) -> None:
        """Validate lease backend and launch one background loop per registered job."""
        settings = self._app.state.sm.settings
        validate_in_process_scheduler(settings, get_leases())
        self._started = True

        jobs = self._app.state.sm.schedules.all()
        if not jobs:
            return

        is_sqlite = _is_sqlite_app(self._app, settings)
        min_delay = SQLITE_MIN_INTERVAL_SECONDS if is_sqlite else 0.01
        self._stop_event.clear()

        for job in jobs:
            interval = effective_interval(job, is_sqlite=is_sqlite)
            task = asyncio.create_task(
                self._loop(job, interval, min_delay=min_delay),
                name=f"sm-schedule:{job.name}",
            )
            self._tasks.append(task)

        logger.info("Started in-process scheduler for %d job(s)", len(jobs))

    async def _loop(self, job: ScheduledJob, interval: float, *, min_delay: float = 0.01) -> None:
        while not self._stop_event.is_set():
            delay = jittered_delay(
                interval, job.jitter_fraction, rng=self._rng, min_delay=min_delay
            )
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                return
            except TimeoutError:
                pass
            if self._stop_event.is_set():
                return
            try:
                await run_scheduled_job(self._app, job)
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if self._stop_event.is_set() or (task is not None and task.cancelling() > 0):
                    raise
                logger.exception("Scheduled job %r raised an uncaught CancelledError", job.name)
            except Exception:
                logger.exception("Unexpected error in scheduler loop for %r", job.name)

    async def stop(self) -> None:
        """Cancel idle sleeps and run ``run_on_shutdown=True`` jobs under one aggregate cap."""
        self._stop_event.set()
        deadline = time.monotonic() + self._shutdown_timeout
        tasks = list(self._tasks)
        self._tasks.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True), timeout=remaining
                )
            except TimeoutError:
                logger.warning(
                    "In-process scheduler task drain exceeded %.2fs aggregate timeout",
                    self._shutdown_timeout,
                )
                return

        if not self._started:
            return
        self._started = False

        shutdown_jobs = [
            job for job in self._app.state.sm.schedules.all() if job.run_on_shutdown is True
        ]
        if not shutdown_jobs:
            return

        caller_task = asyncio.current_task()
        base_cancelling = caller_task.cancelling() if caller_task is not None else 0
        for job in shutdown_jobs:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning(
                    "In-process scheduler shutdown exceeded %.2fs aggregate timeout; "
                    "aborting remaining shutdown jobs",
                    self._shutdown_timeout,
                )
                return
            try:
                async with asyncio.timeout(remaining) as shutdown_cap:
                    await run_scheduled_job(self._app, job, timeout_override=remaining)
                if shutdown_cap.expired():
                    return
            except TimeoutError:
                logger.warning(
                    "In-process scheduler shutdown exceeded %.2fs aggregate timeout; "
                    "aborting remaining shutdown jobs",
                    self._shutdown_timeout,
                )
                return
            except asyncio.CancelledError:
                if caller_task is not None and caller_task.cancelling() > base_cancelling:
                    raise
                logger.exception("Shutdown job %r raised an uncaught CancelledError", job.name)


__all__ = [
    "DEFAULT_SHUTDOWN_TIMEOUT_SECONDS",
    "SQLITE_MIN_INTERVAL_SECONDS",
    "InProcessScheduler",
    "effective_interval",
    "jittered_delay",
    "validate_in_process_scheduler",
]
