"""Tests for ScheduledJob validation, ScheduleRegistry, and ModuleBase.register_schedules."""

from __future__ import annotations

import pytest
from simple_module_core.modules.module import ModuleBase
from simple_module_core.modules.module_meta import ModuleMeta
from simple_module_core.runtime.schedule import ScheduledJob, ScheduleRegistry


async def _noop() -> None:
    return None


def test_scheduled_job_valid_defaults() -> None:
    job = ScheduledJob(
        name="demo.cleanup",
        handler=_noop,
        interval_seconds=60.0,
        scope="platform",
        ttl=120.0,
        timeout=30.0,
    )
    assert job.name == "demo.cleanup"
    assert job.scope == "platform"
    assert job.run_on_shutdown is False
    assert job.jitter_fraction == 0.1
    assert job.module == ""


@pytest.mark.parametrize("bad_name", ["", "   ", " leading", "trailing "])
def test_scheduled_job_rejects_blank_or_padded_name(bad_name: str) -> None:
    with pytest.raises(ValueError, match="name"):
        ScheduledJob(
            name=bad_name,
            handler=_noop,
            interval_seconds=60.0,
            scope="platform",
            ttl=120.0,
            timeout=30.0,
        )


@pytest.mark.parametrize(
    ("timeout", "ttl"),
    [(30.0, 30.0), (45.0, 30.0), (0.0, 30.0), (-1.0, 30.0), (float("inf"), 30.0)],
)
def test_scheduled_job_enforces_timeout_strictly_less_than_ttl(timeout: float, ttl: float) -> None:
    with pytest.raises(ValueError):
        ScheduledJob(
            name="demo.bad_bounds",
            handler=_noop,
            interval_seconds=60.0,
            scope="platform",
            ttl=ttl,
            timeout=timeout,
        )


def test_scheduled_job_rejects_invalid_scope_and_interval_and_jitter() -> None:
    with pytest.raises(ValueError, match="scope"):
        ScheduledJob(
            name="demo.bad_scope",
            handler=_noop,
            interval_seconds=60.0,
            scope="global",  # type: ignore[arg-type]
            ttl=120.0,
            timeout=30.0,
        )
    with pytest.raises(ValueError, match="interval_seconds"):
        ScheduledJob(
            name="demo.bad_interval",
            handler=_noop,
            interval_seconds=0.0,
            scope="platform",
            ttl=120.0,
            timeout=30.0,
        )
    with pytest.raises(ValueError, match="jitter_fraction"):
        ScheduledJob(
            name="demo.bad_jitter",
            handler=_noop,
            interval_seconds=60.0,
            scope="platform",
            ttl=120.0,
            timeout=30.0,
            jitter_fraction=1.5,
        )


def test_registry_stamps_owner_and_rejects_duplicates() -> None:
    registry = ScheduleRegistry()
    registry.set_owner("Billing")
    registered = registry.register(
        ScheduledJob(
            name="billing.invoice_sync",
            handler=_noop,
            interval_seconds=300.0,
            scope="per_tenant",
            ttl=120.0,
            timeout=60.0,
        )
    )
    registry.set_owner("")

    assert registered.module == "Billing"
    assert "billing.invoice_sync" in registry
    assert len(registry) == 1
    assert registry.get("billing.invoice_sync") == registered
    assert list(registry) == [registered]

    with pytest.raises(ValueError, match="Duplicate scheduled job name"):
        registry.register(
            ScheduledJob(
                name="billing.invoice_sync",
                handler=_noop,
                interval_seconds=60.0,
                scope="platform",
                ttl=30.0,
                timeout=10.0,
            )
        )


def test_module_base_register_schedules_hook() -> None:
    class SampleModule(ModuleBase):
        meta = ModuleMeta(name="Sample")

        def register_schedules(self, registry: ScheduleRegistry) -> None:
            registry.register(
                ScheduledJob(
                    name="sample.tick",
                    handler=_noop,
                    interval_seconds=60.0,
                    scope="platform",
                    ttl=30.0,
                    timeout=10.0,
                )
            )

    registry = ScheduleRegistry()
    mod = SampleModule()
    registry.set_owner(mod.meta.name)
    mod.register_schedules(registry)
    registry.set_owner("")

    job = registry.get("sample.tick")
    assert job is not None
    assert job.module == "Sample"


def test_scheduled_job_name_length_boundary() -> None:
    from simple_module_core.runtime.schedule import (
        MAX_SCHEDULE_NAME_LENGTH,
        SCHEDULE_LEASE_PREFIX,
    )

    exact = ScheduledJob(
        name="a" * MAX_SCHEDULE_NAME_LENGTH,
        handler=_noop,
        interval_seconds=60.0,
        scope="platform",
        ttl=30.0,
        timeout=10.0,
    )
    assert len(exact.name) == MAX_SCHEDULE_NAME_LENGTH
    assert len(f"{SCHEDULE_LEASE_PREFIX}{exact.name}") == 255

    with pytest.raises(ValueError, match="maximum length"):
        ScheduledJob(
            name="a" * (MAX_SCHEDULE_NAME_LENGTH + 1),
            handler=_noop,
            interval_seconds=60.0,
            scope="platform",
            ttl=30.0,
            timeout=10.0,
        )
